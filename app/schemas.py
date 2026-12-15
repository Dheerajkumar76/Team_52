"""Shared data contracts for the Expense Claim Checker.

Every part of the system codes against these models:
- Member 1 (data) generates claims and labels in this shape.
- Member 2 (engine) implements extract() -> ExtractedBill and decide() -> Decision.
- Member 3 (API, eval) accepts ClaimInput and returns Decision.

Change this file only after telling the other two members: everyone depends on it.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, Field, model_validator


class Grade(str, Enum):
    G1 = "G1"
    G2 = "G2"
    G3 = "G3"
    G4 = "G4"


class Category(str, Enum):
    MEAL = "meal"
    CAB = "cab"
    HOTEL = "hotel"
    TRAIN = "train"
    OTHER = "other"


class DecisionLabel(str, Enum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    NEEDS_INFO = "NEEDS_INFO"


# Rule IDs follow policy/policy.md: R0 = approved, R1.1, R2.3 and so on.
RULE_ID_PATTERN = r"^R\d+(\.\d+)?$"

# Column order for both label files (data/labels/*.csv) and prediction files.
PREDICTION_COLUMNS = ["claim_id", "decision", "rule_id"]


class BillInput(BaseModel):
    """One bill as submitted: its text, a PDF, or both."""

    bill_id: str = Field(min_length=1)
    raw_text: str | None = None
    pdf_path: str | None = None

    @model_validator(mode="after")
    def has_content(self) -> "BillInput":
        if not (self.raw_text and self.raw_text.strip()) and not self.pdf_path:
            raise ValueError("a bill needs raw_text or pdf_path")
        return self


class ClaimInput(BaseModel):
    """The claim form plus its bills."""

    claim_id: str = Field(min_length=1)
    employee_id: str = Field(min_length=1)
    grade: Grade
    trip_purpose: str = Field(min_length=1)
    travel_start: date
    travel_end: date
    submitted_on: date
    prior_approval_id: str | None = None
    bills: list[BillInput] = Field(min_length=1)

    @model_validator(mode="after")
    def dates_in_order(self) -> "ClaimInput":
        if self.travel_end < self.travel_start:
            raise ValueError("travel_end is before travel_start")
        if self.submitted_on < self.travel_start:
            raise ValueError("submitted_on is before travel_start")
        return self


class ExtractedBill(BaseModel):
    """Fields pulled from one bill. None means the field was not found.

    Anything that could not be read goes in missing_fields instead of being guessed.
    """

    bill_id: str
    vendor: str | None = None
    bill_number: str | None = None
    bill_date: date | None = None
    bill_time: time | None = None  # needed for the cab rule (R3)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=2)
    category: Category | None = None
    gst_number: str | None = None
    travel_class: str | None = None  # train bills (R5)
    pickup: str | None = None  # cab bills: R3.1 needs to know about airports and stations
    drop: str | None = None
    nights: int | None = Field(default=None, ge=1)  # hotel bills (R4)
    line_items: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)


class Decision(BaseModel):
    """The final decision for one claim, with the rule it relied on."""

    claim_id: str
    decision: DecisionLabel
    rule_id: str = Field(pattern=RULE_ID_PATTERN)
    reason: str = Field(min_length=1, max_length=300)
    policy_version: str
    model_version: str
