# Known Limitations

All items below are verified against the current codebase:

1. **Stub extraction and decision engine**: `app/extract.py` raises `NotImplementedError` and `app/decide.py` returns a fixed `NEEDS_INFO` (`R1.1`) stub decision. Real extraction, rule checks, RAG retrieval, and LLM fallback are owned by Member 2 and not yet merged.
2. **Dataset and labels not yet generated**: `data/labels/` and `data/splits/` do not yet contain generated dev/test CSVs (`scripts/generate_claims.py` and `scripts/split.py` are owned by Member 1).
3. **`GET /claims/{claim_id}` requires PostgreSQL**: `POST /claims` can run without a database when `DATABASE_URL` is unset (useful for smoke tests and stub mode), whereas `GET /claims/{claim_id}` queries `decisions` and `audit_log` in PostgreSQL and returns `503` if the database is unconfigured or unreachable.
4. **No authentication on API endpoints**: `POST /claims` and `GET /claims/{claim_id}` are unauthenticated; in production, an API gateway or OAuth2/JWT middleware should sit in front of FastAPI.
5. **Keyword baseline limitations**: `eval/baseline.py --mode keyword` only inspects `raw_text` keywords and cannot check grade-based caps (`R2.1`, `R4.1`, `R5.1`), travel date bounds (`R1.3`, `R1.4`), or cross-claim duplicates/daily meal totals (`R1.5`, `R2.1`).
