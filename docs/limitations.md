# Known limitations

Checked against the code and results at the freeze.

1. **The LLM path is not part of any reported result.** All results (`docs/evaluation.md`)
   come from rules, regex and the tolerant extraction pass, run with `--no-llm` so they
   reproduce without an API key. `app/llm.py` (Gemini, Groq fallback, cached, temperature 0)
   is wired in for fields both passes miss, but its effect on real bills is untested.
2. **All data is synthetic.** The hard set has varied layouts, OCR-style noise and
   distractor numbers, but it still comes from a generator. The extraction pass was
   developed on hard dev, which shares that generator with hard test, so 98% on hard test
   is optimistic for real, scanned or handwritten bills.
3. **Items on PDF bills lose their indentation.** The item reader only reads indented
   lines, so an alcoholic item on a PDF meal bill can be missed (the one hard-test error,
   H0019). Fix: read items between the item header and the first total line.
4. **Without PostgreSQL, two rules are weaker.** `POST /claims` still decides when the
   database is unreachable, but the duplicate check (R1.5) and the daily meal cap (R2.1)
   then only see the bills inside the claim, not history. `GET /claims/{claim_id}` needs
   the database and returns `503` without it.
5. **Small test sets.** 40 main and 50 hard test claims: one claim is 2 to 2.5 percentage
   points, and some rules appear only once or twice per test set.
6. **One correct answer per claim.** The policy's precedence order (duplicate, then missing
   information, then the lowest broken rule) gives every claim exactly one label. Real
   reviewers sometimes disagree; that ambiguity is not modelled. Two interpretations are
   built into the labels: a hotel's check-in or check-out date is not the bill date (R1.1),
   and an amount is only "unclear" (R1.6) when the total is smudged or two totals differ.
7. **No authentication on the API.** In production an API gateway or OAuth2/JWT middleware
   should sit in front of FastAPI.
8. **Keyword baseline limits.** `eval/baseline.py --mode keyword` only inspects bill text
   keywords and cannot check grade caps, travel dates or cross-claim rules.
9. **No kickoff changes were received.** No new policy rules or database change were
   announced to the team, so none are implemented. `docs/architecture.md` ("Adding a
   rule") describes how one would be added.
