"""Decision engine. Owner: Member 2.

decide(claim, conn) -> Decision. The pipeline:

1. extract()  each bill: regex first, LLM only for critical fields regex missed.
2. rules.evaluate()  every policy rule, deterministic, with SQL for cross-claim checks.
3. combine()  the results in the order the policy sets:
       duplicate (R1.5)      -> REJECT
       missing information   -> NEEDS_INFO  (lowest rule number)
       any other failed rule -> REJECT      (lowest rule number)
       nothing failed        -> APPROVE     (R0)
4. Only if a rule came back UNKNOWN and nothing above already settles the claim, the LLM
   decides, given just the retrieved policy rules, and must answer with a rule ID and a
   one-line reason. If it is unavailable or answers badly, the claim becomes NEEDS_INFO.
5. If a database connection is given, the decision and an audit record are stored.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.config import MODEL_VERSION, POLICY_VERSION
from app.extract import extract, read_text
from app.llm import LLMUnavailable, chat_json
from app.retrieve import policy_rule_ids, retrieve
from app.rules import RuleResult, Status, evaluate, rule_sort_key
from app.schemas import ClaimInput, Decision, DecisionLabel, ExtractedBill

log = logging.getLogger(__name__)

# Policy "How a claim is decided": these rules mean the claim needs more information.
NEEDS_INFO_RULES = {"R1.1", "R1.2", "R1.6", "R3.2", "R4.3"}
DUPLICATE_RULE = "R1.5"
MAX_REASON = 300


@dataclass
class Outcome:
    """A decision plus everything that led to it (used for the audit log and for debugging)."""

    decision: Decision
    bills: list[ExtractedBill]
    results: list[RuleResult]
    used_llm: bool = False
    notes: list[str] = field(default_factory=list)


def _reason(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_REASON else text[: MAX_REASON - 3] + "..."


def _make(claim: ClaimInput, label: DecisionLabel, rule_id: str, reason: str) -> Decision:
    return Decision(
        claim_id=claim.claim_id,
        decision=label,
        rule_id=rule_id,
        reason=_reason(reason),
        policy_version=POLICY_VERSION,
        model_version=MODEL_VERSION,
    )


def _first(
    results: list[RuleResult], rule_ids: set[str] | None = None, *, exclude: set[str] | None = None
) -> RuleResult | None:
    failed = [r for r in results if r.status == Status.FAIL]
    if rule_ids is not None:
        failed = [r for r in failed if r.rule_id in rule_ids]
    if exclude is not None:
        failed = [r for r in failed if r.rule_id not in exclude]
    return min(failed, key=lambda r: rule_sort_key(r.rule_id), default=None)


def combine(claim: ClaimInput, results: list[RuleResult]) -> Decision | None:
    """Apply the policy's decision order. None means the rules could not settle the claim."""
    if hit := _first(results, {DUPLICATE_RULE}):
        return _make(claim, DecisionLabel.REJECT, hit.rule_id, f"Duplicate bill: {hit.detail}")
    if hit := _first(results, NEEDS_INFO_RULES):
        return _make(
            claim, DecisionLabel.NEEDS_INFO, hit.rule_id, f"More information needed: {hit.detail}"
        )
    if hit := _first(results, exclude=NEEDS_INFO_RULES | {DUPLICATE_RULE}):
        return _make(claim, DecisionLabel.REJECT, hit.rule_id, hit.detail)
    if any(r.status == Status.UNKNOWN for r in results):
        return None
    return _make(
        claim, DecisionLabel.APPROVE, "R0", "Every bill satisfies every applicable policy rule."
    )


# ------------------------------------------------------------------ LLM judgement

JUDGE_SYSTEM = (
    "You review travel expense claims against a company policy. Use ONLY the policy rules "
    "provided; do not invent rules. Decide APPROVE, REJECT or NEEDS_INFO for the whole claim. "
    "NEEDS_INFO means a fact needed to apply a rule is missing or unclear. Cite exactly one rule "
    "ID that exists in the provided rules (use R0 for APPROVE). Answer with one JSON object: "
    '{"decision": "APPROVE|REJECT|NEEDS_INFO", "rule_id": "R2.2", "reason": "one short line"}.'
)


