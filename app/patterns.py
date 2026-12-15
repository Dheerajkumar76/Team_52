"""Second extraction pass: real-world bill layouts.

The first pass (app/extract.py, regex_extract) reads clean labelled lines such as
"Date: 03/11/2026" or "TOTAL: Rs 1,200.00". Real bills are messier. This pass reads the
common variations a human reader handles without thinking:

- dates as 03.11.2026, 2026/11/03, 03-Nov-2026, Nov 3, 2026, 3rd Nov '26, and labels
  such as "Dt", "dated", "Date of Journey", while ignoring booking dates
- totals labelled NET PAYABLE, Amt Payable, Bill Amount, TOTAL (INR), Grand Ttl, written
  as 1200/- or Rs.1200, with the letter O misread for the digit 0; subtotals and tax
  lines are not totals; two different totals stay "unclear" (R1.6)
- bill numbers after Bill#, Inv:, Rcpt No., No., Ref:
- cab start times as 9:15 PM, 21.15 hrs or 2115, labelled Trip start, Pick-up at,
  Journey began or Start time (never the booking time)
- the category from what the bill shows (PNR and berth, a trip with distance, a room
  with arrival and departure, a table with items), not from the vendor's name
- hotel nights from "2N / 3D", "No. of nights" or arrival and departure dates
- train classes written as AC 3 Tier, 3AC, THIRD AC, Sleeper, AC Chair Car

It fills fields the first pass left empty or could not read. It overrides the first pass
in only three places: a labelled total beats the first pass's unlabelled fallback (which
reads "Rs 6,9O3.OO" as 69.00), a bill number is cut to one token, and vendor spacing is
made uniform so duplicates match. Anything still missing afterwards goes to the LLM pass,
and after that to missing_fields: nothing here guesses.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation

from app.schemas import Category, ExtractedBill

DATE_FORMATS_LOOSE = (
    "%Y-%m-%d", "%d-%m-%y", "%d-%m-%Y", "%d/%m/%Y", "%d/%m/%y", "%d %b %Y", "%d %B %Y",
    "%d.%m.%Y", "%d.%m.%y", "%Y/%m/%d", "%d-%b-%Y", "%d-%b-%y", "%b %d, %Y", "%B %d, %Y",
    "%d %b %y", "%d %B %y",
)  # fmt: skip
MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
DATE_TOKEN = re.compile(
    r"(?<![\d-])(?:\d{4}[/-]\d{1,2}[/-]\d{1,2}"
    r"|\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?[ -]+{MONTH}[ -]+(?:'\d{{2}}|\d{{4}}|\d{{2}})"
    rf"|{MONTH} +\d{{1,2}}, +\d{{4}})(?![\d])",
    re.IGNORECASE,
)
BILL_DATE_LABEL = re.compile(r"date of journey|\bdt\b|\bdated\b|^\s*date\b", re.IGNORECASE)
HOTEL_END_LABEL = re.compile(r"departure|check-?out\b(?!\s*time)", re.IGNORECASE)  # for nights
HOTEL_START_LABEL = re.compile(r"arrival|check-?in", re.IGNORECASE)
NOT_BILL_DATE = re.compile(r"booked|arrival|departure|check-?(?:in|out)", re.IGNORECASE)

TOTAL_LINE = re.compile(
    r"^\s*(?P<label>net\s+payable|amt\.?\s+payable|amount\s+payable|bill\s+amount"
    r"|total\s*\(inr\)|grand\s+t(?:o)?t(?:a)?l|total\s+rs\.?|total\s+amount|net\s+amount"
    r"|amount\s+received|total)\b\s*:?\s*(?P<value>.*?)\s*$",
    re.IGNORECASE,
)
NOT_TOTAL = re.compile(r"^\s*sub\s*-?\s*total", re.IGNORECASE)
AMOUNT_TOKEN = re.compile(r"[\dOo][\dOo,]*(?:\.[\dOo]{1,2})?")

BILL_NO = re.compile(
    r"(?:bill\s*(?:no\.?|#)|inv(?:oice)?(?:\s*no\.?)?|rcpt\s*no\.?|receipt\s*(?:no\.?|#)"
    r"|(?<![A-Za-z])no\.|\bref)\s*[:#.]?\s*(?P<number>[A-Z][A-Z0-9]*-\d+)",
    re.IGNORECASE,
)
GSTIN = re.compile(
    r"\bGST(?:IN)?(?:/UIN)?\s*(?:#|No\.?|Reg\.?\s*No\.?)?\s*:?\s*(?P<gstin>[0-9A-Z]{13,16})\b"
)
TIME_LABEL = re.compile(
    r"^\s*(?:trip\s+start|pick-?\s*up\s+at|journey\s+began|start\s+time)\s*:?\s*(?P<value>.+)$",
    re.IGNORECASE,
)
FROM_TO = re.compile(r"^\s*(?P<key>from|to)\s*:\s*(?P<place>.+?)\s*$", re.IGNORECASE)
FROM_TO_SENTENCE = re.compile(r"\bfrom\s+(?P<pickup>.+?)\s+to\s+(?P<drop>.+?)\.?\s*$", re.I)
STAY = re.compile(r"(?:stay\s*:\s*(?P<n>\d+)\s*N\b|no\.?\s+of\s+nights\s*:?\s*(?P<m>\d+))", re.I)
CLASS = re.compile(r"\bclass\s*:\s*(?P<value>.+?)\s*$", re.IGNORECASE | re.MULTILINE)
GENERIC_HEADERS = {"TAX INVOICE", "CASH BILL", "RECEIPT", "INVOICE", "BILL", "E-RESERVATION SLIP"}
ITEM_SUFFIX = re.compile(r"\s+\d+\s*x\s*[\d,]+\.\d{2}\s*$")

OTHER_WORDS = (
    "garment", "kurta", "dry clean", "laundry", "multiplex", "cinema", "movie", "recliner",
    "electronics", "power bank", "apparel", "shopping",
)  # fmt: skip


def parse_date_loose(value: str) -> date | None:
    """A date in any common Indian bill format, or None."""
    value = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", value.strip()).replace("'", "")
    value = re.sub(r"\s+", " ", value)
    for fmt in DATE_FORMATS_LOOSE:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def dates_in(line: str) -> list[date]:
    return [d for d in (parse_date_loose(t) for t in DATE_TOKEN.findall(line)) if d]


def find_bill_date(lines: list[str]) -> date | None:
    """The labelled bill or journey date; otherwise the only date on the bill.

    Booking, arrival, departure, check-in and check-out dates are never the bill date:
    under R1.1 a bill must show its own date, and a stay's dates do not replace it."""
    for line in lines:
        if BILL_DATE_LABEL.search(line) and not NOT_BILL_DATE.search(line):
            if found := dates_in(line):
                return found[0]
    candidates = {d for line in lines if not NOT_BILL_DATE.search(line) for d in dates_in(line)}
    return next(iter(candidates)) if len(candidates) == 1 else None


