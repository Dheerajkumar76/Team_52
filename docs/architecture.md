# Architecture

This document describes the end-to-end Expense Claim Checker pipeline and how the three layers meet through the shared contracts in [`app/schemas.py`](../app/schemas.py).

## Pipeline Overview

```text
ClaimInput (JSON / FastAPI POST /claims)
  │
  ▼
app/main.py (FastAPI)
  ├── Input validation (Pydantic ClaimInput -> 422 on bad dates, empty bills, unknown grade)
  ├── DB dependency (app/db.py get_conn() -> yields psycopg Connection or None)
  └── Calls decide(claim, conn=conn)
        │
        ▼
      app/decide.py (Decision Engine - Member 2)
        ├── 1. Extract fields per bill (app/extract.py: regex first, LLM JSON fallback)
        ├── 2. Deterministic rules (app/rules.py + PostgreSQL queries for R1.5 & R2.1)
        ├── 3. Policy retrieval (app/retrieve.py: rule chunks from policy/policy.md)
        └── 4. LLM judgement fallback (app/llm.py: only when rules cannot settle)
        │
        ▼
      Decision (claim_id, decision, rule_id, reason, policy_version, model_version)
  │
  ▼
Structured JSON log + HTTP 200 response
```

## Why Rules vs. LLM

- **Deterministic rules for arithmetic, dates, and cross-claim checks**: Rules such as date bounds (`R1.3`, `R1.4`), daily meal caps (`R2.1`), hotel per-night caps (`R4.1`, `R4.2`), cab time/amount caps (`R3.1`, `R3.3`), train class by grade (`R5.1`), and duplicate bills (`R1.5`) are exact and reproducible in Python + PostgreSQL. Using an LLM for arithmetic or cross-claim sums would be slower, costlier, and error-prone.
- **SQL for cross-claim state**: `db/schema.sql` enforces duplicate detection via the `bills_no_duplicates` unique index on `(vendor, bill_number, bill_date, amount)` and computes daily meal totals via the `employee_daily_meal_totals` view (`SUM(amount) OVER ...` / `GROUP BY`).
- **LLM only for messy extraction and edge-case judgement**: Regex handles clean structured fields first; the LLM is reserved for unstructured/handwritten bill text and ambiguous cases that deterministic rules cannot settle.

## API & Observability (`app/main.py`)

- `POST /claims`: validates `ClaimInput`, invokes `decide(claim, conn=conn)`, and emits a single-line JSON log with `claim_id`, `decision`, `rule_id`, `policy_version`, `model_version`, and `latency_ms`.
- `GET /claims/{claim_id}`: queries `decisions` and `audit_log` in PostgreSQL using parameterised queries (`%s`) and returns `404` if missing or `503` if the database is unavailable.
- `GET /health` and `GET /version`: liveness and deployment traceability (`GIT_SHA`, `POLICY_VERSION`, `MODEL_VERSION`).
- Custom exception handlers ensure `422`, `404`/`503`, and `500` responses always return structured JSON without leaking stack traces.
