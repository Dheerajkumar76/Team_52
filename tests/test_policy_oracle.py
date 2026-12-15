"""Tests for the ground-truth labelling in scripts/policy_oracle.py."""

from dataclasses import replace
from datetime import date, time
from decimal import Decimal

import pytest

from scripts.policy_oracle import BillFacts, ClaimFacts, HistoryIndex, label_claim

D = Decimal
GOOD_GSTIN = "33ABCDE1234F1Z5"


def meal(amount="400", day=date(2026, 11, 3), **kw) -> BillFacts:
    kw.setdefault("line_items", ["Veg meals"])
    return BillFacts(
        bill_id="B1",
        category="meal",
        vendor="Kaveri Mess",
        bill_number="M-1",
        bill_date=day,
        amount=D(amount),
        **kw,
    )


def cab(start=time(22, 0), pickup="Tech Park", drop="Hotel", amount="500", **kw) -> BillFacts:
    kw.setdefault("gstin", GOOD_GSTIN)
    return BillFacts(
        bill_id="B2",
        category="cab",
        vendor="QuickGo Taxi",
        bill_number="CB-1",
        bill_date=date(2026, 11, 3),
        amount=D(amount),
        bill_time=start,
        pickup=pickup,
        drop=drop,
        **kw,
    )


def claim(*bills, grade="G2", submitted=date(2026, 11, 10), approval=None) -> ClaimFacts:
    return ClaimFacts(
        claim_id="C1",
        employee_id="E1",
        grade=grade,
        travel_start=date(2026, 11, 3),
        travel_end=date(2026, 11, 5),
        submitted_on=submitted,
        prior_approval_id=approval,
        bills=list(bills),
    )


def label(c, history=None):
    decision, rule_id, _ = label_claim(c, history or HistoryIndex())
    return decision, rule_id


def test_clean_claim_is_approved():
    assert label(claim(meal(), cab())) == ("APPROVE", "R0")


def test_meal_exactly_at_cap_is_allowed_and_above_is_rejected():
    assert label(claim(meal("500"), replace(meal("300"), bill_id="B9", bill_number="M-2"))) == (
        "APPROVE",
        "R0",
    )
    assert label(claim(meal("500"), replace(meal("301"), bill_id="B9", bill_number="M-2"))) == (
        "REJECT",
        "R2.1",
    )


def test_meal_cap_counts_history_for_the_same_day():
    history = HistoryIndex()
    history.add("E1", date(2026, 11, 3), "Other Cafe", "M-77", D("500"), "meal")
    assert label(claim(meal("400")), history) == ("REJECT", "R2.1")


def test_higher_grade_has_higher_meal_cap():
    assert label(claim(meal("1100", gstin=GOOD_GSTIN), grade="G3")) == ("APPROVE", "R0")


def test_cab_at_21_00_is_allowed_but_20_59_is_not():
    assert label(claim(cab(start=time(21, 0)))) == ("APPROVE", "R0")
    assert label(claim(cab(start=time(20, 59)))) == ("REJECT", "R3.1")


def test_daytime_cab_to_airport_is_allowed():
    assert label(claim(cab(start=time(10, 0), drop="Chennai International Airport"))) == (
        "APPROVE",
        "R0",
    )


def test_cab_without_start_time_needs_info():
    assert label(claim(cab(time_visible=False))) == ("NEEDS_INFO", "R3.2")


def test_bill_of_1000_or_more_without_valid_gstin_needs_info():
    assert label(claim(cab(amount="999", gstin=None))) == ("APPROVE", "R0")
    assert label(claim(cab(amount="1000", gstin=None))) == ("NEEDS_INFO", "R1.2")
    assert label(claim(cab(amount="1000", gstin="33ABCDE1234F1X5"))) == ("NEEDS_INFO", "R1.2")


def test_duplicate_within_claim_is_rejected():
    assert label(claim(meal(), replace(meal(), bill_id="B7"))) == ("REJECT", "R1.5")


