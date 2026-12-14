"""Decision order, the LLM judgement path, and storage."""

from decimal import Decimal

from app import decide as d
from app.llm import LLMUnavailable
from app.rules import RuleResult, Status
from app.schemas import DecisionLabel
from tests.conftest import FakeConn, make_claim


def fail(rule_id, detail="x"):
    return RuleResult(rule_id, Status.FAIL, detail, "B1")


def unknown(rule_id, detail="not sure"):
    return RuleResult(rule_id, Status.UNKNOWN, detail, "B1")


def test_nothing_failed_is_approve_r0():
    decision = d.combine(make_claim(), [RuleResult("R1.1", Status.PASS)])
    assert (decision.decision, decision.rule_id) == (DecisionLabel.APPROVE, "R0")


def test_duplicate_beats_missing_information():
    decision = d.combine(make_claim(), [fail("R1.1"), fail("R1.5"), fail("R2.1")])
    assert (decision.decision, decision.rule_id) == (DecisionLabel.REJECT, "R1.5")


def test_missing_information_beats_a_hard_failure():
    decision = d.combine(make_claim(), [fail("R1.3"), fail("R3.2"), fail("R2.1")])
    assert (decision.decision, decision.rule_id) == (DecisionLabel.NEEDS_INFO, "R3.2")


def test_lowest_needs_info_rule_is_cited():
    decision = d.combine(make_claim(), [fail("R4.3"), fail("R1.2"), fail("R3.2")])
    assert decision.rule_id == "R1.2"


def test_hard_failure_cites_the_lowest_rule_number():
    decision = d.combine(make_claim(), [fail("R3.3"), fail("R1.3"), fail("R2.1")])
    assert (decision.decision, decision.rule_id) == (DecisionLabel.REJECT, "R1.3")


def test_rule_numbers_are_compared_as_numbers_not_text():
    decision = d.combine(make_claim(), [fail("R3.3"), fail("R2.1")])
    assert decision.rule_id == "R2.1"


def test_unknown_alone_is_not_settled():
    assert d.combine(make_claim(), [unknown("R6.1")]) is None


def test_a_settled_failure_wins_over_an_unknown():
    decision = d.combine(make_claim(), [unknown("R6.1"), fail("R1.3")])
    assert decision.rule_id == "R1.3"


def test_reason_is_one_short_line():
    decision = d.combine(make_claim(), [fail("R1.3", "word " * 200)])
    assert len(decision.reason) <= 300 and "\n" not in decision.reason


# ---- end to end on bill text

GOOD_MEAL = """Kaveri Mess
Deep Marg, Mumbai
GSTIN: 27NPQPS5642P3ZH
Bill No: M-1
Date: 2026-11-04
Time: 13:45
Items:
  Veg meals
Total: Rs 450
"""


def claim_with(*texts, **kw):
    return make_claim(
        bills=[{"bill_id": f"B{i}", "raw_text": t} for i, t in enumerate(texts, 1)], **kw
    )


def test_clean_claim_is_approved():
    decision = d.decide(claim_with(GOOD_MEAL), use_llm=False)
    assert (decision.decision, decision.rule_id) == (DecisionLabel.APPROVE, "R0")


def test_missing_date_needs_info():
    decision = d.decide(claim_with(GOOD_MEAL.replace("Date: 2026-11-04\n", "")), use_llm=False)
    assert (decision.decision, decision.rule_id) == (DecisionLabel.NEEDS_INFO, "R1.1")


def test_alcohol_is_rejected():
    decision = d.decide(claim_with(GOOD_MEAL.replace("Veg meals", "Beer")), use_llm=False)
    assert (decision.decision, decision.rule_id) == (DecisionLabel.REJECT, "R2.2")


def test_meal_cap_uses_the_database_total():
    conn = FakeConn(past_meals=Decimal("400"))
    decision = d.decide(claim_with(GOOD_MEAL), conn)
    assert (decision.decision, decision.rule_id) == (DecisionLabel.REJECT, "R2.1")


# ---- LLM judgement for UNKNOWN cases

LAUNDRY_LIKE = GOOD_MEAL.replace("Items:\n  Veg meals\n", "").replace("Kaveri Mess", "Mystery Shop")


def test_unknown_without_llm_needs_info():
    decision = d.decide(claim_with(LAUNDRY_LIKE), use_llm=False)
    assert (decision.decision, decision.rule_id) == (DecisionLabel.NEEDS_INFO, "R6.1")


def test_llm_answer_is_used_for_unknown(monkeypatch):
    seen = {}

    def fake(system, user):
        seen["user"] = user
        return {
            "decision": "REJECT",
            "rule_id": "R6.1",
            "reason": "A shop purchase is not covered.",
        }

    monkeypatch.setattr(d, "chat_json", fake)
    decision = d.decide(claim_with(LAUNDRY_LIKE))
    assert (decision.decision, decision.rule_id) == (DecisionLabel.REJECT, "R6.1")
    assert "R6.1" in seen["user"] and "R3.3" not in seen["user"]  # only retrieved rules are sent


def test_llm_cannot_cite_a_rule_that_does_not_exist(monkeypatch):
    monkeypatch.setattr(
        d, "chat_json", lambda s, u: {"decision": "REJECT", "rule_id": "R99.9", "reason": "x"}
    )
    decision = d.decide(claim_with(LAUNDRY_LIKE))
    assert decision.decision == DecisionLabel.NEEDS_INFO


def test_llm_approve_is_recorded_as_r0(monkeypatch):
    monkeypatch.setattr(
        d, "chat_json", lambda s, u: {"decision": "approve", "rule_id": "R6.1", "reason": "fine"}
    )
    decision = d.decide(claim_with(LAUNDRY_LIKE))
    assert (decision.decision, decision.rule_id) == (DecisionLabel.APPROVE, "R0")


def test_llm_outage_falls_back_to_needs_info(monkeypatch):
    def down(s, u):
        raise LLMUnavailable("down")

    monkeypatch.setattr(d, "chat_json", down)
    assert d.decide(claim_with(LAUNDRY_LIKE)).decision == DecisionLabel.NEEDS_INFO


def test_llm_garbage_falls_back_to_needs_info(monkeypatch):
    monkeypatch.setattr(d, "chat_json", lambda s, u: {"nonsense": True})
    assert d.decide(claim_with(LAUNDRY_LIKE)).decision == DecisionLabel.NEEDS_INFO


def test_llm_is_not_asked_when_rules_settle_the_claim(monkeypatch):
    def boom(s, u):
        raise AssertionError("the LLM must not be called")

    monkeypatch.setattr(d, "chat_json", boom)
    d.decide(claim_with(GOOD_MEAL.replace("Veg meals", "Beer")))
    d.decide(claim_with(GOOD_MEAL))
