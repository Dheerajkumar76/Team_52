# Team 52: Expense Claim Checker (Track A)

ValueHealth AI / ML Intern Hiring Hackathon, Track A (LLM / RAG).

The system reads expense bills, checks each claim against a reimbursement policy
(`policy/policy.md`), and decides **APPROVE**, **REJECT** or **NEEDS_INFO**, citing the
policy rule it relied on.

## Quick start

Requires Python 3.10+ (tested on 3.13), Git and Docker.

```bash
cp .env.example .env              # Windows: copy .env.example .env; set password & LLM keys
docker compose up -d db           # PostgreSQL with db/schema.sql applied
python3 -m venv .venv
source .venv/bin/activate         # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest                            # run all tests
```

### Generate the data

```bash
python -m scripts.generate_data     # synthetic claims, bills, 50k history, labels (seed 52)
python -m scripts.split --verify    # confirms the sealed test claims match the manifest
python -m scripts.generate_hard     # the hard held-out set (messier bills), see DATA.md
python -m scripts.split --set hard --verify
```

### Load the data into PostgreSQL

```bash
docker compose up -d db             # PostgreSQL 16, schema applied on first start
python -m scripts.load              # schema + migrations, then employees, 50k history, claims, bills
```

`python -m scripts.load --reset` drops and recreates every table (use it after a schema change).
Database tests need a separate database they may wipe:

```bash
docker compose exec db createdb -U claims claims_test
set TEST_DATABASE_URL=postgresql://claims:change-me@localhost:5432/claims_test
pytest tests/test_db.py             # skipped when TEST_DATABASE_URL is not set
```

### Run the API

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
# Swagger UI: http://localhost:8000/docs
```

Or run both PostgreSQL and the API together with Docker Compose:

```bash
docker compose up --build
```

### Run baseline and evaluation

```bash
# Baseline (majority class from labels, or keyword checker on claims JSON/JSONL)
python -m eval.baseline --mode majority --labels data/labels/dev.csv --output predictions/baseline_dev.csv

# One-command evaluation (accuracy, confusion matrix, rule-ID accuracy, accuracy by claim type)
python -m eval.evaluate --labels data/labels/dev.csv --predictions predictions/dev_predictions.csv
```

## Approach

- **Shared contracts** (`app/schemas.py`): `ClaimInput`, `ExtractedBill`, `Decision`, and `PREDICTION_COLUMNS`.
- **Hybrid decision pipeline** (`docs/architecture.md`): deterministic Python + PostgreSQL rules for arithmetic, date bounds, grade caps, and cross-claim checks (`R1.5` duplicates, `R2.1` daily meal caps), with LLM extraction/judgement reserved for unstructured bills and ambiguous cases.
- **API & observability** (`app/main.py`, `docs/api.md`): FastAPI service with `POST /claims`, `GET /claims/{id}`, `GET /health`, `GET /version`, structured JSON decision logging, and `4xx`/`5xx` error handlers.

## Results

The evaluation harness (`eval/evaluate.py`, `eval/baseline.py`) is ready and covered by `tests/test_eval.py`. Dev and sealed-test metrics will be populated in [`docs/evaluation.md`](docs/evaluation.md) once Member 1's generated labels and Member 2's decision engine are merged.

## Data and database

- Data generation and the sealed split: see `DATA.md` (Member 1).
- Schema: `db/schema.sql`. Rationale and index evidence: `docs/data-model.md` and
  `docs/query-plans/` (regenerate with `python -m scripts.explain_plans`).

## Repository layout

```text
policy/policy.md     numbered reimbursement rules
app/                 schemas (shared contracts), db helper, extraction, rules, decision, FastAPI app (main.py)
db/                  schema.sql, indexes.sql, migrations
scripts/             data generation, split, load, predict
eval/                baseline.py and evaluate.py
tests/               automated tests (pytest: test_schemas.py, test_api.py, test_eval.py)
docs/                architecture, data model, api, evaluation, runbook, limitations
predictions/         predictions for the sealed test set
data/                generated data (gitignored except labels and the split manifest)
```

## Team and contributions

| Member | GitHub | Built |
| --- | --- | --- |
| Member 1 | TODO | Data and database layer |
| Member 2 | TODO | Extraction and decision engine |
| Member 3 | TODO | API (`app/main.py`), evaluation (`eval/`), tests (`tests/`), Docker, CI (`.github/workflows/ci.yml`), and docs (`docs/`, `README.md`, `AI_USAGE.md`) |

## Known limitations

See [`docs/limitations.md`](docs/limitations.md).

## AI usage

See [`AI_USAGE.md`](AI_USAGE.md).
