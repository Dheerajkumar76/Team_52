# Team 52: Expense Claim Checker (Track A)

ValueHealth AI / ML Intern Hiring Hackathon, Track A (LLM / RAG).

The system reads expense bills, checks each claim against a reimbursement policy
(`policy/policy.md`), and decides **APPROVE**, **REJECT** or **NEEDS_INFO**, citing the
policy rule it relied on.

> Status: initial setup. Sections marked TODO are filled in as the parts land.

## Quick start

Requires Python 3.10+, Git and Docker.

```bash
copy .env.example .env            # Windows (macOS/Linux: cp). Then set the password and LLM keys
docker compose up -d db           # PostgreSQL with db/schema.sql applied
python -m venv .venv
.venv\Scripts\activate            # Windows (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
pytest                            # run all tests
```

Generate the data and check the sealed test set:

```bash
python -m scripts.generate_data     # synthetic claims, bills, 50k history, labels (seed 52)
python -m scripts.split --verify    # confirms the sealed test claims match the manifest
```

TODO: loading into the database; running the API; running the evaluation.

## Approach

TODO (Member 2): extraction, rule checks, policy retrieval, LLM use, decision order.

## Results

TODO (Member 3): accuracy on the dev set and the sealed test set, next to the baseline.

## Data and database

- Data generation and the sealed split: see `DATA.md`.
- Schema: `db/schema.sql`. Rationale and index evidence: `docs/data-model.md` and
  `docs/query-plans/` (TODO, Member 1).

## Repository layout

```
policy/policy.md     numbered reimbursement rules
app/                 schemas (shared contracts), db helper, extraction, rules, decision, API
db/                  schema.sql, indexes.sql, migrations
scripts/             data generation, split, load, predict
eval/                baseline and evaluation
tests/               automated tests (pytest)
docs/                architecture, data model, API, evaluation, runbook, limitations
predictions/         predictions for the sealed test set
data/                generated data (gitignored except labels and the split manifest)
```

## Team and contributions

| Member | GitHub | Built |
| --- | --- | --- |
| Member 1 | TODO | Data and database layer |
| Member 2 | TODO | Extraction and decision engine |
| Member 3 | TODO | API, evaluation, tests and docs |

## Known limitations

TODO: see `docs/limitations.md`.

## AI usage

See `AI_USAGE.md` (TODO).