def _bill_line(bill: ExtractedBill) -> str:
    parts = [f"{bill.bill_id}: {bill.category.value if bill.category else 'unclassified'}"]
    for name in (
        "vendor",
        "bill_date",
        "bill_time",
        "amount",
        "travel_class",
        "nights",
        "pickup",
        "drop",
    ):
        value = getattr(bill, name)
        if value is not None:
            parts.append(f"{name}={value}")
    if bill.line_items:
        parts.append("items=" + "; ".join(bill.line_items))
    return ", ".join(parts)


def judge(
    claim: ClaimInput, bills: list[ExtractedBill], results: list[RuleResult], conn=None
) -> Decision:
    """Settle a claim the rules marked UNKNOWN: the LLM sees only the retrieved rules."""
    unknown = [r for r in results if r.status == Status.UNKNOWN]
    fallback_rule = min(unknown, key=lambda r: rule_sort_key(r.rule_id))
    fallback = _make(
        claim,
        DecisionLabel.NEEDS_INFO,
        fallback_rule.rule_id,
        f"Needs manual review: {fallback_rule.detail}",
    )
    question = " ".join(r.detail for r in unknown) + " " + " ".join(r.rule_id for r in unknown)
    rules = retrieve(question, conn, k=4, always=tuple(sorted({r.rule_id for r in unknown})))
    user = (
        f"Claim {claim.claim_id}: grade {claim.grade.value}, trip {claim.travel_start} to "
        f"{claim.travel_end}, prior approval ID: {claim.prior_approval_id or 'none'}.\n"
        "Bills:\n" + "\n".join(_bill_line(b) for b in bills) + "\n\n"
        "Rules the checker could not settle:\n"
        + "\n".join(f"- {r.rule_id}: {r.detail}" for r in unknown)
        + "\n\n"
        "Policy rules:\n" + "\n".join(f"{c.rule_id}: {c.text}" for c in rules)
    )
    try:
        answer = chat_json(JUDGE_SYSTEM, user)
        label = DecisionLabel(str(answer["decision"]).upper())
        rule_id = "R0" if label == DecisionLabel.APPROVE else str(answer["rule_id"]).strip()
        if rule_id not in policy_rule_ids():
            raise ValueError(f"unknown rule id {rule_id!r}")
        return _make(claim, label, rule_id, str(answer["reason"]))
    except LLMUnavailable as exc:
        log.info("claim %s: LLM unavailable, using NEEDS_INFO (%s)", claim.claim_id, exc)
    except Exception as exc:  # bad JSON, missing key, unknown rule: never trust it
        log.warning("claim %s: unusable LLM answer, using NEEDS_INFO (%s)", claim.claim_id, exc)
    return fallback


# ------------------------------------------------------------------ pipeline


def run(claim: ClaimInput, conn=None, use_llm: bool = True) -> Outcome:
    """Extract, check rules, decide. Does not write to the database."""
    bills = [extract(bill, use_llm=use_llm) for bill in claim.bills]
    results = evaluate(claim, bills, conn)
    decision = combine(claim, results)
    used_llm = False
    if decision is None:
        decision = judge(claim, bills, results, conn) if use_llm else _unsettled(claim, results)
        used_llm = use_llm
    return Outcome(decision, bills, results, used_llm)


def _unsettled(claim: ClaimInput, results: list[RuleResult]) -> Decision:
    first = min(
        (r for r in results if r.status == Status.UNKNOWN), key=lambda r: rule_sort_key(r.rule_id)
    )
    return _make(
        claim, DecisionLabel.NEEDS_INFO, first.rule_id, f"Needs manual review: {first.detail}"
    )


def decide(claim: ClaimInput, conn=None, use_llm: bool = True) -> Decision:
    """The public entry point. With a connection, the decision and audit record are stored."""
    outcome = run(claim, conn, use_llm)
    if conn is not None:
        persist(conn, claim, outcome)
    return outcome.decision


# ------------------------------------------------------------------ storage


