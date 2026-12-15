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

> **Status**: Dev and sealed-test numbers below. The engine ran rules and regex only
> (`--no-llm`), with PostgreSQL for the duplicate and daily-meal-cap checks. Each sealed test was
> run once, after tuning on the dev sets only, and before two small bill-number fixes found on
> fresh generator seeds (see DATA.md); they have not been re-run. Both sets are synthetic and share
> one generator.

### Summary Table

| System | Split | Decision Accuracy | Rule-ID Accuracy |
| --- | --- | --- | --- |
| Baseline (`majority`) | main dev | 43.33% (39/90) | 43.33% (39/90) |
| Baseline (`keyword`) | main dev | 36.67% (33/90) | 23.33% (21/90) |
| Full Engine | main dev | 100% (90/90) | 100% (90/90) |
| Full Engine | main test (sealed) | 100% (40/40) | 100% (40/40) |
| Full Engine, before extractor fixes | hard dev | 16.67% (5/30) | 6.67% (2/30) |
| Full Engine | hard dev | 100% (30/30) | 100% (30/30) |
| Full Engine | hard test (sealed) | 100% (50/50) | 100% (50/50) |

### Commands to Reproduce

```bash
# 1. Baseline on dev
python -m eval.baseline --mode majority --labels data/labels/dev.csv --output predictions/baseline_dev.csv
python -m eval.evaluate --labels data/labels/dev.csv --predictions predictions/baseline_dev.csv

# 2. Full engine on dev, then the hard dev set
python -m scripts.predict --split dev --no-llm
python -m eval.evaluate --labels data/labels/dev.csv --predictions predictions/dev_predictions.csv
python -m scripts.predict --set hard --split dev --no-llm
python -m eval.evaluate --labels data/labels/hard_dev.csv --predictions predictions/hard_dev_predictions.csv

# 3. Sealed tests: once, at the end
python -m scripts.predict --split test --final --no-llm
python -m scripts.predict --set hard --split test --final --no-llm
```

## Error Analysis

Hard dev, before the fix: all 30 claims came out NEEDS_INFO, so the cause was extraction. On
137 bills the regex found no date on 132, no category on 107, no bill number on 76, no GSTIN
on 72 and no total on 74 (40 missing, 34 flagged unclear).

| Root cause | Example on a hard bill | Fix in `app/extract.py` or `app/rules.py` |
| --- | --- | --- |
| extraction: date only from a `Date:` line | `Inv: M-1  Dt 13-Jul-2026`, `4th Aug '26` | find a date anywhere in 8 layouts; bill date = labelled or line-leading, never booked, arrival or departure |
| extraction: total labels and shapes | `NET PAYABLE Rs.525.OO`, `Grand Ttl`, `1055/-` | more labels, `/-`, and O accepted for 0 |
| extraction: other layouts | `No.CB-32586`, `GST#`, `Pick-up at: 21.35 hrs`, `cab hire from X to Y` | one pattern per layout |
| extraction: category never stated | restaurant "Hotel Ramya"; "Sapphire Stays" | infer from layout (`Tbl`, `Room`, `PNR`, `Dist km`) and a wider non-travel keyword list |
| extraction: train class names | `AC 3 Tier`, `SECOND AC` | mapped to SL, CC, 3A, 2A, 1A |
| extraction: vendor | `TAX INVOICE` header, uneven spacing | skip title lines, collapse spaces |
| extraction: LLM date check | model says `2026-08-04`, bill prints `4th Aug '26` | grounded against every printed date, not a fixed list of formats |
| rule: hubs | `KIA Terminal 2`, `ERS Jn`, `Egmore Stn` | R3.1 hub pattern (a bus terminal or "Station Road" still is not a hub) |
| rule: alcohol | `LIIT`, `House red`, `Single malt`, `Breezer` | R2.2 pattern |
