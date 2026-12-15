"""Bill extraction. Owner: Member 2.

extract(bill) -> ExtractedBill reads one bill (text or PDF) in two steps:

1. Regex for everything that has a clear label ("Date:", "Total Amount:", "GSTIN:" ...).
   This is deterministic and covers clean bills with no LLM call.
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
from app.patterns import parse_date_loose, tolerant_fill
from app.schemas import BillInput, Category, ExtractedBill

log = logging.getLogger(__name__)

CURRENCY = r"(?:Rs\.?|₹|INR)"
AMOUNT_VALUE = rf"(?:{CURRENCY})?\s*([\d,]+(?:\.\d{{1,2}})?)"
TOTAL_LABEL = re.compile(
    r"^\s*(?:grand\s+total|total\s+amount|net\s+amount|amount\s+payable|amount\s+due|total)"
    r"\s*:?\s*(?P<value>.*?)\s*$",
    re.IGNORECASE,
)
AMOUNT_ONLY = re.compile(rf"^{AMOUNT_VALUE}$", re.IGNORECASE)
ANY_CURRENCY_AMOUNT = re.compile(rf"{CURRENCY}\s*([\d,]+(?:\.\d{{1,2}})?)", re.IGNORECASE)

BILL_NUMBER = re.compile(
    r"^\s*(?:bill\s+no|invoice\s+no|receipt\s*#|receipt\s+no)\s*[:.]?\s*(\S.*?)\s*$", re.I
)
GST_LINE = re.compile(r"^\s*(?:gstin(?:/uin)?|gst\s+no)\s*:?\s*(.*?)\s*$", re.IGNORECASE)
DATE_LINE = re.compile(r"^\s*date\s*:\s*(.*?)\s*$", re.IGNORECASE)
TIME_LINE = re.compile(r"^\s*(?:trip\s+start|time)\s*:\s*(.*?)\s*$", re.IGNORECASE)
PICKUP_LINE = re.compile(r"^\s*pickup\s*:\s*(.*?)\s*$", re.IGNORECASE)
DROP_LINE = re.compile(r"^\s*drop\s*:\s*(.*?)\s*$", re.IGNORECASE)
CLASS_LINE = re.compile(r"^\s*class\s*:\s*(.*?)\s*$", re.IGNORECASE)
CHECKIN_LINE = re.compile(r"^\s*check-?in\s*:\s*(.*?)\s*$", re.IGNORECASE)
CHECKOUT_LINE = re.compile(r"^\s*check-?out\s*:\s*(.*?)\s*$", re.IGNORECASE)
NIGHTS_LINE = re.compile(r"^\s*(?:room\s+nights|nights)\s*:\s*(\d+)\s*$", re.IGNORECASE)
LABELLED_LINE = re.compile(r"^\s*[A-Za-z][A-Za-z /#.&-]{1,30}\s*:")

DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%y", "%d-%m-%Y", "%d/%m/%Y", "%d/%m/%y", "%d %b %Y", "%d %B %Y")
OTHER_KEYWORDS = (
    "laundry",
    "shopping",
    "souvenir",
    "gift",
    "movie",
    "cinema",
    "entertainment",
    "spa",
    "salon",
    "flight",
    "airlines",
    "air ticket",
    "boarding pass",
    "gym",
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


def parse_date(value: str) -> date | None:
    value = value.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def parse_time(value: str) -> time | None:
    match = re.search(r"(\d{1,2}):(\d{2})\s*(AM|PM)?", value, re.IGNORECASE)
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
    if not match:
        return None
    try:
        amount = Decimal(match.group(1).replace(",", "")).quantize(Decimal("0.01"))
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
        labelled = True
        amount = parse_amount(match.group("value"))
        if amount is None:
            unreadable = True
        else:
            totals.add(amount)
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
    """The vendor is the header line. An address line (street, city) is not a vendor."""
    for line in lines[:2]:
        line = line.strip()
        if not line:
            continue
        if "," in line or ":" in line or re.match(rf"^{CURRENCY}?\s*[\d,.]+$", line):
            return None
        return line
    return None


def find_category(text: str, lines: list[str]) -> Category | None:
    lowered = text.lower()
    if any(CLASS_LINE.match(line) for line in lines) or "passenger:" in lowered:
        return Category.TRAIN
    if "pickup:" in lowered or "trip start:" in lowered:
        return Category.CAB
    if "check-in:" in lowered or "room nights:" in lowered or "room type:" in lowered:
        return Category.HOTEL
    if re.search(r"^\s*items\s*:", text, re.IGNORECASE | re.MULTILINE):
        return Category.MEAL
    if any(word in lowered for word in OTHER_KEYWORDS):
        return Category.OTHER
    return None


def find_line_items(lines: list[str]) -> list[str]:
    items: list[str] = []
    inside = False
    for line in lines:
        if re.match(r"^\s*items\s*:", line, re.IGNORECASE):
            inside = True
            continue
        if inside:
            if TOTAL_LABEL.match(line) or LABELLED_LINE.match(line) or not line.strip():
                break
            items.append(line.strip())
    return items


def find_nights(lines: list[str]) -> int | None:
    check_in = check_out = None
    for line in lines:
        if match := NIGHTS_LINE.match(line):
            return int(match.group(1)) or None
        if match := CHECKIN_LINE.match(line):
            check_in = parse_date(match.group(1))
        if match := CHECKOUT_LINE.match(line):
            check_out = parse_date(match.group(1))
    if check_in and check_out and check_out > check_in:
        return (check_out - check_in) // timedelta(days=1)
    return None


def regex_extract(bill_id: str, text: str) -> ExtractedBill:
    lines = [line for line in text.splitlines()]
    fields: dict = {"bill_id": bill_id}
    fields["vendor"] = find_vendor(lines)
    fields["category"] = find_category(text, lines)

    for line in lines:
        if match := BILL_NUMBER.match(line):
            fields.setdefault("bill_number", match.group(1))
        elif match := GST_LINE.match(line):
            fields.setdefault("gst_number", match.group(1) or None)
        elif match := DATE_LINE.match(line):
            fields.setdefault("bill_date", parse_date(match.group(1)))
        elif match := TIME_LINE.match(line):
            fields.setdefault("bill_time", parse_time(match.group(1)))
        elif match := PICKUP_LINE.match(line):
            fields["pickup"] = match.group(1) or None
        elif match := DROP_LINE.match(line):
            fields["drop"] = match.group(1) or None
        elif match := CLASS_LINE.match(line):
            travel_class = match.group(1).strip().upper()
            fields["travel_class"] = travel_class or None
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
    "or city is not a vendor). bill_date is YYYY-MM-DD. amount is the single total as a "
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
        parsed = parse_date(str(value)) or parse_date_loose(str(value))
        if not parsed:
            return None
        # Grounded if some date printed on the bill, in any format, is the same day.
        from app.patterns import DATE_TOKEN

        printed = {parse_date_loose(token) for token in DATE_TOKEN.findall(text)}
        return parsed if parsed in printed else None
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
    text = read_text(bill)
    if not text.strip():
        return ExtractedBill(
            bill_id=bill.bill_id,
            missing_fields=["vendor", "bill_date", "amount", "unreadable"],
        )
    result = regex_extract(bill.bill_id, text)
    result = tolerant_fill(result, text)  # real-world layouts the labelled regex misses
    if use_llm:
        result = llm_fill(result, text)
    return finalise(result)