def persist(conn, claim: ClaimInput, outcome: Outcome) -> bool:
    """Store the claim, its bills, the decision and an audit record. Returns False on failure.

    The caller owns the transaction (get_conn commits on exit). A failure here is logged
    and rolled back to a savepoint, so a storage problem never changes or hides the decision.
    """
    from psycopg import errors
    from psycopg.types.json import Jsonb

    decision = outcome.decision
    try:
        with conn.transaction():
            conn.execute(
                "INSERT INTO employees (employee_id, name, grade) VALUES (%s, %s, %s) ON "
                "CONFLICT DO NOTHING",
                (claim.employee_id, claim.employee_id, claim.grade.value),
            )
            conn.execute(
                """
                INSERT INTO claims (claim_id, employee_id, trip_purpose, travel_start, travel_end,
                                    submitted_on, prior_approval_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (claim_id) DO UPDATE SET trip_purpose = EXCLUDED.trip_purpose,
                    travel_start = EXCLUDED.travel_start, travel_end = EXCLUDED.travel_end,
                    submitted_on = EXCLUDED.submitted_on,
                    prior_approval_id = EXCLUDED.prior_approval_id
                """,
                (
                    claim.claim_id,
                    claim.employee_id,
                    claim.trip_purpose,
                    claim.travel_start,
                    claim.travel_end,
                    claim.submitted_on,
                    claim.prior_approval_id,
                ),
            )
            for source, bill in zip(claim.bills, outcome.bills):
                extra = bill.model_dump(
                    mode="json",
                    include={"bill_time", "travel_class", "pickup", "drop", "nights", "line_items"},
                )
                try:
                    with conn.transaction():  # savepoint: a duplicate bill must not abort the claim
                        conn.execute(
                            """
                            INSERT INTO bills (bill_id, claim_id, raw_text, vendor, bill_number,
                            bill_date,
                                               amount, category, gst_number, extracted,
                                               missing_fields)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (bill_id) DO UPDATE SET vendor = EXCLUDED.vendor,
                                bill_number = EXCLUDED.bill_number, bill_date = EXCLUDED.bill_date,
                                amount = EXCLUDED.amount, category = EXCLUDED.category,
                                gst_number = EXCLUDED.gst_number, extracted = EXCLUDED.extracted,
                                missing_fields = EXCLUDED.missing_fields
                            """,
                            (
                                bill.bill_id,
                                claim.claim_id,
                                read_text(source) or "(unreadable)",
                                bill.vendor,
                                bill.bill_number,
                                bill.bill_date,
                                bill.amount,
                                bill.category.value if bill.category else None,
                                bill.gst_number,
                                Jsonb(extra),
                                bill.missing_fields,
                            ),
                        )
                except errors.UniqueViolation:
                    log.info(
                        "bill %s is a duplicate of a stored bill; not stored again", bill.bill_id
                    )
            conn.execute(
                """
                INSERT INTO decisions (claim_id, decision, rule_id, reason, policy_version,
                model_version)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (claim_id, policy_version) DO UPDATE SET decision = EXCLUDED.decision,
                    rule_id = EXCLUDED.rule_id, reason = EXCLUDED.reason,
                    model_version = EXCLUDED.model_version, decided_at = now()
                """,
                (
                    decision.claim_id,
                    decision.decision.value,
                    decision.rule_id,
                    decision.reason,
                    decision.policy_version,
                    decision.model_version,
                ),
            )
            conn.execute(
                "INSERT INTO audit_log (claim_id, event, detail) VALUES (%s, %s, %s)",
                (
                    claim.claim_id,
                    "decided",
                    Jsonb(
                        {
                            "decision": decision.decision.value,
                            "rule_id": decision.rule_id,
                            "used_llm": outcome.used_llm,
                            "bills": [b.model_dump(mode="json") for b in outcome.bills],
                            "rules": [
                                {
                                    "rule_id": r.rule_id,
                                    "status": r.status.value,
                                    "bill_id": r.bill_id,
                                    "detail": r.detail,
                                }
                                for r in outcome.results
                                if r.status != Status.PASS
                            ],
                        }
                    ),
                ),
            )
        return True
    except Exception:
        log.exception("could not store the decision for claim %s", claim.claim_id)
        return False
