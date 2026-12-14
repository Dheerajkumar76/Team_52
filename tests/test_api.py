"""Smoke and validation tests for the FastAPI service (app/main.py). Owner: Member 3."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from fastapi.testclient import TestClient

from app.main import app, get_db_conn, logger

client = TestClient(app)


def _valid_claim_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "claim_id": "C0001",
        "employee_id": "E001",
        "grade": "G2",
        "trip_purpose": "Client visit, Chennai",
        "travel_start": "2026-11-03",
        "travel_end": "2026-11-05",
        "submitted_on": "2026-11-10",
        "bills": [
            {
                "bill_id": "B0001",
                "raw_text": "Saravana Bhavan | Date: 2026-11-03 | Total: Rs 450",
            }
        ],
    }
    payload.update(overrides)
    return payload


class _FakeResult:
    def __init__(self, row: dict[str, Any] | None = None, rows: list[dict[str, Any]] | None = None):
        self._row = row
        self._rows = rows or []

    def fetchone(self) -> dict[str, Any] | None:
        return self._row

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows


class _FakeConn:
    def __init__(
        self,
        decision_row: dict[str, Any] | None = None,
        audit_rows: list[dict[str, Any]] | None = None,
    ):
        self._decision_row = decision_row
        self._audit_rows = audit_rows or []

    def execute(self, query: str, params: tuple[Any, ...]) -> _FakeResult:
        if "FROM decisions" in query:
            return _FakeResult(row=self._decision_row)
        if "FROM audit_log" in query:
            return _FakeResult(rows=self._audit_rows)
        raise AssertionError(f"Unexpected query: {query}")


def test_health_ok():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_version_returns_metadata():
    resp = client.get("/version")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"git_sha", "policy_version", "model_version"}
    assert body["policy_version"]
    assert body["model_version"]


def test_submit_valid_claim_returns_decision():
    records: list[logging.LogRecord] = []

    class _CaptureHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = _CaptureHandler()
    logger.addHandler(handler)
    app.dependency_overrides[get_db_conn] = lambda: None
    try:
        resp = client.post("/claims", json=_valid_claim_payload())
    finally:
        logger.removeHandler(handler)
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    body = resp.json()
    assert body["claim_id"] == "C0001"
    assert body["decision"] in {"APPROVE", "REJECT", "NEEDS_INFO"}
    assert body["rule_id"].startswith("R")
    assert body["reason"]

    assert len(records) == 1
    formatted = json.loads(logger.handlers[0].format(records[0]))
    assert formatted["claim_id"] == "C0001"
    assert formatted["decision"] == body["decision"]
    assert "latency_ms" in formatted


def test_submit_invalid_claim_returns_422():
    bad_payloads = [
        _valid_claim_payload(travel_start="2026-11-05", travel_end="2026-11-03"),
        _valid_claim_payload(bills=[]),
        _valid_claim_payload(grade="G9"),
        _valid_claim_payload(bills=[{"bill_id": "B1", "raw_text": "   "}]),
    ]
    for payload in bad_payloads:
        resp = client.post("/claims", json=payload)
        assert resp.status_code == 422
        body = resp.json()
        assert body["error"] == "validation_error"
        assert isinstance(body["detail"], list)


def test_get_claim_without_db_returns_503():
    app.dependency_overrides[get_db_conn] = lambda: None
    try:
        resp = client.get("/claims/C0001")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 503
    assert resp.json()["error"] == "http_error"


def test_get_claim_not_found_returns_404():
    app.dependency_overrides[get_db_conn] = lambda: _FakeConn(decision_row=None)
    try:
        resp = client.get("/claims/C9999")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 404
    assert resp.json()["error"] == "http_error"


def test_get_claim_returns_decision_and_audit_trail():
    now = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
    fake_conn = _FakeConn(
        decision_row={
            "claim_id": "C0001",
            "decision": "APPROVE",
            "rule_id": "R0",
            "reason": "All rules satisfied.",
            "policy_version": "2026.12-v1",
            "model_version": "dev",
            "decided_at": now,
        },
        audit_rows=[
            {
                "audit_id": 1,
                "event": "CLAIM_DECIDED",
                "detail": {"rule_id": "R0"},
                "created_at": now,
            }
        ],
    )
    app.dependency_overrides[get_db_conn] = lambda: fake_conn
    try:
        resp = client.get("/claims/C0001")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    body = resp.json()
    assert body["claim_id"] == "C0001"
    assert body["decision"]["decision"] == "APPROVE"
    assert body["decision"]["rule_id"] == "R0"
    assert len(body["audit_trail"]) == 1
    assert body["audit_trail"][0]["event"] == "CLAIM_DECIDED"
