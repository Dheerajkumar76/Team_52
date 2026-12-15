"""Tests for eval/baseline.py and eval/evaluate.py. Owner: Member 3."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from eval.baseline import (
    classify_claim_keywords,
    keyword_baseline_predict,
    majority_class_predict,
    write_predictions,
)
from eval.evaluate import evaluate, format_report


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["claim_id", "decision", "rule_id"])
        writer.writeheader()
        writer.writerows(rows)


def test_keyword_baseline_rules():
    assert classify_claim_keywords({"bills": [{"raw_text": "Dinner + 2 Beer Rs 900"}]}) == (
        "REJECT",
        "R2.2",
    )
    assert classify_claim_keywords({"bills": [{"raw_text": "IndiGo Flight Ticket Rs 4500"}]}) == (
        "REJECT",
        "R6.1",
    )
    assert classify_claim_keywords({"bills": [{"raw_text": "Total: ??? (unclear)"}]}) == (
        "NEEDS_INFO",
        "R1.6",
    )
    assert classify_claim_keywords({"bills": [{"raw_text": "Uber Cab Airport Rs 600"}]}) == (
        "NEEDS_INFO",
        "R3.2",
    )
    assert classify_claim_keywords({"bills": [{"raw_text": "Uber Cab 21:30 Airport Rs 600"}]}) == (
        "APPROVE",
        "R0",
    )
    assert classify_claim_keywords({"bills": [{"raw_text": "Hotel Taj Stay Rs 3000"}]}) == (
        "NEEDS_INFO",
        "R4.3",
    )
    assert classify_claim_keywords({"bills": [{"raw_text": "Saravana Bhavan Meal Rs 350"}]}) == (
        "APPROVE",
        "R0",
    )


def test_keyword_baseline_predict_and_write(tmp_path: Path):
    claims = [
        {"claim_id": "C1", "bills": [{"raw_text": "Lunch Rs 200"}]},
        {"claim_id": "C2", "bills": [{"raw_text": "Craft Beer Rs 500"}]},
    ]
    preds = keyword_baseline_predict(claims)
    out = tmp_path / "preds.csv"
    write_predictions(preds, out)

    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "claim_id,decision,rule_id"
    assert lines[1] == "C1,APPROVE,R0"
    assert lines[2] == "C2,REJECT,R2.2"


def test_majority_class_predict(tmp_path: Path):
    labels = tmp_path / "labels.csv"
    _write_csv(
        labels,
        [
            {"claim_id": "C1", "decision": "REJECT", "rule_id": "R2.1"},
            {"claim_id": "C2", "decision": "REJECT", "rule_id": "R2.1"},
            {"claim_id": "C3", "decision": "APPROVE", "rule_id": "R0"},
        ],
    )
    preds = majority_class_predict(labels)
    assert len(preds) == 3
    assert all(p["decision"] == "REJECT" and p["rule_id"] == "R2.1" for p in preds)


def test_evaluate_metrics_and_report(tmp_path: Path):
    labels = tmp_path / "labels.csv"
    preds = tmp_path / "preds.csv"
    claims = tmp_path / "claims.jsonl"

    _write_csv(
        labels,
        [
            {"claim_id": "C1", "decision": "APPROVE", "rule_id": "R0"},
            {"claim_id": "C2", "decision": "REJECT", "rule_id": "R2.2"},
            {"claim_id": "C3", "decision": "NEEDS_INFO", "rule_id": "R3.2"},
            {"claim_id": "C4", "decision": "REJECT", "rule_id": "R4.2"},
        ],
    )
    _write_csv(
        preds,
        [
            {"claim_id": "C1", "decision": "APPROVE", "rule_id": "R0"},
            {"claim_id": "C2", "decision": "REJECT", "rule_id": "R2.1"},
            {"claim_id": "C3", "decision": "APPROVE", "rule_id": "R0"},
            {"claim_id": "C4", "decision": "REJECT", "rule_id": "R4.2"},
        ],
    )
    claims.write_text(
        "\n".join(
            [
                json.dumps({"claim_id": "C1", "bills": [{"category": "meal"}]}),
                json.dumps({"claim_id": "C2", "bills": [{"category": "meal"}]}),
                json.dumps({"claim_id": "C3", "bills": [{"category": "cab"}]}),
                json.dumps({"claim_id": "C4", "bills": [{"category": "hotel"}]}),
            ]
        ),
        encoding="utf-8",
    )

    metrics = evaluate(labels, preds, claims)
    assert metrics["total_claims"] == 4
    assert metrics["decision_accuracy"] == 0.75
    assert metrics["rule_id_accuracy"] == 0.5
    assert metrics["confusion_matrix"]["APPROVE"]["APPROVE"] == 1
    assert metrics["confusion_matrix"]["NEEDS_INFO"]["APPROVE"] == 1
    assert metrics["by_claim_type"]["meal"]["decision_accuracy"] == 1.0
    assert metrics["by_claim_type"]["meal"]["rule_id_accuracy"] == 0.5
    assert metrics["by_claim_type"]["cab"]["decision_accuracy"] == 0.0

    report = format_report(metrics)
    assert "Decision accuracy:  75.00%" in report
    assert "Rule-ID accuracy:   50.00%" in report
    assert "Confusion Matrix" in report
    assert "Accuracy by Claim Type" in report


def test_evaluate_missing_prediction_raises(tmp_path: Path):
    labels = tmp_path / "labels.csv"
    preds = tmp_path / "preds.csv"
    _write_csv(
        labels,
        [
            {"claim_id": "C1", "decision": "APPROVE", "rule_id": "R0"},
            {"claim_id": "C2", "decision": "REJECT", "rule_id": "R2.2"},
        ],
    )
    _write_csv(preds, [{"claim_id": "C1", "decision": "APPROVE", "rule_id": "R0"}])

    with pytest.raises(ValueError, match="missing 1 claim_id"):
        evaluate(labels, preds)
