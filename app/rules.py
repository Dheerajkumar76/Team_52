"""Deterministic policy rules. Owner: Member 2.

One function per rule. Each returns a RuleResult: PASS, FAIL or UNKNOWN, with the rule ID.
  - Per-bill rules take (claim, bill) and look only at what the bill shows.
  - Claim rules take (claim, bills, conn). The two cross-claim rules, duplicates (R1.5) and
    the daily meal cap (R2.1), ask PostgreSQL about past bills instead of looping in Python.
  - UNKNOWN means the rule cannot be settled from the facts (for example an unfamiliar
    train class). decide.py sends only those cases to the LLM.

To add a rule (for example a kickoff rule): write the function, then append it to
BILL_RULES or CLAIM_RULES at the bottom. Nothing else needs to change.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum

from app.schemas import Category, ClaimInput, ExtractedBill

# Policy constants (policy/policy.md). Amounts in rupees.
GST_THRESHOLD = Decimal("1000")
LATE_SUBMISSION_DAYS = 30
MEAL_CAP = {
    "G1": Decimal("800"),
    "G2": Decimal("800"),
    "G3": Decimal("1200"),
    "G4": Decimal("1200"),
}
CAB_NIGHT_START_HOUR = 21
CAB_TRIP_CAP = Decimal("1500")
HOTEL_NIGHT_LIMIT = Decimal("4000")
TRAIN_RANK = {"SL": 0, "CC": 0, "3A": 1, "2A": 2, "1A": 3}
TRAIN_MAX_RANK = {"G1": 1, "G2": 1, "G3": 2, "G4": 3}

GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
# Airports and railway stations as a cab bill prints them: "Kempegowda Airport", "Egmore Stn",
# "ERS Jn", "KIA Terminal 2", "MAA Intl T1 - Departures". The policy says airport or railway
# station, so a bus terminal or a bare "station" does not count.
HUB_RE = re.compile(
    r"airport|railway|junction|terminus|\bstn\b|\bjn\b|(?<!bus )\bterminal\b|\bintl\b"
    r"|\binternational\b|\bdepartures?\b|\barrivals?\b|\bT[1-4]\b",
    re.IGNORECASE,
)
ALCOHOL_RE = re.compile(
    r"\b(beer|wine|whisky|whiskey|vodka|rum|gin|brandy|cocktail|liquor|champagne|lager|draught"
    r"|scotch|bourbon|tequila|breezer)s?\b"
    r"|\bsingle\s+malt\b|\bhouse\s+(?:red|white)\b|\bliit\b|\blong\s+island\b",
    re.I,
)
# Words that might be alcohol; a human or the LLM has to look at them.
AMBIGUOUS_ALCOHOL_RE = re.compile(
    r"\b(brew|draught|draft|lager|stout|ale|toddy|feni|sangria|shots?|pint|spirits?)\b", re.I
)


class Status(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    status: Status
    detail: str = ""
    bill_id: str | None = None

    @property
    def failed(self) -> bool:
        return self.status == Status.FAIL


def _ok(rule_id: str, bill: ExtractedBill | None = None, detail: str = "ok") -> RuleResult:
    return RuleResult(rule_id, Status.PASS, detail, bill.bill_id if bill else None)


def _fail(rule_id: str, detail: str, bill: ExtractedBill | None = None) -> RuleResult:
    return RuleResult(rule_id, Status.FAIL, detail, bill.bill_id if bill else None)


def _unknown(rule_id: str, detail: str, bill: ExtractedBill | None = None) -> RuleResult:
    return RuleResult(rule_id, Status.UNKNOWN, detail, bill.bill_id if bill else None)


def rupees(amount: Decimal) -> str:
    return f"Rs {amount:,.2f}".replace(".00", "")


def duplicate_key(bill: ExtractedBill) -> tuple | None:
    """Two bills are the same when vendor, bill number, date and amount match (R1.5)."""
    if not (bill.vendor and bill.bill_number and bill.bill_date and bill.amount):
        return None
    return (
        bill.vendor.strip().lower(),
        bill.bill_number.strip().upper(),
        bill.bill_date,
        bill.amount,
    )


# ------------------------------------------------------------------ rules for every bill


def check_r1_1(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R1.1: vendor, bill date and total amount must be on the bill."""
    missing = [name for name in ("vendor", "bill_date", "amount") if name in bill.missing_fields]
    if "amount_unclear" in bill.missing_fields and "amount" in missing:
        missing.remove("amount")  # an unreadable total is R1.6, not R1.1
    if missing:
        return _fail("R1.1", f"bill {bill.bill_id} does not show: {', '.join(missing)}", bill)
    return _ok("R1.1", bill)


