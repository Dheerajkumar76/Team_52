"""Load the generated data into PostgreSQL. Owner: Member 1.

    python -m scripts.generate_data     # first, if data/raw/ does not exist yet
    python -m scripts.load              # apply schema and migrations, then reload all data
    python -m scripts.load --reset      # drop every table first (after a schema change)

If data/raw_hard/ exists (python -m scripts.generate_hard), its claims, bills and planted
history rows are loaded as well, next to the main set.

Reads DATABASE_URL from .env. A reload replaces all data, including stored decisions.
Everything runs in one transaction: if any step fails, the database is left unchanged.

Bills are loaded as submitted (text or PDF path). Their extracted fields stay empty
until the engine extracts them and calls app.repository.save_extraction().
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import psycopg

from app.db import get_conn

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
HARD = ROOT / "data" / "raw_hard"  # optional: loaded too when scripts.generate_hard has run
SCHEMA = ROOT / "db" / "schema.sql"
MIGRATIONS = ROOT / "db" / "migrations"
INDEXES = ROOT / "db" / "indexes.sql"

DATA_TABLES = ["audit_log", "decisions", "bills", "claims", "claims_history", "employees"]


def apply_schema(conn: psycopg.Connection, reset: bool = False) -> list[str]:
    """Create the schema, run every migration in file-name order, then create the indexes."""
    if reset:
        conn.execute("DROP VIEW IF EXISTS employee_daily_meal_totals")
        for table in DATA_TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    conn.execute(SCHEMA.read_text(encoding="utf-8"))
    applied = []
    for path in sorted(MIGRATIONS.glob("*.sql")):
        conn.execute(path.read_text(encoding="utf-8"))
        applied.append(path.name)
    conn.execute(INDEXES.read_text(encoding="utf-8"))
    return applied


def read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load_all(
    conn: psycopg.Connection, raw_dir: Path = RAW, hard_dir: Path | None = HARD
) -> dict[str, int]:
    """Replace all data with the files in raw_dir. Returns row counts per table."""
    missing = [
        n
        for n in ("employees.csv", "claims_history.csv", "claims.jsonl")
        if not (raw_dir / n).exists()
    ]
    if missing:
        raise SystemExit(f"missing {missing} in {raw_dir}: run python -m scripts.generate_data")

    conn.execute("TRUNCATE " + ", ".join(DATA_TABLES) + " RESTART IDENTITY")

    employees = read_csv(raw_dir / "employees.csv")
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO employees (employee_id, name, grade) VALUES (%s, %s, %s)",
            [(e["employee_id"], e["name"], e["grade"]) for e in employees],
        )

    # COPY is the fast path for the 50,000 history rows.
    history = read_csv(raw_dir / "claims_history.csv")
    if hard_dir is not None and (hard_dir / "claims_history_extra.csv").exists():
        history += read_csv(hard_dir / "claims_history_extra.csv")
    columns = ["employee_id", "claim_date", "vendor", "bill_number", "amount", "category"]
    with conn.cursor() as cur:
        with cur.copy(f"COPY claims_history ({', '.join(columns)}) FROM STDIN") as copy:
            for row in history:
                copy.write_row([row[c] for c in columns])

    claims = []
    for folder in [raw_dir] + ([hard_dir] if hard_dir is not None else []):
        if (folder / "claims.jsonl").exists():
            with open(folder / "claims.jsonl", encoding="utf-8") as f:
                claims += [json.loads(line) for line in f if line.strip()]
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO claims (claim_id, employee_id, trip_purpose, travel_start, travel_end,
                                   submitted_on, prior_approval_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            [
                (
                    c["claim_id"],
                    c["employee_id"],
                    c["trip_purpose"],
                    c["travel_start"],
                    c["travel_end"],
                    c["submitted_on"],
                    c["prior_approval_id"],
                )
                for c in claims
            ],
        )
        cur.executemany(
            "INSERT INTO bills (bill_id, claim_id, raw_text, pdf_path) VALUES (%s, %s, %s, %s)",
            [
                (b["bill_id"], c["claim_id"], b["raw_text"], b["pdf_path"])
                for c in claims
                for b in c["bills"]
            ],
        )

    conn.execute("ANALYZE")
    counts = {}
    for table in ["employees", "claims_history", "claims", "bills"]:
        counts[table] = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reset", action="store_true", help="drop all tables before loading")
    args = parser.parse_args()
    with get_conn() as conn:
        applied = apply_schema(conn, reset=args.reset)
        counts = load_all(conn)
    print(f"migrations applied: {applied or 'none'}")
    print("loaded: " + ", ".join(f"{t}={n}" for t, n in counts.items()))


if __name__ == "__main__":
    main()
