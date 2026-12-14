# AI Usage Log

This log records the AI tools used during development and concrete mistakes caught by the team during review and testing.

## Tools Used
- Antigravity / Gemini coding assistant for scaffolding, boilerplate, FastAPI endpoints, evaluation scripts, tests, and documentation.

## Mistakes Caught & How We Fixed Them

1. **Broken virtual environment symlink & Python version mismatch**:
   - *What happened*: The initial `.venv/bin/python` pointed to a Python binary in an unrelated sibling project (`../vistas/.venv/bin/python`), which failed inside the workspace sandbox, and the host `python3` was Python 3.15 while `requirements.txt` pins `pandas==2.2.3` and `pydantic==2.10.4` (which lack prebuilt wheels for 3.15 and try to compile from source).
   - *How we caught it*: Running `.venv/bin/pytest` immediately failed with `operation not permitted` / `no such file`, and `pip install` started building `pandas` and `pydantic-core` from source.
   - *Fix*: Cleared `.venv` with `python3 -m venv .venv --clear` and pinned `python:3.13-slim` in `Dockerfile` and Python `3.13` in `.github/workflows/ci.yml` to match `requirements.txt`.

2. **API endpoint crashing when `DATABASE_URL` is unset in smoke tests**:
   - *What happened*: A naive FastAPI `Depends(get_conn)` dependency calls `app.config.database_url()`, which raises `RuntimeError` if `DATABASE_URL` is not set—breaking `POST /claims` smoke tests and local stub runs without Postgres.
   - *How we caught it*: Reviewed `app/config.py` (`database_url()` raises `RuntimeError`) and `app/decide.py` (`conn=None` default) before writing `tests/test_api.py`.
   - *Fix*: Implemented `get_db_conn()` in `app/main.py` to yield `None` when `DATABASE_URL` is unset (or Postgres is unreachable, with a structured warning log), allowing `POST /claims` to run in stub/stateless mode while `GET /claims/{claim_id}` explicitly returns `503` when no DB connection is available.

3. **`eval/evaluate.py` failing on claim-type breakdown without `--claims`**:
   - *What happened*: An initial evaluation design assumed a `category` column in `data/labels/dev.csv`, whereas the shared contract in `app/schemas.py` (`PREDICTION_COLUMNS`) only specifies `claim_id,decision,rule_id`.
   - *How we caught it*: Checked `PREDICTION_COLUMNS` in `app/schemas.py` and the spec ("Judges re-run this from the README, so it must run with one command").
   - *Fix*: Added an optional `--claims` flag for bill-category grouping and fell back to grouping by policy rule group (`R0` Approved, `R1` General, `R2` Meals, `R3` Cabs, `R4` Hotels, `R5` Trains, `R6` Other) inferred from `rule_id` so one-command evaluation always prints accuracy by claim type.