def parse_amount_loose(value: str) -> Decimal | None | str:
    """The amount in a total line. Returns "unreadable" for a smudged figure."""
    value = re.sub(r"(?i)\b(?:rs\.?|inr)|₹|/-", " ", value)
    if re.search(r"\d[#?~*]|[#?~*]\d", value):
        return "unreadable"
    match = AMOUNT_TOKEN.search(value)
    if not match or not re.search(r"\d", match.group()):
        return None
    digits = match.group().replace("O", "0").replace("o", "0").replace(",", "")
    try:
        amount = Decimal(digits).quantize(Decimal("0.01"))
    except InvalidOperation:
        return "unreadable"
    return amount if amount > 0 else None


def find_total(lines: list[str]) -> tuple[Decimal | None, bool]:
    """(amount, unclear). Two different totals, or a smudged one, are unclear (R1.6)."""
    totals: set[Decimal] = set()
    unreadable = False
    for line in lines:
        if NOT_TOTAL.match(line) or not (match := TOTAL_LINE.match(line)):
            continue
        parsed = parse_amount_loose(match.group("value"))
        if parsed == "unreadable":
            unreadable = True
        elif parsed is not None:
            totals.add(parsed)
    if len(totals) > 1 or (unreadable and not totals):
        return None, True
    return (next(iter(totals)), False) if totals else (None, False)


def parse_time_loose(value: str) -> time | None:
    if m := re.search(r"\b(\d{1,2})[:.](\d{2})\s*(AM|PM)?", value, re.IGNORECASE):
        hour, minute, meridiem = int(m.group(1)), int(m.group(2)), m.group(3)
        if meridiem:
            if not 1 <= hour <= 12:
                return None
            hour = hour % 12 + (12 if meridiem.upper() == "PM" else 0)
    elif m := re.search(r"\b([01]\d|2[0-3])([0-5]\d)\b", value):
        hour, minute = int(m.group(1)), int(m.group(2))
    else:
        return None
    return time(hour, minute) if hour <= 23 and minute <= 59 else None


def find_category(text: str) -> Category | None:
    low = text.lower()
    if "pnr" in low or "date of journey" in low or "berth" in low:
        return Category.TRAIN
    if "cab hire" in low or re.search(r"trip start|pick-?\s*up at|journey began|start time", low):
        return Category.CAB
    if re.search(r"^\s*from\s*:", low, re.MULTILINE) and re.search(r"\bkm\b", low):
        return Category.CAB
    if re.search(r"arrival|departure|stay\s*:|room tariff|no\.? of nights|checkout time", low):
        return Category.HOTEL
    if any(word in low for word in OTHER_WORDS):
        return Category.OTHER
    if re.search(r"\btbl\b", low) or re.search(r"^\s*item\b.*\bqty\b", low, re.MULTILINE):
        return Category.MEAL
    return None


