"""Shared helpers for the engine tests."""

from datetime import date, time
from decimal import Decimal

import pytest

from app.schemas import ClaimInput, ExtractedBill


def make_claim(**overrides) -> ClaimInput:
    fields = {
        "claim_id": "C1",
        "employee_id": "E1",
        "grade": "G2",
        "trip_purpose": "Client visit",
        "travel_start": date(2026, 11, 3),
        "travel_end": date(2026, 11, 5),
        "submitted_on": date(2026, 11, 10),
        "bills": [{"bill_id": "B1", "raw_text": "x"}],
    }
    fields.update(overrides)
    return ClaimInput(**fields)


def make_bill(**overrides) -> ExtractedBill:
    fields = {
        "bill_id": "B1",
        "vendor": "Kaveri Mess",
        "bill_number": "M-1",
        "bill_date": date(2026, 11, 4),
        "amount": Decimal("500"),
        "category": "meal",
        "gst_number": "29ABCDE1234F1Z5",
    }
    fields.update(overrides)
    if fields.get("bill_time") is True:
        fields["bill_time"] = time(13, 0)
    return ExtractedBill(**fields)


class FakeResult:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class FakeConn:
    """Stands in for a database connection: answers the two cross-claim queries."""

    def __init__(self, seen_before=False, past_meals=Decimal("0")):
        self.seen_before = seen_before
        self.past_meals = past_meals
        self.queries = []

    def execute(self, sql, params=()):
        self.queries.append(sql)
        if "SUM(" in sql:
            return FakeResult({"total": self.past_meals})
        return FakeResult({"?column?": 1} if self.seen_before else None)


@pytest.fixture
def fake_conn():
    return FakeConn
