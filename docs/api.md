# API Reference

The FastAPI service is implemented in [`app/main.py`](../app/main.py) and uses the shared Pydantic models in [`app/schemas.py`](../app/schemas.py).

Interactive OpenAPI documentation is served automatically at:
- Swagger UI: `GET /docs`
- ReDoc: `GET /redoc`
- OpenAPI JSON: `GET /openapi.json`

## Endpoints

### `GET /health`

Liveness check for Docker, load balancers, and smoke tests.

**Response (`200 OK`)**
```json
{
  "status": "ok"
}
```

---

### `GET /version`

Returns the deployed commit SHA (`GIT_SHA` environment variable), `POLICY_VERSION`, and `MODEL_VERSION` from [`app/config.py`](../app/config.py).

**Response (`200 OK`)**
```json
{
  "git_sha": "13f2844",
  "policy_version": "2026.12-v1",
  "model_version": "dev"
}
```

---

### `POST /claims`

Submits a travel expense claim (`ClaimInput`) to `decide(claim, conn=conn)` and returns a `Decision`. Every decision is logged as a single-line JSON record containing `claim_id`, `employee_id`, `grade`, `bill_count`, `decision`, `rule_id`, `policy_version`, `model_version`, and `latency_ms`.

**Request Body (`ClaimInput`)**
```json
{
  "claim_id": "DEMO-1",
  "employee_id": "E0001",
  "grade": "G2",
  "trip_purpose": "Client visit, Chennai",
  "travel_start": "2026-11-03",
  "travel_end": "2026-11-05",
  "submitted_on": "2026-11-10",
  "prior_approval_id": null,
  "bills": [
    {
      "bill_id": "DEMO-B1",
      "raw_text": "Kaveri Mess\nBill No: M-1001\nDate: 03/11/2026\nItems:\n  Veg meals\n  Beer 650ml\nTOTAL: Rs 450.00",
      "pdf_path": null
    }
  ]
}
```

**Response (`200 OK`, `Decision`)**, produced by sending exactly the request above (no database):
```json
{
  "claim_id": "DEMO-1",
  "decision": "REJECT",
  "rule_id": "R2.2",
  "reason": "bill DEMO-B1 includes an alcoholic item: Beer 650ml",
  "policy_version": "2026.12-v1",
  "model_version": "dev"
}
```

**Validation Errors (`422 Unprocessable Entity`)**

Invalid payloads (for example `travel_end < travel_start`, `submitted_on < travel_start`, empty `bills`, unknown `grade`, or a bill with neither `raw_text` nor `pdf_path`) return structured JSON:
```json
{
  "error": "validation_error",
  "detail": [
    {
      "type": "value_error",
      "loc": ["body"],
      "msg": "Value error, travel_end is before travel_start"
    }
  ]
}
```

---

### `GET /claims/{claim_id}`

Fetches the latest stored decision from the `decisions` table and all matching events from `audit_log` in PostgreSQL using parameterised queries.

**Response (`200 OK`)**
```json
{
  "claim_id": "C0001",
  "decision": {
    "claim_id": "C0001",
    "decision": "APPROVE",
    "rule_id": "R0",
    "reason": "All rules satisfied.",
    "policy_version": "2026.12-v1",
    "model_version": "dev"
  },
  "decided_at": "2026-11-10T12:00:00Z",
  "audit_trail": [
    {
      "audit_id": 1,
      "event": "CLAIM_DECIDED",
      "detail": {
        "rule_id": "R0"
      },
      "created_at": "2026-11-10T12:00:00Z"
    }
  ]
}
```

**Error Responses**
- `404 Not Found`: no row exists in `decisions` for `claim_id`.
- `503 Service Unavailable`: `DATABASE_URL` is unset or PostgreSQL is unreachable.
- `500 Internal Server Error`: unexpected server error (returns generic JSON without leaking stack traces).