def normalise_class(value: str | None) -> str | None:
    if not value:
        return None
    v = value.upper().strip()
    first = v.split()[0] if v.split() else ""
    if first in {"SL", "CC", "3A", "2A", "1A"}:
        return first
    for code, words in (
        ("1A", ("FIRST",)),
        ("2A", ("SECOND", "2 TIER", "2AC", "2-TIER")),
        ("3A", ("THIRD", "3 TIER", "3AC", "3-TIER")),
        ("SL", ("SLEEPER",)),
        ("CC", ("CHAIR CAR", "(CC)")),
    ):
        if any(word in v for word in words):
            return code
    return None


def find_line_items(lines: list[str]) -> list[str]:
    """Indented item lines, without their quantity and price."""
    items = []
    for line in lines:
        if line.startswith("  ") and not TOTAL_LINE.match(line) and ":" not in line:
            item = ITEM_SUFFIX.sub("", line).strip()
            if item:
                items.append(item)
    return items


def find_vendor(lines: list[str]) -> str | None:
    """The first line, unless it is a generic header; then the line after it, if that is
    a name rather than a reference or a label."""
    clean = [line.strip() for line in lines if line.strip()]
    if not clean:
        return None
    if clean[0].upper() not in GENERIC_HEADERS:
        # An address, phone or labelled line is not a business name.
        looks_like_name = not re.search(r"[,:]|^\d|^(ph|tel)\b", clean[0], re.IGNORECASE)
        return clean[0] if looks_like_name else None
    if len(clean) > 1 and not re.match(r"(?i)^(pnr|train|ph|gst|bill|inv|rcpt|no\.|\d)", clean[1]):
        return clean[1]
    return None


def tolerant_fill(result: ExtractedBill, text: str) -> ExtractedBill:
    """Fill what the first pass left empty or could not read; see the module docstring
    for the three corrections it makes to first-pass values."""
    # Collapse the uneven spacing OCR produces ("No.  of nights"), keeping indentation.
    lines = [re.sub(r"(?<=\S)[ \t]+", " ", line) for line in text.splitlines()]
    text = "\n".join(lines)
    updates: dict = {}

    vendor = result.vendor
    if vendor is None or vendor.strip().upper() in GENERIC_HEADERS:
        vendor = find_vendor(lines)
    # One spelling per vendor, so duplicates match however the bill was spaced (R1.5).
    updates["vendor"] = re.sub(r"\s+", " ", vendor).strip() if vendor else None

    category = result.category or find_category(text)
    if result.category is None:
        updates["category"] = category

    if result.bill_date is None:
        updates["bill_date"] = find_bill_date(lines)

    # A labelled total read here beats the first pass, whose fallback takes any single
    # currency figure (it reads "Rs 6,9O3.OO" as 69.00).
    missing = list(result.missing_fields)
    amount, unclear = find_total(lines)
    if unclear:
        missing = [m for m in missing if m != "amount_unclear"] + ["amount_unclear"]
        updates["amount"] = None
    elif amount is not None:
        missing = [m for m in missing if m != "amount_unclear"]
        updates["amount"] = amount
    updates["missing_fields"] = missing

    # The first pass takes the rest of the line ("M-24283 dated 23/07/2026 Tbl 25"):
    # a bill number is one token.
    number = result.bill_number
    if number is None or len(number.split()) > 1:
        m = BILL_NO.search(text)
        number = m.group("number").upper() if m else (number.split()[0] if number else None)
    updates["bill_number"] = number
    if result.gst_number is None and (m := GSTIN.search(text)):
        updates["gst_number"] = m.group("gstin")

    if category == Category.CAB:
        if result.bill_time is None:
            for line in lines:
                if m := TIME_LABEL.match(line):
                    updates["bill_time"] = parse_time_loose(m.group("value"))
                    break
        pickup, drop = result.pickup, result.drop
        for line in lines:
            if (m := FROM_TO.match(line)) and m.group("key").lower() == "from":
                pickup = pickup or m.group("place")
            elif m:
                drop = drop or m.group("place")
            elif m := FROM_TO_SENTENCE.search(line):
                pickup, drop = pickup or m.group("pickup"), drop or m.group("drop")
        updates["pickup"], updates["drop"] = pickup, drop

    if category == Category.HOTEL and result.nights is None:
        nights = None
        if m := STAY.search(text):
            nights = int(m.group("n") or m.group("m"))
        else:
            start = next(
                (d for ln in lines if HOTEL_START_LABEL.search(ln) for d in dates_in(ln)), None
            )
            end = next(
                (d for ln in lines if HOTEL_END_LABEL.search(ln) for d in dates_in(ln)), None
            )
            if start and end and end > start:
                nights = (end - start).days
        updates["nights"] = nights or None

    if category == Category.TRAIN and normalise_class(result.travel_class) != result.travel_class:
        m = CLASS.search(text)
        updates["travel_class"] = normalise_class(m.group("value") if m else result.travel_class)

    if category in (Category.MEAL, Category.OTHER) and not result.line_items:
        updates["line_items"] = find_line_items(lines)

    return result.model_copy(update=updates)
