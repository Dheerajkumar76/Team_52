-- Indexes for the queries the system actually runs. Owner: Member 1.
--
-- Each index below exists because scripts/explain_plans.py measured the query with and
-- without it (EXPLAIN ANALYZE, saved in docs/query-plans/). Indexes that did not help
-- are not added: every index slows inserts and takes space.
-- Safe to run more than once. scripts/load.py applies this after the schema and migrations.

-- Q1. Duplicate check against past reimbursed bills (R1.5), from
-- app.repository.find_history_duplicate: equality on all four key columns.
-- bill_number comes first because it is the most selective column.
CREATE INDEX IF NOT EXISTS claims_history_bill_key
    ON claims_history (bill_number, vendor, claim_date, amount);

-- Q2 and Q3. One employee's past bills by date: the daily meal total (R2.1, through the
-- employee_daily_meal_totals view) and claims by employee and date range.
-- Equality on employee_id first, then a range on claim_date.
CREATE INDEX IF NOT EXISTS claims_history_employee_date
    ON claims_history (employee_id, claim_date);

-- Q4. Bills of one claim (app.repository.get_claim, and the meal-total view's join).
-- Foreign keys are not indexed automatically in PostgreSQL.
CREATE INDEX IF NOT EXISTS bills_claim_id ON bills (claim_id);
