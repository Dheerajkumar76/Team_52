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

TODO: one command for data generation, split and load; running the API; running the evaluation.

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

## Results

TODO (Member 3): accuracy on the dev set and the sealed test set, next to the baseline.

## Data and database

- Data generation and the sealed split: see `DATA.md` (TODO, Member 1).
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
| Member 2 | [GIRISHKUMAR020106](https://github.com/GIRISHKUMAR020106) | Extraction and decision engine |
| Member 3 | TODO | API, evaluation, tests and docs |

## Known limitations

TODO: see `docs/limitations.md`.

## AI usage

See `AI_USAGE.md` (TODO).
