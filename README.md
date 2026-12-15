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

A hybrid: deterministic code decides whatever is arithmetic, and the LLM is used only where code cannot.
Full pipeline and the rule-or-LLM reason for each step: `docs/architecture.md`.

1. **Extraction** (`app/extract.py`): regex first for labelled fields; an LLM call (`app/llm.py`,
   Gemini primary, Groq fallback on a 429, temperature 0, prompt-hash cache) fills only critical gaps,
   and every value it returns must appear in the bill text. Anything unreadable goes to `missing_fields`.
2. **Rules** (`app/rules.py`): one function per policy rule returning pass, fail or unknown. Duplicates
   (R1.5) and the daily meal cap (R2.1) are SQL against PostgreSQL, not Python loops.
3. **Retrieval** (`app/retrieve.py`): one chunk per policy rule, ranked with PostgreSQL full-text search.
4. **Decision** (`app/decide.py`): duplicate REJECT, then missing fields to NEEDS_INFO, then the lowest
   failing rule to REJECT, else APPROVE. The LLM, shown only the retrieved rules, judges just the cases a
   rule marks unknown. Each decision and its audit record are stored.
5. **Predictions**: `python -m scripts.predict --split dev`; the sealed test needs `--final`.

**API and observability** (`app/main.py`, `docs/api.md`): FastAPI service with `POST /claims`, `GET /claims/{id}`, `GET /health`, `GET /version`, structured JSON decision logging, and `4xx`/`5xx` error handlers.

## Results

No LLM calls; sealed test sets run once, after the engine was frozen. Details and error
analysis: [`docs/evaluation.md`](docs/evaluation.md).

| Set | Majority baseline | Engine |
| --- | --- | --- |
| Main test (40 claims, sealed) | 45.0% | **100.0%** |
| Hard test (50 messier claims, sealed) | 46.0% | **98.0%** |

The main set turned out too easy (regex alone scored 100%), so a harder held-out set was
built (`DATA.md`). On it the first engine scored 16.7% on hard dev; a tolerant second
extraction pass raised that to 100% on hard dev and 98% on the sealed hard test.

No kickoff changes (new rules or a database change) were announced to the team. How a
new rule would be added is described in `docs/architecture.md`, "Adding a rule".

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
| Member 1 | [Dheerajkumar76](https://github.com/Dheerajkumar76) | Policy, synthetic data (main and hard sets), sealed splits, PostgreSQL schema, migration, loader, repository layer, indexes with query-plan evidence (`policy/`, `scripts/`, `db/`, `app/repository.py`, `DATA.md`, `docs/data-model.md`) |
| Member 2 | [GIRISHKUMAR020106](https://github.com/GIRISHKUMAR020106) | Extraction and decision engine |
| Member 3 | [sanjjiiev](https://github.com/sanjjiiev) | API (`app/main.py`), evaluation (`eval/`), tests (`tests/`), Docker, CI (`.github/workflows/ci.yml`), and docs (`docs/`, `README.md`, `AI_USAGE.md`) |

## Known limitations

See [`docs/limitations.md`](docs/limitations.md).

## AI usage

See [`AI_USAGE.md`](AI_USAGE.md).
