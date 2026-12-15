# Data model

The system stores claims, bills, decisions and their audit trail in PostgreSQL. The schema
is `db/schema.sql`, changes since then are in `db/migrations/`, and indexes are in
`db/indexes.sql`. `python -m scripts.load` applies all three, in that order.

## Why relational

Every policy rule that spans more than one bill is a question about related rows: is this
bill already in history (R1.5), what has this employee spent on meals today across claims
and history (R2.1), which grade is this employee (meal cap R2.1, train class R5.1). Those
are joins, sums and equality lookups, which a relational database does exactly, inside
transactions, with constraints that refuse bad data before it reaches the engine.

## Tables

| Table | Rows (loaded) | Holds | Key constraints |
| --- | --- | --- | --- |
| `employees` | 300 | employee and grade | grade must be G1 to G4 |
| `claims` | 210 | claim form | FK to employees; travel end not before start; submitted not before travel start |
| `bills` | 978 | each bill as submitted, then what was extracted | FK to claims; amount > 0; category from a fixed list; text or PDF required; unique bill key |
| `claims_history` | 50,010 | past reimbursed bills | FK to employees; amount > 0; category from a fixed list |
| `decisions` | one per claim and policy version | decision, rule, reason, versions | decision from a fixed list; rule ID must match `R<n>` or `R<n>.<n>`; unique per claim and policy version |
| `audit_log` | one per decision run | every decision, with what triggered it | FK to claims |

`employee_daily_meal_totals` is a view that adds current meal bills to past meals, per
employee per day. It does the R2.1 arithmetic in SQL, so the engine never loops over rows.

## Design choices

- **Typed columns for what queries use, JSONB for the rest.** Vendor, bill number, date,
  amount and category are columns, because the duplicate check and meal totals filter and
  sum on them. Everything else the extractor finds (cab time, train class, nights, line
  items) is stored whole in `bills.extracted` as JSONB. A new extracted field then needs no
  schema change.
- **Bill fields are nullable on purpose.** A bill with no readable total must still be
  stored, so the engine can answer NEEDS_INFO for it instead of failing on insert.
- **Duplicates are blocked by the database, not by code.** The unique index
  `bills_no_duplicates` on (vendor, bill number, date, amount) makes a second copy of a bill
  impossible to store. `app.repository.save_extraction()` catches the violation, records
  `duplicate_of`, and leaves the duplicate's key columns empty, so it is never counted twice
  in meal totals. Bills with a missing key field never collide, which is intended: those
  are NEEDS_INFO under R1.1.
- **Decisions are versioned, the audit log is append-only.** Re-deciding a claim under the
  same policy version replaces the decision. A new policy version adds a new row, so old
  decisions stay explainable. Every run is written to `audit_log` in the same transaction
  as the decision, so a decision never exists without its audit record.
- **All SQL lives in `app/repository.py` and `scripts/`, parameterised.** The engine calls
  functions and never builds SQL strings, so user text cannot become SQL.

## Schema change by migration

`001_pdf_bills_and_duplicates.sql` makes `bills.raw_text` nullable (about a quarter of bills
are PDF-only), adds `pdf_path` and `duplicate_of`, and adds a check that every bill has text
or a PDF. It was written as a migration rather than an edit to `schema.sql`, so a database
that already exists can be upgraded in place. Each migration is safe to run more than once.

## Indexes, and the evidence for each

Each index serves a query the system actually runs, and was measured with
`python -m scripts.explain_plans` (exact numbers and full plans in
[`query-plans/`](query-plans/README.md); they vary a little from run to run):

| Index | Query it serves | Effect at 50,000 history rows |
| --- | --- | --- |
| `claims_history_bill_key` (bill_number, vendor, claim_date, amount) | duplicate check against history (R1.5) | full scan to index scan, about 100x faster or more |
| `claims_history_employee_date` (employee_id, claim_date) | daily meal total (R2.1); one employee's bills in a date range | full scan to index scan, about 60x to 100x faster |
| `bills_claim_id` (claim_id) | bills of one claim; the meal-total view's join | full scan to index scan, about 7x faster |

The duplicate check is measured for a bill that is *not* in history, because that is the
common case and the expensive one: without the index, the whole table is read to prove a
bill is new. `bill_number` leads the index because it is the most selective column.
Foreign keys are not indexed automatically in PostgreSQL, which is why `bills_claim_id` is
added. No other indexes are created: each one slows inserts and takes space, and the rest
of the tables are small enough that a full scan is already fast.

## At 50 million rows

- **Partition `claims_history` by month on `claim_date`** (range partitioning). Duplicate
  checks and meal totals always carry a date, so PostgreSQL reads one partition instead of
  the whole table (partition pruning). Old partitions can be detached and archived without
  touching current data.
- **Keep the same two indexes per partition.** PostgreSQL creates them on each partition.
- **Load history with `COPY`, as `scripts/load.py` already does**, not row-by-row inserts.
- **Consider a BRIN index on `claim_date`** if history is appended in date order: it is
  tiny and suits time-ordered data, though the B-tree indexes above stay for lookups.
- **Move `audit_log` to monthly partitions too**, as it grows with every decision run.