def test_duplicate_of_a_past_bill_is_rejected():
    history = HistoryIndex()
    history.add("E9", date(2026, 11, 3), "QuickGo Taxi", "CB-1", D("500"), "cab")
    assert label(claim(cab()), history) == ("REJECT", "R1.5")


def test_duplicate_beats_needs_info():
    dup = replace(meal(), bill_id="B7")
    assert label(claim(meal(), dup, cab(time_visible=False))) == ("REJECT", "R1.5")


def test_needs_info_beats_reject():
    assert label(claim(meal(line_items=["Beer 650ml"]), cab(time_visible=False))) == (
        "NEEDS_INFO",
        "R3.2",
    )


def test_lowest_rule_number_wins_among_rejects():
    late = claim(meal(line_items=["Beer 650ml"]), submitted=date(2026, 12, 30))
    assert label(late) == ("REJECT", "R1.4")


@pytest.mark.parametrize(
    "field,value,rule",
    [
        ("vendor_visible", False, "R1.1"),
        ("date_visible", False, "R1.1"),
        ("amount_state", "missing", "R1.1"),
        ("amount_state", "unclear", "R1.6"),
    ],
)
def test_unreadable_bills_need_info(field, value, rule):
    assert label(claim(meal(**{field: value}))) == ("NEEDS_INFO", rule)


def test_bill_outside_trip_dates_is_rejected():
    assert label(claim(meal(day=date(2026, 11, 8)))) == ("REJECT", "R1.3")


def hotel(amount, nights=2, **kw):
    return BillFacts(
        bill_id="B3",
        category="hotel",
        vendor="Lotus Residency",
        bill_number="H-1",
        bill_date=date(2026, 11, 5),
        amount=D(amount),
        nights=nights,
        gstin=GOOD_GSTIN,
        **kw,
    )


def test_hotel_above_limit_needs_prior_approval():
    assert label(claim(hotel("8000"))) == ("APPROVE", "R0")  # exactly 4,000 a night
    assert label(claim(hotel("8002"))) == ("REJECT", "R4.2")
    assert label(claim(hotel("8002"), approval="PA-12345")) == ("APPROVE", "R0")


def test_hotel_without_nights_needs_info():
    assert label(claim(hotel("6000", nights_visible=False))) == ("NEEDS_INFO", "R4.3")


@pytest.mark.parametrize(
    "grade,cls,expected",
    [
        ("G1", "3A", "APPROVE"),
        ("G1", "2A", "REJECT"),
        ("G3", "2A", "APPROVE"),
        ("G3", "1A", "REJECT"),
        ("G4", "1A", "APPROVE"),
        ("G2", "SL", "APPROVE"),
    ],
)
def test_train_class_by_grade(grade, cls, expected):
    train = BillFacts(
        bill_id="B4",
        category="train",
        vendor="RailConnect e-Ticket",
        bill_number="PNR-1",
        bill_date=date(2026, 11, 3),
        amount=D("900"),
        travel_class=cls,
    )
    assert label(claim(train, grade=grade))[0] == expected


def test_uncovered_expense_is_rejected():
    other = BillFacts(
        bill_id="B5",
        category="other",
        vendor="QuickWash Laundry",
        bill_number="R-1",
        bill_date=date(2026, 11, 3),
        amount=D("300"),
    )
    assert label(claim(other)) == ("REJECT", "R6.1")


def test_hard_set_truth_overrides_the_keyword_checks():
    drink = meal(line_items=["LIIT"])  # no keyword the oracle knows
    assert label(claim(drink)) == ("APPROVE", "R0")
    drink.has_alcohol = True
    assert label(claim(drink)) == ("REJECT", "R2.2")

    to_hub = cab(start=time(10, 0), drop="KIA Terminal 2")  # no "airport" in the name
    assert label(claim(to_hub)) == ("REJECT", "R3.1")
    to_hub.at_transport_hub = True
    assert label(claim(to_hub)) == ("APPROVE", "R0")
