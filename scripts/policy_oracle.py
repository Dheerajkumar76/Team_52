"""Ground-truth labelling for generated claims. Owner: Member 1.

This applies policy/policy.md to the TRUE facts of each generated bill (what the
generator knows it wrote), not to text. It is used only to label the dataset.
The decision engine in app/ must NOT import this module: the engine has to work
from the bill text, the way a reviewer would.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from decimal import Decimal

GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")

MEAL_CAP = {
    "G1": Decimal("800"),
    "G2": Decimal("800"),
    "G3": Decimal("1200"),
    "G4": Decimal("1200"),
}
HOTEL_NIGHT_LIMIT = Decimal("4000")
CAB_TRIP_CAP = Decimal("1500")
GST_THRESHOLD = Decimal("1000")
LATE_SUBMISSION_DAYS = 30
CAB_NIGHT_START = time(21, 0)

# Train classes: rank 0 is allowed for everyone.
TRAIN_CLASS_RANK = {"SL": 0, "CC": 0, "3A": 1, "2A": 2, "1A": 3}
MAX_TRAIN_RANK = {"G1": 1, "G2": 1, "G3": 2, "G4": 3}

ALCOHOL_WORDS = ("beer", "wine", "whisky", "vodka", "rum", "cocktail", "gin", "brandy")

# Rules whose failure means NEEDS_INFO rather than REJECT.
NEEDS_INFO_RULES = {"R1.1", "R1.2", "R1.6", "R3.2", "R4.3"}


@dataclass
class BillFacts:
    """The true content of one bill and what is visible on it."""

    bill_id: str
    category: str  # meal, cab, hotel, train, other
    vendor: str
    bill_number: str
    bill_date: date
    amount: Decimal
    gstin: str | None = None  # as printed on the bill (may be malformed); None = not printed
    vendor_visible: bool = True
    date_visible: bool = True
    amount_state: str = "ok"  # ok, missing, unclear
    bill_time: time | None = None  # cab start time or meal time
    time_visible: bool = True
    pickup: str | None = None
    drop: str | None = None
    nights: int | None = None
    nights_visible: bool = True
    travel_class: str | None = None
    line_items: list[str] = field(default_factory=list)
    # Optional ground truth for the hard set, whose wording the keyword checks below
    # cannot read (a drink named only by brand style, an airport named only "T2 Departures").
    # None means: decide from the words, as for the main set.
    has_alcohol: bool | None = None
    at_transport_hub: bool | None = None


@dataclass
class ClaimFacts:
    claim_id: str
    employee_id: str
    grade: str
    travel_start: date
    travel_end: date
    submitted_on: date
    prior_approval_id: str | None
    bills: list[BillFacts]


@dataclass
class HistoryIndex:
    """Past reimbursed bills, for duplicates (R1.5) and the daily meal cap (R2.1)."""

    bill_keys: set = field(default_factory=set)  # (vendor, bill_number, date, amount)
    meal_totals: dict = field(default_factory=dict)  # (employee_id, date) -> Decimal

    def add(self, employee_id, claim_date, vendor, bill_number, amount, category):
        self.bill_keys.add((vendor, bill_number, claim_date, amount))
        if category == "meal":
            key = (employee_id, claim_date)
            self.meal_totals[key] = self.meal_totals.get(key, Decimal("0")) + amount


def rule_sort_key(rule_id: str) -> tuple[int, ...]:
    return tuple(int(part) for part in rule_id[1:].split("."))


def is_transport_hub(place: str | None) -> bool:
    if not place:
        return False
    place = place.lower()
    return "airport" in place or "railway station" in place or "junction" in place


def bill_issues(bill: BillFacts, claim: ClaimFacts, seen_keys: set) -> list[str]:
    """Rule IDs this bill breaks, checking only what is visible on the bill."""
    issues: list[str] = []
    amount_known = bill.amount_state == "ok"

    if not bill.vendor_visible or not bill.date_visible or bill.amount_state == "missing":
        issues.append("R1.1")
    if bill.amount_state == "unclear":
        issues.append("R1.6")
    if amount_known and bill.amount >= GST_THRESHOLD:
        if not bill.gstin or not GSTIN_RE.match(bill.gstin):
            issues.append("R1.2")
    if bill.date_visible and not (claim.travel_start <= bill.bill_date <= claim.travel_end):
        issues.append("R1.3")
    if bill.vendor_visible and bill.date_visible and amount_known:
        key = (bill.vendor, bill.bill_number, bill.bill_date, bill.amount)
        if key in seen_keys:
            issues.append("R1.5")
        seen_keys.add(key)

    if bill.category == "meal":
        alcohol = bill.has_alcohol
        if alcohol is None:
            alcohol = any(w in item.lower() for item in bill.line_items for w in ALCOHOL_WORDS)
        if alcohol:
            issues.append("R2.2")
    elif bill.category == "cab":
        if not bill.time_visible or bill.bill_time is None:
            issues.append("R3.2")
        elif bill.bill_time < CAB_NIGHT_START and not (
            bill.at_transport_hub
            if bill.at_transport_hub is not None
            else is_transport_hub(bill.pickup) or is_transport_hub(bill.drop)
        ):
            issues.append("R3.1")
        if amount_known and bill.amount > CAB_TRIP_CAP:
            issues.append("R3.3")
    elif bill.category == "hotel":
        if not bill.nights_visible or not bill.nights:
            issues.append("R4.3")
        elif (
            amount_known
            and bill.amount / bill.nights > HOTEL_NIGHT_LIMIT
            and not claim.prior_approval_id
        ):
            issues.append("R4.2")
    elif bill.category == "train":
        rank = TRAIN_CLASS_RANK.get(bill.travel_class or "", 99)
        if rank > MAX_TRAIN_RANK[claim.grade]:
            issues.append("R5.1")
    else:
        issues.append("R6.1")
    return issues


def label_claim(claim: ClaimFacts, history: HistoryIndex) -> tuple[str, str, list[str]]:
    """Return (decision, rule_id, all triggered rule IDs) for one claim."""
    triggered: list[str] = []
    seen_keys = set(history.bill_keys)

    if claim.submitted_on > claim.travel_end + timedelta(days=LATE_SUBMISSION_DAYS):
        triggered.append("R1.4")

    day_meals: dict[date, Decimal] = {}
    for bill in claim.bills:
        triggered.extend(bill_issues(bill, claim, seen_keys))
        if bill.category == "meal" and bill.date_visible and bill.amount_state == "ok":
            day_meals[bill.bill_date] = day_meals.get(bill.bill_date, Decimal("0")) + bill.amount

    cap = MEAL_CAP[claim.grade]
    for day, total in day_meals.items():
        past = history.meal_totals.get((claim.employee_id, day), Decimal("0"))
        if total + past > cap:
            triggered.append("R2.1")
            break

    triggered = sorted(set(triggered), key=rule_sort_key)
    if "R1.5" in triggered:
        return "REJECT", "R1.5", triggered
    needs_info = [r for r in triggered if r in NEEDS_INFO_RULES]
    if needs_info:
        return "NEEDS_INFO", needs_info[0], triggered
    if triggered:
        return "REJECT", triggered[0], triggered
    return "APPROVE", "R0", triggered
