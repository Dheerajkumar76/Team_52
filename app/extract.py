"""Bill extraction. Owner: Member 2.

extract(bill) -> ExtractedBill reads one bill (text or PDF) in two steps:

1. Regex. Clean bills put each field on a labelled line ("Date:", "Total Amount:"), but real
   bills do not: the date can sit inside a "Bill No ... Dt 13-Jul-2026" line, the total can be
   "NET PAYABLE Rs.525.OO" or "1055/-", and the category is often never stated. So dates and
   totals are found wherever they appear, and each field has a few accepted layouts. A date
   is only taken as the bill date when it is labelled as one (Date, Dt, Dated, Date of
   Journey) or starts a line; "Booked on", "Arrival" and "Departure" dates are never used.
   This is deterministic and needs no LLM call.
2. Only if a critical field is still missing (vendor, date, amount, category), one LLM
   call with a strict JSON schema. Every value the model returns is checked against the
   bill text before it is accepted: a value that does not appear on the bill is dropped.

Nothing is guessed. A field that cannot be read goes in `missing_fields`:
  vendor, bill_date, amount, bill_number, gst_number, bill_time, nights, travel_class
and `amount_unclear` when the bill shows two different totals or a total that cannot be
read (policy R1.6, as opposed to a missing total, R1.1).
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from app.llm import LLMUnavailable, chat_json
from app.schemas import BillInput, Category, ExtractedBill

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- amounts

CURRENCY = r"(?:Rs\.?|₹|INR)"
# Digits, with the letter O accepted for a zero: OCR reads "874.00" as "874.OO".
NUMBER = r"[\dO][\dO,]*(?:\.[\dO]{1,2})?"
AMOUNT_ONLY = re.compile(rf"^(?:{CURRENCY}\s*)*(?P<num>{NUMBER})(?:\s*/-)?$", re.IGNORECASE)
ANY_CURRENCY_AMOUNT = re.compile(rf"(?<![A-Za-z]){CURRENCY}\s*({NUMBER})", re.IGNORECASE)
# A value that was meant to be an amount (so a total that cannot be parsed is "unclear").
AMOUNT_LIKE = re.compile(r"^(?:Rs|INR|₹|[\d#?~*])", re.IGNORECASE)
TOTAL_LABEL = re.compile(
    r"^\s*(?:grand\s+(?:total|ttl)|total\s+amount|net\s+(?:amount|payable)"
    r"|(?:amount|amt)\s+(?:payable|due|received|paid)|bill\s+amount|total)\b"
    r"(?:\s*\((?:inr|rs\.?)\))?(?:\s+(?:inr|rs\.?)(?=[\s\d]|$))?\s*:?\s*(?P<value>.*?)\s*$",
    re.IGNORECASE,
)

# ---------------------------------------------------------------- labelled lines

BILL_NUMBER = re.compile(
    r"^\s*(?:bill\s*no|invoice\s*no|inv(?:oice)?|receipt(?:\s*no)?)\s*[#.:]*\s*"
    r"(?P<value>[A-Za-z0-9][\w/-]*)",
    re.IGNORECASE,
)
# "No.CB-9041" at the start of a line or right after a date ("11 Jul 2026 No.CB-9041"). Not an
# address ("H.No. 015", "Shop No. 12") and not "GST Reg No. 27ABC..." (skipped by line).
BILL_NUMBER_NO_DOT = re.compile(r"(?:^|(?<=\d)\s+)No\.\s*([A-Z0-9][\w/-]*\d[\w/-]*)")
BILL_NUMBER_REF = re.compile(r"^\s*ref\s*[#.:]*\s*(?P<value>[A-Za-z0-9][\w/-]*)", re.IGNORECASE)
GST_LINE = re.compile(
    r"^\s*(?:gstin(?:\s*/\s*uin)?|gst(?:\s+reg(?:istration)?)?(?:\s*(?:no\.?|#))?)"
    r"\s*[:#]?\s*(?P<value>.*?)\s*$",
    re.IGNORECASE,
)
TIME_LINE = re.compile(
    r"^\s*(?:trip\s+start|pick-?up\s+at|journey\s+began|start\s+time|time(?=\s*:))\s*:?\s*"
    r"(?P<value>.*?)\s*$",
    re.IGNORECASE,
)
PICKUP_LINE = re.compile(r"^\s*(?:pickup|from)\s*:\s*(.*?)\s*$", re.IGNORECASE)
DROP_LINE = re.compile(r"^\s*(?:drop|to)\s*:\s*(.*?)\s*$", re.IGNORECASE)
CAB_HIRE_LINE = re.compile(r"\bcab\s+hire\s+from\s+(.+)\s+to\s+(.+?)\.?\s*$", re.IGNORECASE)
CLASS_LINE = re.compile(r"^\s*class\s*:\s*(.*?)\s*$", re.IGNORECASE)
CHECKIN_LINE = re.compile(r"^\s*(?:check-?in|arrival)\b\s*:?\s*(.*?)\s*$", re.IGNORECASE)
CHECKOUT_LINE = re.compile(r"^\s*(?:check-?out|departure)\b\s*:?\s*(.*?)\s*$", re.IGNORECASE)
NIGHTS_LINE = re.compile(
    r"^\s*(?:room\s+nights|nights|no\.?\s+of\s+nights)\s*:\s*(\d+)\b", re.IGNORECASE
)
STAY_LINE = re.compile(r"^\s*stay\s*:\s*(\d+)\s*n(?:ights?)?\b", re.IGNORECASE)
ITEMS_HEADER = re.compile(r"^\s*items?\s*(?::|\s+qty\b)", re.IGNORECASE)
ITEM_PRICE_TAIL = re.compile(r"\s+\d+\s*x\s*[\d,]+(?:\.\d+)?$", re.IGNORECASE)
TAX_LINE = re.compile(r"^\s*(?:sub\s*total|[cs]gst|igst|round)", re.IGNORECASE)
LABELLED_LINE = re.compile(r"^\s*[A-Za-z][A-Za-z /#.&-]{1,30}\s*:")

# ---------------------------------------------------------------- vendor

# Header lines that are not a business name.
TITLE_LINE = re.compile(
    r"^(?:tax\s+invoice|cash\s+(?:bill|memo)|invoice|receipt|bill|e-?reservation\s+slip)$",
    re.IGNORECASE,
)
# Lines that begin with a field label, so the line is not the vendor.
NOT_VENDOR = re.compile(
    r"^(?:(?:pnr|ref|ph|phone|tel)\b|gst\w*\s*[:#./]|(?:date|dt)\b|inv(?:oice)?\s*(?:no|[#:.])"
    r"|bill\s*(?:no|[#:])|receipt\s*(?:no|[#:])|booked\b|class\b|train\s+\d)",
    re.IGNORECASE,
)

# ---------------------------------------------------------------- dates

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_YEAR = r"(?:'\d{2}|\d{4}|\d{2})"
# Every date layout seen on bills: 2026-08-03, 03/08/2026, 03.08.2026, 03-08-26, 3 Aug 2026,
# 03-Aug-2026, 3rd Aug '26, Aug 3, 2026. Day before month, as in India.
DATE_RE = re.compile(
    r"(?<![\d.])(?:"
    r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"
    r"|\d{1,2}[-/.]\d{1,2}[-/.](?:\d{4}|\d{2})"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?[ -]{_MONTH}[ ,\-]*{_YEAR}"
    rf"|{_MONTH} \d{{1,2}}(?:st|nd|rd|th)?,? (?:'\d{{2}}|\d{{4}})"
    r")(?!\d)",
    re.IGNORECASE,
)
# parse_date() turns every separator into "-" and every month name into three letters first.
DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d-%b-%Y", "%b-%d-%Y", "%d-%m-%y", "%d-%b-%y")
DATE_LABEL = re.compile(r"\b(?:date|dt|dated|journey)\b", re.IGNORECASE)
NOT_BILL_DATE = re.compile(
    r"\b(?:booked|booking)\b|^\s*(?:arrival|departure|check-?in|check-?out)\b", re.IGNORECASE
)

# ---------------------------------------------------------------- category

OTHER_KEYWORDS = (
    "laundry",
    "dry clean",
    "shopping",
    "souvenir",
    "gift",
    "movie",
    "cinema",
    "multiplex",
    "theatre",
    "entertainment",
    "spa",
    "salon",
    "flight",
    "airlines",
    "air ticket",
    "boarding pass",
    "gym",
    "garment",
    "apparel",
    "clothing",
    "boutique",
    "electronics",
    "gadget",
    "jewel",
)
TRAIN_SIGNALS = re.compile(r"\bpnr\b|e-?reservation|date of journey|passenger\s*:", re.IGNORECASE)
CAB_SIGNALS = re.compile(
    r"^\s*(?:pickup\s*:|trip\s+start\s*:|pick-?up\s+at\b|journey\s+began\b|start\s+time\b"
    r"|from\s*:|dist(?:ance)?\s*:?\s*[\d.]+\s*km)|\bcab\s+hire\b",
    re.IGNORECASE | re.MULTILINE,
)
HOTEL_SIGNALS = re.compile(
    r"^\s*(?:check-?in\s*:|room\s+nights\s*:|room\s+type\s*:|arrival\b|stay\s*:|no\.?\s+of\s+nights"
    r"|room\s+tariff)|\bcheck-?out\s+time\b|\broom\s+\d{2,4}\b",
    re.IGNORECASE | re.MULTILINE,
)
MEAL_SIGNALS = re.compile(
    r"^\s*(?:items?\s*:|item\s+qty\b)|\btbl\s*\d|\btable\s*(?:no\.?\s*)?\d", re.I | re.MULTILINE
)
TRAIN_CLASSES = {"SL", "CC", "3A", "2A", "1A"}


# ---------------------------------------------------------------- reading the bill


def read_text(bill: BillInput) -> str:
    """Bill text from raw_text, or from the PDF if there is no text."""
    if bill.raw_text and bill.raw_text.strip():
        return bill.raw_text
    if not bill.pdf_path:
        return ""
    try:
        import pdfplumber

        with pdfplumber.open(bill.pdf_path) as pdf:
            return "\n".join((page.extract_text() or "") for page in pdf.pages)
    except Exception as exc:  # missing file, corrupt PDF: the bill becomes NEEDS_INFO
        log.warning("cannot read PDF %s: %s", bill.pdf_path, exc)
        return ""


def clean_text(text: str) -> str:
    """One space between words and no padding, so uneven OCR spacing cannot break a pattern."""
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines())


def parse_date(value: str) -> date | None:
    s = value.strip().lower()
    s = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", s)  # 4th -> 4
    s = re.sub(r"'(\d{2})\b", r"20\1", s)  # '26 -> 2026
    s = re.sub(r"[a-z]+", lambda m: m.group(0)[:3], s)  # august, sept -> aug, sep
    s = re.sub(r"[\s,./-]+", "-", s).strip("-")
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def dates_in(text: str) -> list[date]:
    """Every valid date printed in text, in order."""
    found = (parse_date(m.group()) for m in DATE_RE.finditer(text))
    return [d for d in found if d is not None]


def find_bill_date(lines: list[str]) -> date | None:
    """The bill date: a date labelled Date, Dt, Dated or Date of Journey, else one that starts a
    line. Booking, arrival and departure dates are other facts and are never used."""
    leading: date | None = None
    for line in lines:
        match = DATE_RE.search(line)
        if not match or NOT_BILL_DATE.search(line):
            continue
        parsed = parse_date(match.group())
        if parsed is None:
            continue
        prefix = line[: match.start()]
        if DATE_LABEL.search(prefix):
            return parsed
        if leading is None and not prefix.strip():
            leading = parsed
    return leading


def parse_time(value: str) -> time | None:
    match = re.search(r"(\d{1,2}):(\d{2})\s*(AM|PM)?", value, re.IGNORECASE)
    if not match:
        match = re.search(r"\b(\d{1,2})\.(\d{2})\s*(?:hrs?\b)()", value, re.IGNORECASE)
    if not match:
        match = re.fullmatch(r"\s*(\d{2})(\d{2})\s*(?:hrs?)?()\s*", value, re.IGNORECASE)
    if not match:
        return None
    hour, minute, meridiem = int(match.group(1)), int(match.group(2)), match.group(3)
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem.upper() == "PM" else 0)
    if hour > 23 or minute > 59:
        return None
    return time(hour, minute)


def parse_amount(value: str) -> Decimal | None:
    match = AMOUNT_ONLY.match(value.strip())
    if not match or not re.search(r"\d", match.group("num")):
        return None
    try:
        text = match.group("num").upper().replace("O", "0").replace(",", "")
        amount = Decimal(text).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    return amount if amount > 0 else None


def find_amount(lines: list[str]) -> tuple[Decimal | None, bool]:
    """Return (amount, unclear). Unclear: two different totals, or a total that cannot be read."""
    totals: set[Decimal] = set()
    unreadable = False
    labelled = False
    for line in lines:
        match = TOTAL_LABEL.match(line)
        if not match:
            continue
        value = match.group("value")
        amount = parse_amount(value)
        if amount is not None:
            totals.add(amount)
            labelled = True
        elif AMOUNT_LIKE.match(value):
            unreadable = True
            labelled = True
    if len(totals) > 1 or (unreadable and not totals):
        return None, True
    if len(totals) == 1:
        return next(iter(totals)), False
    if not labelled:
        # No total line at all. A single currency amount somewhere is still a clear total.
        found = {parse_amount(m) for m in ANY_CURRENCY_AMOUNT.findall("\n".join(lines))}
        found.discard(None)
        if len(found) == 1:
            return next(iter(found)), False
    return None, False


def find_vendor(lines: list[str]) -> str | None:
    """The vendor is the first header line that is not a title such as TAX INVOICE. A line that
    is an address, a field or an amount is not a vendor."""
    inspected = 0
    for line in lines:
        line = line.strip()
        if not line or TITLE_LINE.match(line):
            continue
        inspected += 1
        if inspected > 1:
            break
        if (
            "," in line
            or ":" in line
            or NOT_VENDOR.match(line)
            or DATE_RE.search(line)
            or re.match(rf"^{CURRENCY}?\s*[\d,.]+$", line)
        ):
            return None
        return line
    return None


def find_category(text: str, lines: list[str]) -> Category | None:
    lowered = text.lower()
    if any(CLASS_LINE.match(line) for line in lines) or TRAIN_SIGNALS.search(text):
        return Category.TRAIN
    if CAB_SIGNALS.search(text):
        return Category.CAB
    if HOTEL_SIGNALS.search(text):
        return Category.HOTEL
    if MEAL_SIGNALS.search(text):
        return Category.MEAL
    if any(word in lowered for word in OTHER_KEYWORDS):
        return Category.OTHER
    return None


def find_line_items(lines: list[str]) -> list[str]:
    items: list[str] = []
    inside = False
    for line in lines:
        if ITEMS_HEADER.match(line):
            inside = True
            continue
        if inside:
            if (
                TOTAL_LABEL.match(line)
                or TAX_LINE.match(line)
                or LABELLED_LINE.match(line)
                or not line.strip()
            ):
                break
            items.append(ITEM_PRICE_TAIL.sub("", line.strip()))
    return items


def normalise_class(raw: str) -> str | None:
    """Map what a ticket prints ("AC 3 Tier", "SECOND AC", "Sleeper (SL)") to SL/CC/3A/2A/1A.
    Something unfamiliar is kept as printed, so the class rule can send it for review."""
    value = re.split(r"\s+coach\b", raw.strip(), flags=re.IGNORECASE)[0].strip()
    if value.upper() in TRAIN_CLASSES:
        return value.upper()
    low = value.lower()
    if re.search(r"sleeper|\bsl\b", low):
        return "SL"
    if re.search(r"chair|\bcc\b", low):
        return "CC"
    if re.search(r"\b3\s*(?:ac|a|tier)\b|third", low):
        return "3A"
    if re.search(r"\b2\s*(?:ac|a|tier)\b|second\s+ac", low):
        return "2A"
    if re.search(r"\b1\s*(?:ac|a|tier)\b|first", low):
        return "1A"
    return value.upper() or None


def first_date(value: str) -> date | None:
    found = dates_in(value)
    return found[0] if found else None


def find_nights(lines: list[str]) -> int | None:
    """Nights printed as a count, or counted from the arrival and departure dates."""
    check_in = check_out = None
    for line in lines:
        if match := (NIGHTS_LINE.match(line) or STAY_LINE.match(line)):
            return int(match.group(1)) or None
        if match := CHECKIN_LINE.match(line):
            check_in = first_date(match.group(1)) or check_in
        if match := CHECKOUT_LINE.match(line):
            check_out = first_date(match.group(1)) or check_out
    if check_in and check_out and check_out > check_in:
        return (check_out - check_in) // timedelta(days=1)
    return None


def find_bill_number(lines: list[str]) -> str | None:
    for line in lines:
        if match := BILL_NUMBER.match(line):
            return match.group("value")
    for line in lines:
        if GST_LINE.match(line):
            continue
        if match := BILL_NUMBER_NO_DOT.search(line):
            return match.group(1)
    for line in lines:
        if match := BILL_NUMBER_REF.match(line):
            return match.group("value")
    return None


def regex_extract(bill_id: str, text: str) -> ExtractedBill:
    text = clean_text(text)
    lines = text.splitlines()
    fields: dict = {"bill_id": bill_id}
    fields["vendor"] = find_vendor(lines)
    fields["category"] = find_category(text, lines)
    fields["bill_number"] = find_bill_number(lines)
    fields["bill_date"] = find_bill_date(lines)

    for line in lines:
        if match := GST_LINE.match(line):
            fields.setdefault("gst_number", match.group("value") or None)
        elif match := TIME_LINE.match(line):
            fields.setdefault("bill_time", parse_time(match.group("value")))
        elif match := PICKUP_LINE.match(line):
            fields.setdefault("pickup", match.group(1) or None)
        elif match := DROP_LINE.match(line):
            fields.setdefault("drop", match.group(1) or None)
        elif match := CAB_HIRE_LINE.search(line):
            fields.setdefault("pickup", match.group(1).strip())
            fields.setdefault("drop", match.group(2).strip())
        elif match := CLASS_LINE.match(line):
            fields["travel_class"] = normalise_class(match.group(1))
    fields["line_items"] = find_line_items(lines)
    fields["amount"], unclear = find_amount(lines)
    if fields["category"] == Category.HOTEL:
        fields["nights"] = find_nights(lines)
    result = ExtractedBill(**fields)
    if unclear:
        result.missing_fields.append("amount_unclear")
    return result


# ---------------------------------------------------------------- LLM fallback

LLM_SYSTEM = (
    "You read expense bills. Return one JSON object with exactly these keys: "
    '"vendor", "bill_number", "bill_date", "amount", "category". '
    "Rules: copy values exactly as printed on the bill; use null for anything that is not "
    "printed or not readable; never guess or infer. vendor is the business name (a street "
    "or city is not a vendor). bill_date is the date of the bill or journey, not a booking, "
    "arrival or departure date, written YYYY-MM-DD. amount is the single total as a "
    "number without currency or commas; if the bill shows different totals, use null. "
    'category is one of "meal", "cab", "hotel", "train", "other".'
)


def _grounded(value, text: str, kind: str):
    """Keep an LLM value only if it can be found on the bill. Returns the cleaned value or None."""
    if value is None or value == "":
        return None
    if kind == "text":
        return str(value).strip() if str(value).strip().lower() in text.lower() else None
    if kind == "date":
        parsed = parse_date(str(value))
        # The model answers YYYY-MM-DD; the bill may print it in any layout.
        return parsed if parsed and parsed in dates_in(text) else None
    if kind == "amount":
        try:
            amount = Decimal(str(value).replace(",", "")).quantize(Decimal("0.01"))
        except InvalidOperation:
            return None
        if amount <= 0:
            return None
        digits = {f"{amount:,.2f}", f"{amount:.2f}", f"{amount:,.0f}", f"{amount:.0f}"}
        return amount if any(d in text for d in digits) else None
    if kind == "category":
        try:
            return Category(str(value).lower())
        except ValueError:
            return None
    return None


def llm_fill(result: ExtractedBill, text: str) -> ExtractedBill:
    """Ask the LLM for the critical fields regex could not find. Never overwrites a regex value."""
    unclear = "amount_unclear" in result.missing_fields
    wanted = [
        name
        for name, value in (
            ("vendor", result.vendor),
            ("bill_date", result.bill_date),
            ("amount", result.amount if not unclear else True),
            ("category", result.category),
        )
        if value is None
    ]
    if not wanted:
        return result
    try:
        answer = chat_json(LLM_SYSTEM, f"Bill text:\n---\n{text}\n---")
    except LLMUnavailable as exc:
        log.info("LLM extraction skipped for %s: %s", result.bill_id, exc)
        return result
    except Exception as exc:  # the engine must not crash on a bad model answer
        log.warning("LLM extraction failed for %s: %s", result.bill_id, exc)
        return result

    updates: dict = {}
    if "vendor" in wanted:
        updates["vendor"] = _grounded(answer.get("vendor"), text, "text")
        if not result.bill_number:
            updates["bill_number"] = _grounded(answer.get("bill_number"), text, "text")
    if "bill_date" in wanted:
        updates["bill_date"] = _grounded(answer.get("bill_date"), text, "date")
    if "amount" in wanted:
        updates["amount"] = _grounded(answer.get("amount"), text, "amount")
    if "category" in wanted:
        updates["category"] = _grounded(answer.get("category"), text, "category")
    data = result.model_dump()
    for key, value in updates.items():
        if value is not None and data.get(key) is None:
            data[key] = value
    return ExtractedBill(**data)


# ---------------------------------------------------------------- public API


def finalise(result: ExtractedBill) -> ExtractedBill:
    """Fill missing_fields from what is still None, so rules never have to guess why."""
    missing = [m for m in result.missing_fields if m == "amount_unclear"]
    checks = {
        "vendor": result.vendor,
        "bill_number": result.bill_number,
        "bill_date": result.bill_date,
        "amount": result.amount if "amount_unclear" not in missing else True,
        "gst_number": result.gst_number,
        "category": result.category,
    }
    if result.category == Category.CAB:
        checks["bill_time"] = result.bill_time
    if result.category == Category.HOTEL:
        checks["nights"] = result.nights
    if result.category == Category.TRAIN:
        checks["travel_class"] = result.travel_class
    missing += [name for name, value in checks.items() if value is None]
    return result.model_copy(update={"missing_fields": missing})


def extract(bill: BillInput, use_llm: bool = True) -> ExtractedBill:
    text = clean_text(read_text(bill))
    if not text.strip():
        return ExtractedBill(
            bill_id=bill.bill_id,
            missing_fields=["vendor", "bill_date", "amount", "unreadable"],
        )
    result = regex_extract(bill.bill_id, text)
    if use_llm:
        result = llm_fill(result, text)
    return finalise(result)
