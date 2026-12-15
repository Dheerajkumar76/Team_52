"""Measure each index with EXPLAIN ANALYZE, before and after. Owner: Member 1.

    python -m scripts.load              # load the data first
    python -m scripts.explain_plans     # writes docs/query-plans/

For every query the system runs, this drops the indexes in db/indexes.sql, runs the
query several times and keeps the plan of the last (warm) run, then creates the indexes
and does the same again. The plans go to docs/query-plans/<query>_before.txt and
_after.txt, and a summary table to docs/query-plans/README.md.
The parameters are real values taken from the loaded data, not made up.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import psycopg

from app.db import get_conn

ROOT = Path(__file__).resolve().parent.parent
INDEXES = ROOT / "db" / "indexes.sql"
OUT = ROOT / "docs" / "query-plans"
RUNS = 5


def index_names() -> list[str]:
    return re.findall(r"CREATE INDEX IF NOT EXISTS (\w+)", INDEXES.read_text(encoding="utf-8"))


def sample_params(conn: psycopg.Connection) -> dict:
    """Real values from the data. The duplicate check uses a real vendor, date and amount
    with a bill number that is not in history: most bills are not duplicates, and a miss
    is the expensive case, because without an index the whole table must be scanned."""
    bill = conn.execute(
        """SELECT vendor, bill_number, claim_date, amount FROM claims_history
           ORDER BY history_id LIMIT 1"""
    ).fetchone()
    meal = conn.execute(
        """SELECT employee_id, claim_date FROM claims_history WHERE category = 'meal'
           GROUP BY employee_id, claim_date ORDER BY COUNT(*) DESC, employee_id LIMIT 1"""
    ).fetchone()
    claim = conn.execute("SELECT claim_id FROM claims ORDER BY claim_id LIMIT 1").fetchone()
    return {
        "bill": {**bill, "bill_number": "M-NOT-CLAIMED"},
        "employee_id": meal["employee_id"],
        "meal_date": meal["claim_date"],
        "claim_id": claim["claim_id"] if claim else "C0001",
    }


def queries(p: dict) -> list[tuple[str, str, str, tuple, str]]:
    """(file name, title, SQL, parameters, the table whose scan is measured)."""
    b = p["bill"]
    return [
        (
            "q1_history_duplicate",
            "Duplicate check against past bills (R1.5)",
            """SELECT history_id FROM claims_history
               WHERE vendor = %s AND bill_number = %s AND claim_date = %s AND amount = %s
               LIMIT 1""",
            (b["vendor"], b["bill_number"], b["claim_date"], b["amount"]),
            "claims_history",
        ),
        (
            "q2_daily_meal_total",
            "Daily meal total for one employee (R2.1)",
            """SELECT meal_total FROM employee_daily_meal_totals
               WHERE employee_id = %s AND meal_date = %s""",
            (p["employee_id"], p["meal_date"]),
            "claims_history",
        ),
        (
            "q3_employee_date_range",
            "One employee's past bills in a date range",
            """SELECT claim_date, vendor, amount, category FROM claims_history
               WHERE employee_id = %s AND claim_date BETWEEN %s AND %s ORDER BY claim_date""",
            (p["employee_id"], date(2026, 1, 1), date(2026, 3, 31)),
            "claims_history",
        ),
        (
            "q4_bills_of_claim",
            "Bills of one claim",
            "SELECT bill_id, raw_text, pdf_path FROM bills WHERE claim_id = %s ORDER BY bill_id",
            (p["claim_id"],),
            "bills",
        ),
    ]


def scan_on(plan: str, table: str) -> str:
    """How the plan reads the measured table: Seq Scan, Index Scan, and so on."""
    match = re.search(
        rf"(Seq Scan|Index Only Scan|Index Scan|Bitmap Heap Scan) (?:using \w+ )?on {table}\b", plan
    )
    return match.group(1) if match else "?"


def explain(conn: psycopg.Connection, sql: str, params: tuple) -> tuple[str, float]:
    plan = ""
    for _ in range(RUNS):
        rows = conn.execute("EXPLAIN (ANALYZE, BUFFERS) " + sql, params).fetchall()
        plan = "\n".join(next(iter(r.values())) for r in rows)
    ms = float(re.search(r"Execution Time: ([\d.]+) ms", plan).group(1))
    return plan, ms


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    results = []
    with get_conn() as conn:
        rows = conn.execute("SELECT COUNT(*) AS n FROM claims_history").fetchone()["n"]
        if rows == 0:
            raise SystemExit("claims_history is empty: run python -m scripts.load first")
        params = sample_params(conn)
        version = conn.execute("SHOW server_version").fetchone()["server_version"]

        for name in index_names():
            conn.execute(f"DROP INDEX IF EXISTS {name}")
        conn.execute("ANALYZE")
        before = {q[0]: explain(conn, q[2], q[3]) for q in queries(params)}

        conn.execute(INDEXES.read_text(encoding="utf-8"))
        conn.execute("ANALYZE")
        after = {q[0]: explain(conn, q[2], q[3]) for q in queries(params)}

    for name, title, sql, args, table in queries(params):
        for label, (plan, _) in (("before", before[name]), ("after", after[name])):
            text = f"-- {title}\n-- {label} indexes, PostgreSQL {version}, {rows} history rows\n"
            text += f"-- parameters: {args}\n{' '.join(sql.split())}\n\n{plan}\n"
            (OUT / f"{name}_{label}.txt").write_text(text, encoding="utf-8")
        scan_before = scan_on(before[name][0], table)
        scan_after = scan_on(after[name][0], table)
        results.append((name, title, before[name][1], after[name][1], scan_before, scan_after))

    lines = [
        "# Query plans: before and after indexes",
        "",
        f"Measured by `python -m scripts.explain_plans` on PostgreSQL {version} with "
        f"{rows:,} history rows. Times are the last of {RUNS} warm runs (EXPLAIN ANALYZE). "
        "Full plans are in the `_before.txt` and `_after.txt` files.",
        "",
        "| Query | Before | After | Speed-up | Scan before | Scan after |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name, title, ms_b, ms_a, s_b, s_a in results:
        lines.append(
            f"| {title} (`{name}`) | {ms_b:.3f} ms | {ms_a:.3f} ms | "
            f"{ms_b / ms_a:.0f}x | {s_b} | {s_a} |"
        )
    lines += ["", "Indexes are defined, with the reason for each, in `db/indexes.sql`."]
    (OUT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[4:]))


if __name__ == "__main__":
    main()
