"""FastAPI service for the Expense Claim Checker. Owner: Member 3."""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.config import GIT_SHA, MODEL_VERSION, POLICY_VERSION
from app.db import get_conn
from app.decide import decide
from app.schemas import ClaimInput, Decision, DecisionLabel


class _JsonFormatter(logging.Formatter):
    """Format log records as single-line JSON for structured logging."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra = getattr(record, "structured", None)
        if isinstance(extra, dict):
            payload.update(extra)
        return json.dumps(payload, default=str)


def _configure_logger() -> logging.Logger:
    logger = logging.getLogger("expense_claim_checker.api")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(_JsonFormatter())
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger


logger = _configure_logger()

app = FastAPI(
    title="Expense Claim Checker API",
    version=POLICY_VERSION,
    description=(
        "Evaluates employee travel expense claims against the reimbursement policy "
        "(policy/policy.md) and returns APPROVE, REJECT, or NEEDS_INFO with a cited rule ID."
    ),
)


class HealthResponse(BaseModel):
    status: str


class VersionResponse(BaseModel):
    git_sha: str
    policy_version: str
    model_version: str


class AuditEvent(BaseModel):
    audit_id: int
    event: str
    detail: dict[str, Any]
    created_at: datetime


class ClaimDetailResponse(BaseModel):
    claim_id: str
    decision: Decision
    decided_at: datetime
    audit_trail: list[AuditEvent]


def get_db_conn() -> Iterator[psycopg.Connection | None]:
    """Yield a PostgreSQL connection when DATABASE_URL is configured and reachable.

    Yields None when DATABASE_URL is unset or the database is unreachable so
    stateless/stub endpoints and unit tests can still run without Postgres.
    """
    if not os.getenv("DATABASE_URL"):
        yield None
        return

    try:
        with get_conn() as conn:
            yield conn
    except psycopg.Error as exc:
        logger.warning(
            "Database unavailable; continuing without DB connection",
            extra={"structured": {"error": str(exc)}},
        )
        yield None


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    logger.warning(
        "Request validation failed",
        extra={
            "structured": {
                "path": request.url.path,
                "method": request.method,
                "error_count": len(exc.errors()),
            }
        },
    )
    return JSONResponse(
        status_code=422,
        content={"error": "validation_error", "detail": jsonable_encoder(exc.errors())},
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": "http_error", "detail": exc.detail},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error(
        "Unhandled server error",
        extra={
            "structured": {
                "path": request.url.path,
                "method": request.method,
                "error_type": type(exc).__name__,
            }
        },
    )
    return JSONResponse(
        status_code=500,
        content={"error": "internal_server_error", "detail": "An unexpected error occurred."},
    )


@app.get("/health", response_model=HealthResponse, tags=["system"])
def health() -> HealthResponse:
    """Liveness check."""
    return HealthResponse(status="ok")


@app.get("/version", response_model=VersionResponse, tags=["system"])
def version() -> VersionResponse:
    """Return deployed commit SHA, policy version, and model version."""
    return VersionResponse(
        git_sha=GIT_SHA or "unknown",
        policy_version=POLICY_VERSION,
        model_version=MODEL_VERSION,
    )


@app.post("/claims", response_model=Decision, tags=["claims"])
def submit_claim(
    claim: ClaimInput,
    conn: psycopg.Connection | None = Depends(get_db_conn),
) -> Decision:
    """Evaluate a travel expense claim and return its decision."""
    started = time.perf_counter()
    result = decide(claim, conn=conn)
    latency_ms = round((time.perf_counter() - started) * 1000, 2)

    logger.info(
        "Claim decided",
        extra={
            "structured": {
                "claim_id": result.claim_id,
                "employee_id": claim.employee_id,
                "grade": claim.grade.value,
                "bill_count": len(claim.bills),
                "decision": result.decision.value,
                "rule_id": result.rule_id,
                "policy_version": result.policy_version,
                "model_version": result.model_version,
                "latency_ms": latency_ms,
            }
        },
    )
    return result


@app.get("/claims/{claim_id}", response_model=ClaimDetailResponse, tags=["claims"])
def get_claim(
    claim_id: str,
    conn: psycopg.Connection | None = Depends(get_db_conn),
) -> ClaimDetailResponse:
    """Fetch the latest stored decision and audit trail for a claim."""
    if conn is None:
        raise HTTPException(
            status_code=503,
            detail="Database is not configured or unavailable.",
        )

    decision_row = conn.execute(
        """
        SELECT claim_id, decision, rule_id, reason, policy_version, model_version, decided_at
        FROM decisions
        WHERE claim_id = %s
        ORDER BY decided_at DESC, decision_id DESC
        LIMIT 1
        """,
        (claim_id,),
    ).fetchone()

    if decision_row is None:
        raise HTTPException(status_code=404, detail=f"Claim '{claim_id}' not found.")

    audit_rows = conn.execute(
        """
        SELECT audit_id, event, detail, created_at
        FROM audit_log
        WHERE claim_id = %s
        ORDER BY created_at ASC, audit_id ASC
        """,
        (claim_id,),
    ).fetchall()

    decision = Decision(
        claim_id=decision_row["claim_id"],
        decision=DecisionLabel(decision_row["decision"]),
        rule_id=decision_row["rule_id"],
        reason=decision_row["reason"],
        policy_version=decision_row["policy_version"],
        model_version=decision_row["model_version"],
    )
    audit_trail = [
        AuditEvent(
            audit_id=row["audit_id"],
            event=row["event"],
            detail=row["detail"] if isinstance(row["detail"], dict) else {},
            created_at=row["created_at"],
        )
        for row in audit_rows
    ]

    return ClaimDetailResponse(
        claim_id=claim_id,
        decision=decision,
        decided_at=decision_row["decided_at"],
        audit_trail=audit_trail,
    )