def check_r1_2(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R1.2: a bill of Rs 1,000 or more needs a valid 15-character GSTIN."""
    if bill.amount is None or bill.amount < GST_THRESHOLD:
        return _ok("R1.2", bill, "below the GST threshold or total unknown")
    if not bill.gst_number or not GSTIN_RE.match(bill.gst_number.strip()):
        shown = bill.gst_number or "none"
        return _fail(
            "R1.2",
            f"bill {bill.bill_id} is {rupees(bill.amount)} but its GSTIN is missing or malformed "
            f"({shown})",
            bill,
        )
    return _ok("R1.2", bill)


def check_r1_3(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R1.3: the bill date must fall within the trip dates, inclusive."""
    if bill.bill_date is None:
        return _ok("R1.3", bill, "bill date unknown (see R1.1)")
    if not claim.travel_start <= bill.bill_date <= claim.travel_end:
        return _fail(
            "R1.3",
            f"bill {bill.bill_id} is dated {bill.bill_date}, outside the trip "
            f"{claim.travel_start} to {claim.travel_end}",
            bill,
        )
    return _ok("R1.3", bill)


def check_r1_6(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R1.6: the total must be readable and unambiguous."""
    if "amount_unclear" in bill.missing_fields:
        return _fail(
            "R1.6",
            f"the total on bill {bill.bill_id} cannot be read or the bill shows two different "
            f"totals",
            bill,
        )
    return _ok("R1.6", bill)


# ------------------------------------------------------------------ meals


def check_r2_2(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R2.2: alcohol is never reimbursed."""
    if bill.category != Category.MEAL:
        return _ok("R2.2", bill, "not a meal bill")
    for item in bill.line_items:
        if ALCOHOL_RE.search(item):
            return _fail("R2.2", f"bill {bill.bill_id} includes an alcoholic item: {item}", bill)
    for item in bill.line_items:
        if AMBIGUOUS_ALCOHOL_RE.search(item):
            return _unknown(
                "R2.2", f"bill {bill.bill_id} has an item that may be alcohol: {item}", bill
            )
    return _ok("R2.2", bill)


# ------------------------------------------------------------------ cabs


def check_r3_1(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R3.1: a local cab needs a trip start at 21:00 or later, or an airport or station at one "
    "end."""
    if bill.category != Category.CAB:
        return _ok("R3.1", bill, "not a cab bill")
    if bill.bill_time is None:
        return _ok("R3.1", bill, "trip start unknown (see R3.2)")
    if bill.bill_time.hour >= CAB_NIGHT_START_HOUR:
        return _ok("R3.1", bill, "trip starts at 21:00 or later")
    ends = [place for place in (bill.pickup, bill.drop) if place]
    if any(HUB_RE.search(place) for place in ends):
        return _ok("R3.1", bill, "trip starts or ends at an airport or station")
    if not ends:
        return _unknown(
            "R3.1", f"cab bill {bill.bill_id} starts before 21:00 and shows no pickup or drop", bill
        )
    return _fail(
        "R3.1",
        f"cab bill {bill.bill_id} starts at {bill.bill_time:%H:%M}, before 21:00, and neither "
        f"end is an airport or station",
        bill,
    )


def check_r3_2(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R3.2: a cab bill must show the trip start time."""
    if bill.category == Category.CAB and bill.bill_time is None:
        return _fail("R3.2", f"cab bill {bill.bill_id} does not show the trip start time", bill)
    return _ok("R3.2", bill)


def check_r3_3(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R3.3: a single cab trip is capped at Rs 1,500."""
    if bill.category == Category.CAB and bill.amount is not None and bill.amount > CAB_TRIP_CAP:
        return _fail(
            "R3.3",
            f"cab bill {bill.bill_id} is {rupees(bill.amount)}, above the {rupees(CAB_TRIP_CAP)} "
            f"trip cap",
            bill,
        )
    return _ok("R3.3", bill)


# ------------------------------------------------------------------ hotels


def check_r4_2(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R4.1 and R4.2: up to Rs 4,000 a night; above that only with a prior approval ID."""
    if bill.category != Category.HOTEL or bill.amount is None or not bill.nights:
        return _ok("R4.2", bill, "not a hotel bill, or amount or nights unknown")
    per_night = bill.amount / bill.nights
    if per_night > HOTEL_NIGHT_LIMIT and not (claim.prior_approval_id or "").strip():
        return _fail(
            "R4.2",
            f"hotel bill {bill.bill_id} is {rupees(per_night)} a night, above "
            f"{rupees(HOTEL_NIGHT_LIMIT)}, and the claim has no prior approval ID",
            bill,
        )
    return _ok("R4.2", bill)


def check_r4_3(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R4.3: a hotel bill must show the nights or the check-in and check-out dates."""
    if bill.category == Category.HOTEL and not bill.nights:
        return _fail(
            "R4.3",
            f"hotel bill {bill.bill_id} shows neither the number of nights nor check-in and "
            f"check-out dates",
            bill,
        )
    return _ok("R4.3", bill)


# ------------------------------------------------------------------ trains and other expenses


def check_r5_1(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R5.1: a train ticket may not be above the class the grade allows."""
    if bill.category != Category.TRAIN:
        return _ok("R5.1", bill, "not a train bill")
    travel_class = (bill.travel_class or "").upper()
    if travel_class not in TRAIN_RANK:
        return _unknown(
            "R5.1",
            f"train bill {bill.bill_id} shows an unrecognised class: {bill.travel_class or 'none'}",
            bill,
        )
    if TRAIN_RANK[travel_class] > TRAIN_MAX_RANK[claim.grade.value]:
        return _fail(
            "R5.1",
            f"train bill {bill.bill_id} is class {travel_class}, above what grade "
            f"{claim.grade.value} allows",
            bill,
        )
    return _ok("R5.1", bill)


def check_r6_1(claim: ClaimInput, bill: ExtractedBill) -> RuleResult:
    """R6.1: only meals, cabs, hotels and train travel are covered."""
    if bill.category is None:
        return _unknown(
            "R6.1",
            f"bill {bill.bill_id} could not be classified as meal, cab, hotel or train",
            bill,
        )
    if bill.category == Category.OTHER:
        return _fail(
            "R6.1",
            f"bill {bill.bill_id} is not a covered expense type (only meals, cabs, hotels and "
            f"trains are)",
            bill,
        )
    return _ok("R6.1", bill)


# ------------------------------------------------------------------ claim-level rules


def check_r1_4(claim: ClaimInput, bills: list[ExtractedBill], conn=None) -> list[RuleResult]:
    """R1.4: a claim must be submitted within 30 days of the travel end date."""
    deadline = claim.travel_end + timedelta(days=LATE_SUBMISSION_DAYS)
    if claim.submitted_on > deadline:
        late = (claim.submitted_on - claim.travel_end).days
        return [
            _fail(
                "R1.4",
                f"submitted {late} days after the trip ended; the limit is {LATE_SUBMISSION_DAYS}",
            )
        ]
    return [_ok("R1.4")]


def seen_before_sql(conn, claim: ClaimInput, key: tuple) -> bool:
    """Is this bill already in the history table, or in a claim submitted earlier? (SQL)"""
    vendor, number, bill_date, amount = key
    row = conn.execute(
        """
        SELECT 1 FROM claims_history
        WHERE lower(vendor) = %s AND upper(bill_number) = %s AND claim_date = %s AND amount = %s
        UNION ALL
        SELECT 1 FROM bills b JOIN claims c ON c.claim_id = b.claim_id
        WHERE c.claim_id <> %s
          AND (c.submitted_on, c.claim_id) < (%s, %s)
          AND lower(b.vendor) = %s AND upper(b.bill_number) = %s
          AND b.bill_date = %s AND b.amount = %s
        LIMIT 1
        """,
        (
            vendor,
            number,
            bill_date,
            amount,
            claim.claim_id,
            claim.submitted_on,
            claim.claim_id,
            vendor,
            number,
            bill_date,
            amount,
        ),
    ).fetchone()
    return row is not None


def check_r1_5(claim: ClaimInput, bills: list[ExtractedBill], conn=None) -> list[RuleResult]:
    """R1.5: a bill already claimed, in this claim or an earlier one, is a duplicate."""
    results: list[RuleResult] = []
    seen: set[tuple] = set()
    for bill in bills:
        key = duplicate_key(bill)
        if key is None:
            continue
        if key in seen:
            results.append(
                _fail(
                    "R1.5",
                    f"bill {bill.bill_id} appears twice in this claim ({bill.vendor}, no. "
                    f"{bill.bill_number})",
                    bill,
                )
            )
        elif conn is not None and seen_before_sql(conn, claim, key):
            results.append(
                _fail(
                    "R1.5",
                    f"bill {bill.bill_id} ({bill.vendor}, no. {bill.bill_number}) was already "
                    f"claimed",
                    bill,
                )
            )
        seen.add(key)
    return results or [_ok("R1.5")]


def past_meal_total_sql(conn, claim: ClaimInput, day: date) -> Decimal:
    """Meal spend of this employee on one day in history and in earlier claims (SQL)."""
    row = conn.execute(
        """
        SELECT COALESCE(SUM(amount), 0) AS total FROM (
            SELECT amount FROM claims_history
            WHERE employee_id = %s AND claim_date = %s AND category = 'meal'
            UNION ALL
            SELECT b.amount FROM bills b JOIN claims c ON c.claim_id = b.claim_id
            WHERE c.employee_id = %s AND b.bill_date = %s AND b.category = 'meal'
              AND c.claim_id <> %s AND (c.submitted_on, c.claim_id) < (%s, %s)
        ) AS past
        """,
        (
            claim.employee_id,
            day,
            claim.employee_id,
            day,
            claim.claim_id,
            claim.submitted_on,
            claim.claim_id,
        ),
    ).fetchone()
    value = row["total"] if isinstance(row, dict) else row[0]
    return Decimal(value)


def check_r2_1(claim: ClaimInput, bills: list[ExtractedBill], conn=None) -> list[RuleResult]:
    """R2.1: meals are capped per employee per day, across this claim and past claims."""
    cap = MEAL_CAP[claim.grade.value]
    per_day: dict[date, Decimal] = {}
    for bill in bills:
        if bill.category == Category.MEAL and bill.bill_date and bill.amount:
            per_day[bill.bill_date] = per_day.get(bill.bill_date, Decimal("0")) + bill.amount
    for day in sorted(per_day):
        past = past_meal_total_sql(conn, claim, day) if conn is not None else Decimal("0")
        total = per_day[day] + past
        if total > cap:
            return [
                _fail(
                    "R2.1",
                    f"meals on {day} total {rupees(total)} ({rupees(past)} already claimed), "
                    f"above the {rupees(cap)} daily cap for grade {claim.grade.value}",
                )
            ]
    return [_ok("R2.1")]


# ------------------------------------------------------------------ registry

BILL_RULES: list[Callable[[ClaimInput, ExtractedBill], RuleResult]] = [
    check_r1_1,
    check_r1_2,
    check_r1_3,
    check_r1_6,
    check_r2_2,
    check_r3_1,
    check_r3_2,
    check_r3_3,
    check_r4_2,
    check_r4_3,
    check_r5_1,
    check_r6_1,
]
CLAIM_RULES: list[Callable[..., list[RuleResult]]] = [check_r1_4, check_r1_5, check_r2_1]


def evaluate(claim: ClaimInput, bills: list[ExtractedBill], conn=None) -> list[RuleResult]:
    """Run every rule. Returns all results, in rule-number order."""
    results: list[RuleResult] = []
    for rule in CLAIM_RULES:
        results.extend(rule(claim, bills, conn))
    for bill in bills:
        for rule in BILL_RULES:
            results.append(rule(claim, bill))
    return sorted(results, key=lambda r: rule_sort_key(r.rule_id))


def rule_sort_key(rule_id: str) -> tuple[int, ...]:
    return tuple(int(part) for part in rule_id[1:].split("."))
