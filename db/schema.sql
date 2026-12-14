-- Expense Claim Checker: database schema (PostgreSQL 16). Owner: Member 1.
--
-- Design notes:
-- * Columns that SQL queries filter or aggregate on (vendor, bill number, date,
--   amount, category) are typed columns. Everything else the extractor finds
--   (time, class, nights, line items) lives in bills.extracted as JSONB, so a new
--   extracted field does not need a schema change.
-- * Bill fields are nullable on purpose: messy bills have missing fields, and the
--   engine must answer NEEDS_INFO for them instead of failing to insert.
-- * Indexes beyond primary keys and the duplicate-bill constraint are NOT created
--   here. They go in db/indexes.sql, each added only with EXPLAIN ANALYZE plans
--   from before and after, saved in docs/query-plans/.

CREATE TABLE IF NOT EXISTS employees (
    employee_id  TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    grade        TEXT NOT NULL CHECK (grade IN ('G1', 'G2', 'G3', 'G4'))
);

CREATE TABLE IF NOT EXISTS claims (
    claim_id           TEXT PRIMARY KEY,
    employee_id        TEXT NOT NULL REFERENCES employees (employee_id),
    trip_purpose       TEXT NOT NULL,
    travel_start       DATE NOT NULL,
    travel_end         DATE NOT NULL,
    submitted_on       DATE NOT NULL,
    prior_approval_id  TEXT,
    CHECK (travel_end >= travel_start),
    CHECK (submitted_on >= travel_start)
);

CREATE TABLE IF NOT EXISTS bills (
    bill_id         TEXT PRIMARY KEY,
    claim_id        TEXT NOT NULL REFERENCES claims (claim_id),
    raw_text        TEXT NOT NULL,
    vendor          TEXT,
    bill_number     TEXT,
    bill_date       DATE,
    amount          NUMERIC(10, 2) CHECK (amount > 0),
    category        TEXT CHECK (category IN ('meal', 'cab', 'hotel', 'train', 'other')),
    gst_number      TEXT,
    extracted       JSONB NOT NULL DEFAULT '{}'::jsonb,
    missing_fields  TEXT[] NOT NULL DEFAULT '{}'
);

-- R1.5: the same bill cannot be stored twice. Rows with a NULL in any of these
-- columns do not collide, which is intended: those bills are NEEDS_INFO under R1.1.
-- The loader catches the violation (ON CONFLICT) and records a REJECT under R1.5.
CREATE UNIQUE INDEX IF NOT EXISTS bills_no_duplicates
    ON bills (vendor, bill_number, bill_date, amount);

CREATE TABLE IF NOT EXISTS decisions (
    decision_id     BIGSERIAL PRIMARY KEY,
    claim_id        TEXT NOT NULL REFERENCES claims (claim_id),
    decision        TEXT NOT NULL CHECK (decision IN ('APPROVE', 'REJECT', 'NEEDS_INFO')),
    rule_id         TEXT NOT NULL CHECK (rule_id ~ '^R[0-9]+(\.[0-9]+)?$'),
    reason          TEXT NOT NULL,
    policy_version  TEXT NOT NULL,
    model_version   TEXT NOT NULL,
    decided_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- A claim is decided once per policy version; re-running after a policy change
    -- adds a new row instead of overwriting the old decision.
    UNIQUE (claim_id, policy_version)
);

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id    BIGSERIAL PRIMARY KEY,
    claim_id    TEXT NOT NULL REFERENCES claims (claim_id),
    event       TEXT NOT NULL,
    detail      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- About 50,000 past claims, used for the duplicate check across claims (R1.5),
-- the daily meal cap across claims (R2.1), and the indexing evidence.
CREATE TABLE IF NOT EXISTS claims_history (
    history_id   BIGSERIAL PRIMARY KEY,
    employee_id  TEXT NOT NULL REFERENCES employees (employee_id),
    claim_date   DATE NOT NULL,
    vendor       TEXT NOT NULL,
    bill_number  TEXT NOT NULL,
    amount       NUMERIC(10, 2) NOT NULL CHECK (amount > 0),
    category     TEXT NOT NULL CHECK (category IN ('meal', 'cab', 'hotel', 'train', 'other'))
);

-- R2.1: meal spend per employee per day across current bills and history,
-- computed in SQL rather than by looping in Python.
CREATE OR REPLACE VIEW employee_daily_meal_totals AS
SELECT employee_id, meal_date, SUM(amount) AS meal_total, COUNT(*) AS bill_count
FROM (
    SELECT c.employee_id, b.bill_date AS meal_date, b.amount
    FROM bills b
    JOIN claims c ON c.claim_id = b.claim_id
    WHERE b.category = 'meal' AND b.bill_date IS NOT NULL AND b.amount IS NOT NULL
    UNION ALL
    SELECT employee_id, claim_date, amount
    FROM claims_history
    WHERE category = 'meal'
) AS meals
GROUP BY employee_id, meal_date;
