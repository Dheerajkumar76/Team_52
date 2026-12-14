"""Evaluation script for the Expense Claim Checker. Owner: Member 3.

Reads ground-truth labels and model/baseline predictions CSVs and prints:
- Overall decision accuracy
- Confusion matrix (APPROVE, REJECT, NEEDS_INFO)
- Rule-ID exact-match accuracy
- Accuracy by claim type (by bill category if --claims is provided, or by rule group)

Usage (one command):
    python -m eval.evaluate --labels data/labels/dev.csv \\
        --predictions predictions/dev_predictions.csv
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from app.schemas import DecisionLabel

LABELS_ORDER = [
    DecisionLabel.APPROVE.value,
    DecisionLabel.REJECT.value,
    DecisionLabel.NEEDS_INFO.value,
]

RULE_GROUP_NAMES = {
    "R0": "Approved (R0)",
    "R1": "General Bill Rules (R1)",
    "R2": "Meals (R2)",
    "R3": "Cabs & Taxis (R3)",
    "R4": "Hotels (R4)",
    "R5": "Train Travel (R5)",
    "R6": "Expenses Not Covered (R6)",
}


def _read_csv_by_claim_id(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"claim_id", "decision", "rule_id"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError(
                f"{path} must contain columns {sorted(required)}, got {reader.fieldnames}"
            )
        rows: dict[str, dict[str, str]] = {}
        for row in reader:
            cid = row["claim_id"].strip()
            rows[cid] = {
                "claim_id": cid,
                "decision": row["decision"].strip(),
                "rule_id": row["rule_id"].strip(),
            }
    return rows


def _rule_group_from_id(rule_id: str) -> str:
    prefix = rule_id.split(".")[0]
    return RULE_GROUP_NAMES.get(prefix, f"Other ({prefix})")


def _load_claim_types(claims_path: Path) -> dict[str, str]:
    text = claims_path.read_text(encoding="utf-8").strip()
    if not text:
        return {}
    if claims_path.suffix.lower() == ".jsonl":
        claims = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        claims = json.loads(text)

    claim_types: dict[str, str] = {}
    for claim in claims:
        cid = str(claim["claim_id"])
        bills = claim.get("bills") or []
        categories = [
            str(b.get("category")).lower()
            for b in bills
            if isinstance(b, dict) and b.get("category")
        ]
        if categories:
            claim_types[cid] = "mixed" if len(set(categories)) > 1 else categories[0]
        else:
            claim_types[cid] = "unknown"
    return claim_types


def evaluate(
    labels_path: Path,
    predictions_path: Path,
    claims_path: Path | None = None,
) -> dict[str, Any]:
    """Compute evaluation metrics comparing predictions against labels."""
    labels = _read_csv_by_claim_id(labels_path)
    preds = _read_csv_by_claim_id(predictions_path)

    if not labels:
        raise ValueError(f"No label rows found in {labels_path}")

    missing_ids = sorted(set(labels) - set(preds))
    if missing_ids:
        raise ValueError(
            f"Predictions missing {len(missing_ids)} claim_id(s), e.g. {missing_ids[:5]}"
        )

    claim_types = _load_claim_types(claims_path) if claims_path else {}

    total = len(labels)
    decision_correct = 0
    rule_correct = 0

    confusion: dict[str, dict[str, int]] = {
        true_lbl: {pred_lbl: 0 for pred_lbl in LABELS_ORDER}
        for true_lbl in LABELS_ORDER
    }

    by_type_stats: dict[str, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "decision_correct": 0, "rule_correct": 0}
    )

    for cid, gold in labels.items():
        pred = preds[cid]
        true_dec = gold["decision"]
        pred_dec = pred["decision"]
        true_rule = gold["rule_id"]
        pred_rule = pred["rule_id"]

        if true_dec == pred_dec:
            decision_correct += 1
        if true_rule == pred_rule:
            rule_correct += 1

        if true_dec in confusion and pred_dec in confusion[true_dec]:
            confusion[true_dec][pred_dec] += 1

        ctype = claim_types.get(cid) if claim_types else _rule_group_from_id(true_rule)
        if not ctype:
            ctype = _rule_group_from_id(true_rule)
        by_type_stats[ctype]["total"] += 1
        if true_dec == pred_dec:
            by_type_stats[ctype]["decision_correct"] += 1
        if true_rule == pred_rule:
            by_type_stats[ctype]["rule_correct"] += 1

    per_class: dict[str, dict[str, float]] = {}
    for lbl in LABELS_ORDER:
        tp = confusion[lbl][lbl]
        fp = sum(confusion[other][lbl] for other in LABELS_ORDER if other != lbl)
        fn = sum(confusion[lbl][other] for other in LABELS_ORDER if other != lbl)
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        per_class[lbl] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": tp + fn,
        }

    by_claim_type = {
        ctype: {
            "total": stats["total"],
            "decision_accuracy": round(stats["decision_correct"] / stats["total"], 4),
            "rule_id_accuracy": round(stats["rule_correct"] / stats["total"], 4),
        }
        for ctype, stats in sorted(by_type_stats.items())
    }

    return {
        "total_claims": total,
        "decision_accuracy": round(decision_correct / total, 4),
        "rule_id_accuracy": round(rule_correct / total, 4),
        "decision_correct": decision_correct,
        "rule_correct": rule_correct,
        "confusion_matrix": confusion,
        "per_class": per_class,
        "by_claim_type": by_claim_type,
    }


def format_report(metrics: dict[str, Any]) -> str:
    """Format evaluation metrics as a human-readable report."""
    lines: list[str] = []
    lines.append("=" * 64)
    lines.append("Expense Claim Checker - Evaluation Report")
    lines.append("=" * 64)
    lines.append(f"Total claims:       {metrics['total_claims']}")
    lines.append(
        f"Decision accuracy:  {metrics['decision_accuracy']:.2%} "
        f"({metrics['decision_correct']}/{metrics['total_claims']})"
    )
    lines.append(
        f"Rule-ID accuracy:   {metrics['rule_id_accuracy']:.2%} "
        f"({metrics['rule_correct']}/{metrics['total_claims']})"
    )
    lines.append("")

    lines.append("Confusion Matrix (rows = Actual, cols = Predicted)")
    header = f"{'Actual \\ Pred':<14} " + " ".join(f"{lbl:>10}" for lbl in LABELS_ORDER)
    lines.append(header)
    lines.append("-" * len(header))
    for true_lbl in LABELS_ORDER:
        row_vals = " ".join(
            f"{metrics['confusion_matrix'][true_lbl][pred_lbl]:>10}"
            for pred_lbl in LABELS_ORDER
        )
        lines.append(f"{true_lbl:<14} {row_vals}")
    lines.append("")

    lines.append("Per-Class Metrics")
    lines.append(f"{'Class':<14} {'Precision':>10} {'Recall':>10} {'F1':>10} {'Support':>10}")
    lines.append("-" * 58)
    for lbl in LABELS_ORDER:
        c = metrics["per_class"][lbl]
        lines.append(
            f"{lbl:<14} {c['precision']:>10.2%} {c['recall']:>10.2%} "
            f"{c['f1']:>10.2%} {c['support']:>10}"
        )
    lines.append("")

    lines.append("Accuracy by Claim Type")
    lines.append(f"{'Claim Type':<28} {'Count':>7} {'Decision Acc':>14} {'Rule-ID Acc':>13}")
    lines.append("-" * 66)
    for ctype, stats in metrics["by_claim_type"].items():
        lines.append(
            f"{ctype:<28} {stats['total']:>7} "
            f"{stats['decision_accuracy']:>14.2%} {stats['rule_id_accuracy']:>13.2%}"
        )
    lines.append("=" * 64)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Expense Claim Checker predictions.")
    parser.add_argument(
        "--labels",
        type=Path,
        default=Path("data/labels/dev.csv"),
        help="Ground-truth labels CSV (default: data/labels/dev.csv).",
    )
    parser.add_argument(
        "--predictions",
        type=Path,
        default=Path("predictions/dev_predictions.csv"),
        help="Predictions CSV (default: predictions/dev_predictions.csv).",
    )
    parser.add_argument(
        "--claims",
        type=Path,
        default=None,
        help="Optional claims .json/.jsonl file to group accuracy by bill category.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write metrics as JSON.",
    )
    args = parser.parse_args(argv)

    metrics = evaluate(args.labels, args.predictions, args.claims)
    print(format_report(metrics))

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
