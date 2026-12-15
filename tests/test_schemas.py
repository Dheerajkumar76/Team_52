"""Tests for the shared data contracts in app/schemas.py."""

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.decide import decide
from app.schemas import BillInput, ClaimInput, Decision, DecisionLabel, ExtractedBill


def make_claim(**overrides) -> ClaimInput:
    fields = {
        "claim_id": "C0001",
        "employee_id": "E001",
        "grade": "G2",
        "trip_purpose": "Client visit, Chennai",
        "travel_start": date(2026, 11, 3),
        "travel_end": date(2026, 11, 5),
        "submitted_on": date(2026, 11, 10),
        "bills": [{"bill_id": "B0001", "raw_text": "Saravana Bhavan ... Total Rs 450"}],
    }
    fields.update(overrides)
    return ClaimInput(**fields)


def test_valid_claim_parses():
    claim = make_claim()
    assert claim.grade.value == "G2"
    assert len(claim.bills) == 1


def test_travel_end_before_start_is_rejected():
    with pytest.raises(ValidationError):
        make_claim(travel_start=date(2026, 11, 5), travel_end=date(2026, 11, 3))


def test_claim_needs_at_least_one_bill():
    with pytest.raises(ValidationError):
        make_claim(bills=[])


def test_bill_needs_text_or_pdf():
    with pytest.raises(ValidationError):
        BillInput(bill_id="B1", raw_text="   ")


def test_unknown_grade_is_rejected():
    with pytest.raises(ValidationError):
        make_claim(grade="G9")


def test_extracted_amount_must_be_positive():
    with pytest.raises(ValidationError):
        ExtractedBill(bill_id="B1", amount=Decimal("-10"))


@pytest.mark.parametrize("rule_id", ["R0", "R1.1", "R2.1", "R12.3"])
def test_valid_rule_ids(rule_id):
    Decision(
        claim_id="C1",
        decision="APPROVE",
        rule_id=rule_id,
        reason="ok",
        policy_version="v1",
        model_version="m1",
    )


@pytest.mark.parametrize("rule_id", ["", "1.1", "R", "R1.", "rule 2"])
def test_invalid_rule_ids(rule_id):
    with pytest.raises(ValidationError):
        Decision(
            claim_id="C1",
            decision="APPROVE",
            rule_id=rule_id,
            reason="ok",
            policy_version="v1",
            model_version="m1",
        )


def test_decide_returns_a_valid_decision():
    decision = decide(make_claim(), use_llm=False)
    assert decision.claim_id == "C0001"
    assert decision.decision in set(DecisionLabel)
