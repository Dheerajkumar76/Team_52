# Query plans: before and after indexes

Measured by `python -m scripts.explain_plans` on PostgreSQL 18.6 with 50,010 history rows. Times are the last of 5 warm runs (EXPLAIN ANALYZE). Full plans are in the `_before.txt` and `_after.txt` files.

| Query | Before | After | Speed-up | Scan before | Scan after |
| --- | --- | --- | --- | --- | --- |
| Duplicate check against past bills (R1.5) (`q1_history_duplicate`) | 8.404 ms | 0.018 ms | 467x | Seq Scan | Index Scan |
| Daily meal total for one employee (R2.1) (`q2_daily_meal_total`) | 9.327 ms | 0.073 ms | 128x | Seq Scan | Index Scan |
| One employee's past bills in a date range (`q3_employee_date_range`) | 5.807 ms | 0.088 ms | 66x | Seq Scan | Bitmap Heap Scan |
| Bills of one claim (`q4_bills_of_claim`) | 0.347 ms | 0.024 ms | 14x | Seq Scan | Index Scan |

Indexes are defined, with the reason for each, in `db/indexes.sql`.
