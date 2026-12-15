"""Database tests: schema, constraints, loader and repository. Owner: Member 1.

These need a PostgreSQL database they are allowed to wipe. Set TEST_DATABASE_URL to
run them (never point it at the database you work in); otherwise they are skipped.

    set TEST_DATABASE_URL=postgresql://claims:change-me@localhost:5432/claims_test
    pytest tests/test_db.py
"""

import os
from datetime import date
from decimal import Decimal

import pytest

psycopg = pytest.importorskip("psycopg")
from psycopg.rows import dict_row  # noqa: E402

from app import repository  # noqa: E402
from app.schemas import Decision, ExtractedBill  # noqa: E402
from scripts.load import HARD, RAW, apply_schema, load_all  # noqa: E402

TEST_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL is not set")


@pytest.fixture
def conn():
    with psycopg.connect(TEST_URL, row_factory=dict_row) as c:
        apply_schema(c, reset=True)
        c.execute("INSERT INTO employees VALUES ('E1', 'Test Person', 'G2')")
        c.execute(
            """INSERT INTO claims VALUES
               ('C1', 'E1', 'Client visit', '2026-11-03', '2026-11-05', '2026-11-10', NULL)"""
        )
        for bill_id in ("B1", "B2", "B3"):
            c.execute(
                "INSERT INTO bills (bill_id, claim_id, raw_text) VALUES (%s, 'C1', 'text')",
                (bill_id,),
            )
        yield c
        c.rollback()


def extracted(bill_id, amount="400", bill_number="M-1", category="meal"):
    return ExtractedBill(
        bill_id=bill_id,
        vendor="Kaveri Mess",
        bill_number=bill_number,
        bill_date=date(2026, 11, 3),
        amount=Decimal(amount),
        category=category,
    )


def test_bill_needs_text_or_pdf(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO bills (bill_id, claim_id) VALUES ('B9', 'C1')")


def test_pdf_only_bill_is_allowed(conn):
    conn.execute("INSERT INTO bills (bill_id, claim_id, pdf_path) VALUES ('B9', 'C1', 'x.pdf')")


def test_negative_amount_is_rejected(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE bills SET amount = -5 WHERE bill_id = 'B1'")


def test_invalid_rule_id_is_rejected(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            """INSERT INTO decisions (claim_id, decision, rule_id, reason, policy_version,
                                      model_version)
               VALUES ('C1', 'APPROVE', 'X1', 'r', 'v1', 'm')"""
        )


def test_duplicate_bill_is_detected_by_the_unique_index(conn):
    assert repository.save_extraction(conn, extracted("B1")) is None
    assert repository.save_extraction(conn, extracted("B2")) == "B1"
    row = conn.execute("SELECT amount, duplicate_of FROM bills WHERE bill_id = 'B2'").fetchone()
    assert row == {"amount": None, "duplicate_of": "B1"}


def test_saving_the_same_bill_again_is_not_a_duplicate(conn):
    repository.save_extraction(conn, extracted("B1"))
    assert repository.save_extraction(conn, extracted("B1")) is None


def test_daily_meal_total_adds_history_and_skips_duplicates(conn):
    conn.execute(
        """INSERT INTO claims_history (employee_id, claim_date, vendor, bill_number, amount,
                                       category)
           VALUES ('E1', '2026-11-03', 'Other Cafe', 'M-77', 250, 'meal')"""
    )
    repository.save_extraction(conn, extracted("B1", "400"))
    repository.save_extraction(conn, extracted("B2", "400"))  # duplicate of B1
    repository.save_extraction(conn, extracted("B3", "100", bill_number="M-2"))
    assert repository.daily_meal_total(conn, "E1", date(2026, 11, 3)) == Decimal("750")
    assert repository.daily_meal_total(conn, "E1", date(2026, 11, 4)) == Decimal("0")


def test_history_duplicate_lookup(conn):
    conn.execute(
        """INSERT INTO claims_history (employee_id, claim_date, vendor, bill_number, amount,
                                       category)
           VALUES ('E1', '2026-11-03', 'QuickGo Taxi', 'CB-9', 500, 'cab')"""
    )
    args = ("QuickGo Taxi", "CB-9", date(2026, 11, 3))
    assert repository.find_history_duplicate(conn, *args, Decimal("500")) is not None
    assert repository.find_history_duplicate(conn, *args, Decimal("501")) is None


def test_save_decision_replaces_decision_and_keeps_audit_history(conn):
    first = Decision(
        claim_id="C1",
        decision="NEEDS_INFO",
        rule_id="R1.1",
        reason="r",
        policy_version="v1",
        model_version="m1",
    )
    repository.save_decision(conn, first)
    repository.save_decision(
        conn, first.model_copy(update={"decision": "APPROVE", "rule_id": "R0"})
    )
    rows = conn.execute("SELECT decision, rule_id FROM decisions").fetchall()
    assert rows == [{"decision": "APPROVE", "rule_id": "R0"}]
    assert conn.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"] == 2


def test_get_claim_round_trips(conn):
    claim = repository.get_claim(conn, "C1")
    assert claim.grade.value == "G2" and len(claim.bills) == 3
    assert repository.get_claim(conn, "nope") is None


@pytest.mark.skipif(not (RAW / "claims.jsonl").exists(), reason="run scripts.generate_data first")
def test_loader_loads_everything_and_can_run_twice(conn):
    first = load_all(conn)
    second = load_all(conn)
    assert first == second
    assert first["claims"] >= 130 and first["claims_history"] >= 50_000
    pdf_only = conn.execute("SELECT COUNT(*) AS n FROM bills WHERE raw_text IS NULL").fetchone()
    assert pdf_only["n"] > 0


@pytest.mark.skipif(not (HARD / "claims.jsonl").exists(), reason="run scripts.generate_hard first")
def test_loader_includes_the_hard_set(conn):
    counts = load_all(conn)
    hard = conn.execute("SELECT COUNT(*) AS n FROM claims WHERE claim_id LIKE 'H%%'").fetchone()
    assert hard["n"] == 80 and counts["claims"] == 210
