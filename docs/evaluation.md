# Evaluation

Owner: Member 3.

## Evaluation Design

[`eval/evaluate.py`](../eval/evaluate.py) compares a predictions CSV (`claim_id,decision,rule_id`) against ground-truth labels (`data/labels/dev.csv` or sealed test labels) and reports:

1. **Decision Accuracy**: fraction of claims where `predicted decision == true decision` (`APPROVE`, `REJECT`, `NEEDS_INFO`).
2. **Rule-ID Accuracy**: fraction of claims where `predicted rule_id == true rule_id` (exact match, e.g. `R2.1`, `R3.2`, `R0`).
3. **Confusion Matrix**: 3×3 matrix over `APPROVE`, `REJECT`, `NEEDS_INFO` (rows = Actual, columns = Predicted), plus per-class precision, recall, F1, and support.
4. **Accuracy by Claim Type**:
   - When `--claims` (`.json`/`.jsonl`) is passed, claims are grouped by their bill category (`meal`, `cab`, `hotel`, `train`, `other`, `mixed`).
   - When only labels and predictions CSVs are passed, claims are grouped by the ground-truth policy rule group (`R0` Approved, `R1` General Bill Rules, `R2` Meals, `R3` Cabs & Taxis, `R4` Hotels, `R5` Train Travel, `R6` Expenses Not Covered).

## Baselines

[`eval/baseline.py`](../eval/baseline.py) implements two simple floors:
- **`majority`**: predicts the single most frequent `(decision, rule_id)` pair in the reference labels CSV.
- **`keyword`**: scans raw bill text for obvious keywords (alcohol terms → `R2.2`, non-covered expenses like flights/laundry → `R6.1`, unclear totals → `R1.6`, cab without time → `R3.2`, hotel without nights → `R4.3`, otherwise `APPROVE / R0`). It intentionally lacks regex field extraction, arithmetic/grade caps, and cross-claim SQL checks.

## Current Results

> **Status**: The evaluation harness (`eval/evaluate.py` and `eval/baseline.py`) is implemented and verified with unit tests (`tests/test_eval.py`). End-to-end dev and sealed-test numbers will be recorded here once Member 1's generated dataset/labels (`data/labels/dev.csv`) and Member 2's decision engine (`app/decide.py`, `scripts/predict.py`) are merged.

### Summary Table (to be populated after dev/test run)

| System | Split | Decision Accuracy | Rule-ID Accuracy |
| --- | --- | --- | --- |
| Baseline (`majority`) | dev | TBD | TBD |
| Baseline (`keyword`) | dev | TBD | TBD |
| Full Engine | dev | TBD | TBD |
| Full Engine | test (sealed) | TBD | TBD |

### Commands to Reproduce

```bash
# 1. Baseline on dev
python -m eval.baseline --mode majority --labels data/labels/dev.csv --output predictions/baseline_dev.csv
python -m eval.evaluate --labels data/labels/dev.csv --predictions predictions/baseline_dev.csv

# 2. Full engine on dev (once scripts/predict.py lands)
python -m eval.evaluate --labels data/labels/dev.csv --predictions predictions/dev_predictions.csv
```

## Error Analysis

Once the full engine runs on `dev`, list the 5–10 worst errors here categorized by root cause (`extraction`, `rule`, `retrieval`, or `LLM`) and the fix applied before the final sealed-test run.
