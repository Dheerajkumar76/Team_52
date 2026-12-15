# Runbook

Operational guide to set up, run, test, evaluate, and deploy the Expense Claim Checker.

## 1. Local Setup

Requires Python 3.10+ (tested on 3.13), Git, and Docker (for PostgreSQL).

```bash
cp .env.example .env
# Edit .env to set POSTGRES_PASSWORD, DATABASE_URL, and LLM API keys
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## 2. Run Locally

### Start PostgreSQL only
```bash
docker compose up -d db
```
`db/schema.sql` is mounted into `/docker-entrypoint-initdb.d/01_schema.sql` and runs automatically when the volume is first created. To reset the database from scratch:
```bash
docker compose down -v && docker compose up -d db
```

### Start the FastAPI server
```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
Verify:
- `curl http://localhost:8000/health`
- `curl http://localhost:8000/version`
- Open `http://localhost:8000/docs` in a browser for OpenAPI Swagger UI.

## 3. Run Everything with Docker Compose

To build and start both PostgreSQL and the API container:
```bash
docker compose up --build
```
The `api` service waits for `db` to pass its `pg_isready` healthcheck before starting `uvicorn app.main:app --host 0.0.0.0 --port 8000`.

## 4. Test & Lint

Run all unit tests (schemas, API smoke/validation tests, baseline/evaluation tests):
```bash
pytest
```

Run linter:
```bash
ruff check .
```

## 5. Baseline & Evaluation

### Run a baseline
Majority-class baseline from labels:
```bash
python -m eval.baseline --mode majority --labels data/labels/dev.csv --output predictions/baseline_dev.csv
```

Keyword-only baseline from claims JSON/JSONL:
```bash
python -m eval.baseline --mode keyword --claims data/dev_claims.jsonl --output predictions/baseline_dev.csv
```

### Evaluate predictions
One-command evaluation (prints decision accuracy, rule-ID accuracy, confusion matrix, per-class P/R/F1, and accuracy by claim type):
```bash
python -m eval.evaluate --labels data/labels/dev.csv --predictions predictions/dev_predictions.csv
```
Optionally pass `--claims data/dev_claims.jsonl` to group accuracy by bill category (`meal`, `cab`, `hotel`, `train`, `other`, `mixed`), and `--json-out predictions/eval_dev.json` to save metrics as JSON.

## 6. Deployment Notes

The `Dockerfile` builds a self-contained image exposing port `8000`. To deploy on Render, Fly.io, or Hugging Face Spaces:
1. Point the platform to `Dockerfile`.
2. Set environment variables: `DATABASE_URL`, `POLICY_VERSION`, `MODEL_VERSION`, `GIT_SHA`, `LLM_PRIMARY_API_KEY`, `LLM_PRIMARY_MODEL`, `LLM_FALLBACK_API_KEY`, `LLM_FALLBACK_MODEL`.
3. Configure the healthcheck path to `/health`.

## 7. Troubleshooting

- **`DATABASE_URL is not set` / `503` on `GET /claims/{id}`**: Ensure `.env` exists and `DATABASE_URL` is exported. `POST /claims` still decides without a DB connection, but then the duplicate (R1.5) and daily meal cap (R2.1) checks only see the claim's own bills; `GET /claims/{id}` requires PostgreSQL.
- **Port 5432 or 8000 already in use**: Change `POSTGRES_PORT` in `.env` or stop conflicting local Postgres/Uvicorn processes.
- **Schema changes not reflected in Docker Postgres**: `docker-entrypoint-initdb.d` only runs on an empty volume. Run `docker compose down -v && docker compose up -d db`.
