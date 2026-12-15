"""Database access for the decision engine. Owner: Member 1 (used by Member 2).

All SQL the engine needs lives here, so the engine never builds queries itself.
Every query is parameterised. Pass a connection from app.db.get_conn().

    with get_conn() as conn:
        claim = get_claim(conn, "C0001")
        dup_of = save_extraction(conn, extracted_bill)
        total = daily_meal_total(conn, claim.employee_id, some_date)
        save_decision(conn, decision, detail={"triggered": ["R2.1"]})
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb

from app.schemas import BillInput, ClaimInput, Decision, DecisionLabel, ExtractedBill


def get_claim(conn: psycopg.Connection, claim_id: str) -> ClaimInput | None:
    """The claim form and its bills as submitted, or None if there is no such claim."""
    row = conn.execute(
        """SELECT c.claim_id, c.employee_id, e.grade, c.trip_purpose, c.travel_start,
                  c.travel_end, c.submitted_on, c.prior_approval_id
           FROM claims c JOIN employees e ON e.employee_id = c.employee_id
           WHERE c.claim_id = %s""",
        (claim_id,),
    ).fetchone()
    if row is None:
        return None
    bills = conn.execute(
        "SELECT bill_id, raw_text, pdf_path FROM bills WHERE claim_id = %s ORDER BY bill_id",
        (claim_id,),
    ).fetchall()
    return ClaimInput(**row, bills=[BillInput(**b) for b in bills])


def list_claim_ids(conn: psycopg.Connection) -> list[str]:
    return [r["claim_id"] for r in conn.execute("SELECT claim_id FROM claims ORDER BY claim_id")]


def find_history_duplicate(
    conn: psycopg.Connection, vendor: str, bill_number: str, bill_date: date, amount: Decimal
) -> int | None:
    """history_id of a past reimbursed bill with the same key (R1.5), or None."""
    row = conn.execute(
        """SELECT history_id FROM claims_history
           WHERE vendor = %s AND bill_number = %s AND claim_date = %s AND amount = %s
           LIMIT 1""",
        (vendor, bill_number, bill_date, amount),
    ).fetchone()
    return row["history_id"] if row else None


def save_extraction(conn: psycopg.Connection, bill: ExtractedBill) -> str | None:
    """Store what was extracted from one bill.

    Returns the bill_id this bill duplicates (R1.5) if another bill in the database
    already has the same vendor, bill number, date and amount; otherwise None.
    The unique index bills_no_duplicates is what detects it. A duplicate keeps its
    key columns NULL and records duplicate_of instead.
    """
    extracted = Jsonb(bill.model_dump(mode="json"))
    category = bill.category.value if bill.category else None
    try:
        with conn.transaction():  # a savepoint: a unique violation undoes only this update
            conn.execute(
                """UPDATE bills SET vendor = %s, bill_number = %s, bill_date = %s, amount = %s,
                          category = %s, gst_number = %s, extracted = %s, missing_fields = %s,
                          duplicate_of = NULL
                   WHERE bill_id = %s""",
                (
                    bill.vendor,
                    bill.bill_number,
                    bill.bill_date,
                    bill.amount,
                    category,
                    bill.gst_number,
                    extracted,
                    bill.missing_fields,
                    bill.bill_id,
                ),
            )
        return None
    except psycopg.errors.UniqueViolation:
        original = conn.execute(
            """SELECT bill_id FROM bills
               WHERE vendor = %s AND bill_number = %s AND bill_date = %s AND amount = %s""",
            (bill.vendor, bill.bill_number, bill.bill_date, bill.amount),
        ).fetchone()["bill_id"]
        conn.execute(
            """UPDATE bills SET vendor = NULL, bill_number = NULL, bill_date = NULL,
                      amount = NULL, category = %s, gst_number = %s, extracted = %s,
                      missing_fields = %s, duplicate_of = %s
               WHERE bill_id = %s""",
            (category, bill.gst_number, extracted, bill.missing_fields, original, bill.bill_id),
        )
        return original


def daily_meal_total(conn: psycopg.Connection, employee_id: str, day: date) -> Decimal:
    """Meal spend for one employee on one day (R2.1): past reimbursed meals plus the
    meal bills already saved with save_extraction(). Duplicates are not counted."""
    row = conn.execute(
        """SELECT meal_total FROM employee_daily_meal_totals
           WHERE employee_id = %s AND meal_date = %s""",
        (employee_id, day),
    ).fetchone()
    return row["meal_total"] if row else Decimal("0")


def save_decision(conn: psycopg.Connection, decision: Decision, detail: dict | None = None) -> None:
    """Store a decision and its audit record together, in one transaction.

    Re-deciding a claim under the same policy version replaces the earlier decision;
    the audit log keeps every run.
    """
    with conn.transaction():
        conn.execute(
            """INSERT INTO decisions (claim_id, decision, rule_id, reason, policy_version,
                                      model_version)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (claim_id, policy_version) DO UPDATE
               SET decision = EXCLUDED.decision, rule_id = EXCLUDED.rule_id,
                   reason = EXCLUDED.reason, model_version = EXCLUDED.model_version,
                   decided_at = now()""",
            (
                decision.claim_id,
                DecisionLabel(decision.decision).value,
                decision.rule_id,
                decision.reason,
                decision.policy_version,
                decision.model_version,
            ),
        )
        conn.execute(
            "INSERT INTO audit_log (claim_id, event, detail) VALUES (%s, %s, %s)",
            (
                decision.claim_id,
                "decided",
                Jsonb({**decision.model_dump(mode="json"), **(detail or {})}),
            ),
        )
