"""Simple baseline predictors for the Expense Claim Checker. Owner: Member 3.

Provides two baselines so the full extraction + rules + RAG + LLM engine can be
measured against a floor:
1. keyword: keyword-only heuristic over raw bill text (no regex/SQL/LLM).
2. majority: predicts the most frequent (decision, rule_id) from a labels CSV.

Usage:
    python -m eval.baseline --mode majority --labels data/labels/dev.csv \\
        --output predictions/baseline_dev.csv
    python -m eval.baseline --mode keyword --claims data/dev_claims.jsonl \\
        --output predictions/baseline_dev.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from app.schemas import PREDICTION_COLUMNS

ALCOHOL_KEYWORDS = (
    "beer",
    "wine",
    "whisky",
    "whiskey",
    "vodka",
    "rum",
    "gin",
    "cocktail",
    "liquor",
    "alcohol",
)
NON_COVERED_KEYWORDS = (
    "flight",
    "airfare",
    "laundry",
    "personal shopping",
    "entertainment",
    "movie",
    "spa",
)
UNCLEAR_KEYWORDS = ("???", "unclear", "illegible", "unreadable")
CAB_KEYWORDS = ("cab", "taxi", "uber", "ola", "auto")
HOTEL_KEYWORDS = ("hotel", "stay", "inn", "resort", "lodge")
TIME_PATTERN = re.compile(r"\b([01]?\d|2[0-3]):[0-5]\d\b|\b\d{1,2}\s?(?:am|pm)\b", re.IGNORECASE)
NIGHTS_PATTERN = re.compile(r"\b\d+\s+nights?\b|check-?in.*check-?out", re.IGNORECASE | re.DOTALL)


def load_claims_file(path: Path) -> list[dict[str, Any]]:
    """Load claims from a .jsonl or .json file."""
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    data = json.loads(text)
    if isinstance(data, list):
        return data
    raise ValueError(f"Expected a JSON list in {path}")


def classify_claim_keywords(claim: dict[str, Any]) -> tuple[str, str]:
    """Predict (decision, rule_id) using simple keyword matching on bill text."""
    bills = claim.get("bills") or []
    combined_text = " ".join(
        str(b.get("raw_text") or "") for b in bills if isinstance(b, dict)
    ).lower()

    if not combined_text.strip():
        return ("NEEDS_INFO", "R1.1")
    if any(kw in combined_text for kw in ALCOHOL_KEYWORDS):
        return ("REJECT", "R2.2")
    if any(kw in combined_text for kw in NON_COVERED_KEYWORDS):
        return ("REJECT", "R6.1")
    if any(kw in combined_text for kw in UNCLEAR_KEYWORDS):
        return ("NEEDS_INFO", "R1.6")
    if any(kw in combined_text for kw in CAB_KEYWORDS) and not TIME_PATTERN.search(combined_text):
        return ("NEEDS_INFO", "R3.2")
    if any(kw in combined_text for kw in HOTEL_KEYWORDS) and not NIGHTS_PATTERN.search(
        combined_text
    ):
        return ("NEEDS_INFO", "R4.3")
    return ("APPROVE", "R0")


def keyword_baseline_predict(claims: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Run keyword baseline over a list of claim dicts."""
    rows: list[dict[str, str]] = []
    for claim in claims:
        claim_id = str(claim["claim_id"])
        decision, rule_id = classify_claim_keywords(claim)
        rows.append({"claim_id": claim_id, "decision": decision, "rule_id": rule_id})
    return rows


def majority_class_predict(
    labels_path: Path,
    train_labels_path: Path | None = None,
) -> list[dict[str, str]]:
    """Predict the most common (decision, rule_id) pair from train_labels_path."""
    ref_path = train_labels_path or labels_path
    with ref_path.open(newline="", encoding="utf-8") as f:
        ref_rows = list(csv.DictReader(f))
    if not ref_rows:
        raise ValueError(f"No rows found in {ref_path}")

    counts = Counter((r["decision"], r["rule_id"]) for r in ref_rows)
    majority_decision, majority_rule = counts.most_common(1)[0][0]

    with labels_path.open(newline="", encoding="utf-8") as f:
        target_rows = list(csv.DictReader(f))

    return [
        {
            "claim_id": r["claim_id"],
            "decision": majority_decision,
            "rule_id": majority_rule,
        }
        for r in target_rows
    ]


def write_predictions(rows: list[dict[str, str]], output_path: Path) -> None:
    """Write predictions CSV with standard PREDICTION_COLUMNS."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=PREDICTION_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a simple baseline for Expense Claim Checker.")
    parser.add_argument(
        "--mode",
        choices=["keyword", "majority"],
        default="keyword",
        help="Baseline strategy to run (default: keyword).",
    )
    parser.add_argument(
        "--claims",
        type=Path,
        help="Path to claims .json or .jsonl (required for --mode keyword).",
    )
    parser.add_argument(
        "--labels",
        type=Path,
        default=Path("data/labels/dev.csv"),
        help="Path to target labels CSV (required for --mode majority).",
    )
    parser.add_argument(
        "--train-labels",
        type=Path,
        default=None,
        help="Optional labels CSV to compute majority class from (defaults to --labels).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("predictions/baseline_dev.csv"),
        help="Output CSV path.",
    )
    args = parser.parse_args(argv)

    if args.mode == "keyword":
        if not args.claims:
            parser.error("--claims is required when --mode keyword")
        claims = load_claims_file(args.claims)
        rows = keyword_baseline_predict(claims)
    else:
        rows = majority_class_predict(args.labels, args.train_labels)

    write_predictions(rows, args.output)
    print(f"Wrote {len(rows)} baseline ({args.mode}) predictions to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
