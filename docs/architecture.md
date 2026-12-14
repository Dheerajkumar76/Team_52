# Architecture: from bill to decision

Owner: Member 2 (engine). Member 3 adds the API and evaluation sections.

```
ClaimInput ──► extract() per bill ──► rules.evaluate() ──► combine() ──► Decision
               regex, then LLM        deterministic         policy order     │
               for gaps only          + SQL for history          │           ▼
                                                          rules UNKNOWN?   decisions + audit_log
                                                                 │         (if a DB connection is given)
                                                                 ▼
                                                    retrieve() rules ──► LLM judge
```

## Each step: rule or LLM, and why

| Step | Module | Rule or LLM | Why |
| --- | --- | --- | --- |
| Read PDF text | `app/extract.py` | code (pdfplumber) | Bills in the data are text PDFs. |
| Pull clean fields (vendor, date, total, GSTIN, bill number, time, class, nights) | `app/extract.py` | regex | Labelled fields are exact; regex is free, instant and reproducible. |
| Fill a critical field regex missed | `app/extract.py`, `app/llm.py` | LLM, only here | Messy layouts. Every value must appear on the bill text or it is dropped, so a missing field stays missing (`missing_fields`) instead of being invented. |
| Totals that clash or cannot be read | `app/extract.py` | code | Two different totals are never averaged or guessed: `amount_unclear` leads to R1.6. |
| Policy rules R1.x to R6.x | `app/rules.py` | code | Pure arithmetic and comparisons; the answer must be the same every run. |
| Duplicates (R1.5), daily meal cap (R2.1) | `app/rules.py` | SQL | Needs history and other claims; done in PostgreSQL, not in Python loops. |
| Decision order | `app/decide.py` `combine()` | code | Fixed by the policy: R1.5 REJECT, then NEEDS_INFO, then REJECT (lowest rule), else APPROVE R0. |
| Cases a rule marks UNKNOWN | `app/decide.py` `judge()` | LLM + retrieval | Judgement calls (an item that may be alcohol, an unrecognised train class, an unclassifiable bill). Only the retrieved rules are shown, and the answer must name an existing rule ID. |
| Reason text | `app/decide.py` | code (templates); LLM only for judged cases | Rule-settled decisions use templates tied to the facts found, so they are reproducible. A case settled by the LLM carries the model's one-line reason (cached, temperature 0). |

## Failure behaviour

- No API key, 429 on both providers, or invalid JSON: the field stays missing, or the claim becomes
  NEEDS_INFO citing the unsettled rule. The engine never crashes and never guesses.
- Database not reachable: pass `conn=None`; R1.5 then only sees duplicates inside the claim and R2.1
  only sums the claim itself (weaker; `scripts/predict.py --no-db` does exactly this).
- Storing a decision fails: logged, decision still returned.

## Cross-claim queries

`seen_before_sql` and `past_meal_total_sql` in `app/rules.py` read `claims_history` and the `bills` of
claims submitted earlier (`submitted_on`, then `claim_id`, so a claim never counts itself or later
claims). Vendor and bill number are compared case-insensitively because bills print upper-case names.

## Adding a rule (kickoff changes)

Write `check_rX_Y(claim, bill) -> RuleResult` (or a claim-level function returning a list), append it
to `BILL_RULES` or `CLAIM_RULES` in `app/rules.py`, add it to `NEEDS_INFO_RULES` in `app/decide.py`
if it means "missing information", add a test in `tests/test_rules.py`, and update the policy so
retrieval can find it. If the rule needs a new bill field, add it to `ExtractedBill` and `regex_extract`.

## Retrieval

`app/retrieve.py` splits `policy/policy.md` into one chunk per rule and ranks them with PostgreSQL
full-text search (token overlap when there is no connection). A category lookup would be enough for
standard bills; retrieval matters for expenses and wording nobody planned for. It is keyword matching,
not meaning: a synonym absent from the policy will not be found.

## Contract change

`ExtractedBill` gained optional `pickup` and `drop` (needed for R3.1, airports and stations).
`amount_unclear` is an extra value in `missing_fields`, separating R1.6 from R1.1.

## API & Observability (`app/main.py`)

- `POST /claims`: validates `ClaimInput`, invokes `decide(claim, conn=conn)`, and emits a single-line JSON log with `claim_id`, `decision`, `rule_id`, `policy_version`, `model_version`, and `latency_ms`.
- `GET /claims/{claim_id}`: queries `decisions` and `audit_log` in PostgreSQL using parameterised queries (`%s`) and returns `404` if missing or `503` if the database is unavailable.
- `GET /health` and `GET /version`: liveness and deployment traceability (`GIT_SHA`, `POLICY_VERSION`, `MODEL_VERSION`).
- Custom exception handlers ensure `422`, `404`/`503`, and `500` responses always return structured JSON without leaking stack traces.
