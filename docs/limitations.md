# Known Limitations

All items below are verified against the current codebase:

1. **Synthetic data only**: the main and hard sets come from one generator with one vocabulary.
   100% on both sealed tests shows the engine handles that generator's layout noise (dates in
   eight layouts, other total labels, OCR-style `O` for `0`). It says nothing about unseen vendor
   names, item wording, scanned images or handwriting. Extraction rules are hand-written, and the
   hub and alcohol patterns in `app/rules.py` name the terms seen in the data (`Stn`, `Jn`,
   `LIIT`); a new spelling needs a new pattern, or the LLM fallback.
2. **History-dependent rules need PostgreSQL**: without a database (`predict.py --no-db`) the
   duplicate (R1.5) and daily meal cap (R2.1) checks only see the bills inside one claim.
3. **`GET /claims/{claim_id}` requires PostgreSQL**: `POST /claims` can run without a database when `DATABASE_URL` is unset (useful for smoke tests and stub mode), whereas `GET /claims/{claim_id}` queries `decisions` and `audit_log` in PostgreSQL and returns `503` if the database is unconfigured or unreachable.
4. **No authentication on API endpoints**: `POST /claims` and `GET /claims/{claim_id}` are unauthenticated; in production, an API gateway or OAuth2/JWT middleware should sit in front of FastAPI.
5. **Keyword baseline limitations**: `eval/baseline.py --mode keyword` only inspects `raw_text` keywords and cannot check grade-based caps (`R2.1`, `R4.1`, `R5.1`), travel date bounds (`R1.3`, `R1.4`), or cross-claim duplicates/daily meal totals (`R1.5`, `R2.1`).
