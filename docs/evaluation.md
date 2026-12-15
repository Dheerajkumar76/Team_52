# Evaluation

Owners: Member 3 (evaluation design, harness, baselines); results and error analysis by Member 1.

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

## Results

All runs: rules, regex and the tolerant second extraction pass, with PostgreSQL for the
cross-claim checks (R1.5, R2.1), and **no LLM calls** (`--no-llm`), so every number is
reproducible without an API key. The sealed test sets were each run **once**, after the
engine was frozen; nothing was changed after seeing their results.

### Main set (templated bills, `DATA.md`)

| System | Dev (90) decision | Dev rule ID | Test (40, sealed) decision | Test rule ID |
| --- | --- | --- | --- | --- |
| Baseline: majority | 43.3% | 43.3% | 45.0% | 45.0% |
| Baseline: keyword | 36.7% | 23.3% | 40.0% | 25.0% |
| **Engine** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |

### Hard set (messier bills, `DATA.md`, "The hard held-out set")

| System | Hard dev (30) decision | Hard dev rule ID | Hard test (50, sealed) decision | Hard test rule ID |
| --- | --- | --- | --- | --- |
| Baseline: majority | 46.7% | 46.7% | 46.0% | 46.0% |
| Baseline: keyword | 13.3% | 6.7% | 20.0% | 8.0% |
| Engine before the second pass (labelled regex only) | 16.7% | 6.7% | n/a | 2.0% |
| **Engine** | **100.0%** | **100.0%** | **98.0%** | **98.0%** |

Hard test confusion matrix (rows actual, columns predicted):

| Actual \ Predicted | APPROVE | REJECT | NEEDS_INFO |
| --- | --- | --- | --- |
| APPROVE | 23 | 0 | 0 |
| REJECT | 1 | 17 | 0 |
| NEEDS_INFO | 0 | 0 | 9 |

### Reproduce

```bash
python -m scripts.generate_data && python -m scripts.generate_hard
python -m scripts.load
python -m scripts.predict --split dev --no-llm
python -m scripts.predict --split hard_dev --no-llm
python -m scripts.predict --split test --final --no-llm          # sealed: run once
python -m scripts.predict --split hard_test --final --no-llm     # sealed: run once
python -m eval.evaluate --labels data/labels/hard_test.csv --predictions predictions/hard_test_predictions.csv
python -m eval.baseline --mode majority --labels data/labels/dev.csv --output predictions/baseline_dev.csv
```

## Error analysis

**The main set was too easy, and that was the most important finding.** The first engine
scored 100% on main dev with regex alone, so main-set accuracy says little. The hard set
was built to test reading bills the engine was not designed around. On it, the same
engine scored 16.7% on hard dev: its regex only understood the main set's exact labels
(`Date:`, `TOTAL:`, `Pickup:`).

Before the second pass, 28 of 30 hard-dev claims got the wrong rule, and in all 28 the
first failure was the same: no bill date found, so the claim stopped at NEEDS_INFO (R1.1).
Fixing one cause exposed the next, so the work went in rounds, measured on hard dev and
main dev after each:

| Round | Hard dev (rule ID) | Main dev | Cause found | Fix |
| --- | --- | --- | --- | --- |
| 0 | 6.7% | 100% | Dates only read from a `Date:` line in 7 formats | Read `Dt`, `dated`, `Date of Journey` (not `Booked on`) and 16 formats |
| 1 | 33.3% | 97.8% | The date pattern took "34 dated 20" from `M-23834 dated 2026...` as a date; an address line taken as the vendor when the name was missing | Month names must be real months, numbers whole; address-like lines are not vendors |
| 2 | 83.3% | 98.9% | A hotel's check-out date taken as the bill date (the labels say a stay's dates do not count under R1.1); OCR spacing (`No.  of nights`, `Aug  5, 2026`); `₹ 6,9O3.OO` read as ₹69; `Class: CC Coach B8` | Bill date never from arrival, departure, check-in or check-out; collapse spacing; a labelled total beats a stray currency figure; class code is the first word |
| 3 | 96.7% | 100% | A bill attached twice not caught: `ANNAPOORNA  FOODS` vs `ANNAPOORNA FOODS`, and the bill number swallowing the rest of its line | One spelling per vendor; a bill number is one token |
| 4 | 100% | 100% | | Engine frozen; sealed test sets run once |

Every error was extraction, not rules, retrieval or the LLM. The fixes form a second,
tolerant extraction pass (`app/patterns.py`, tested in `tests/test_patterns.py`). It fills
what the strict pass could not read, and corrects only three strict-pass guesses: an
unlabelled currency figure taken as the total, a bill number that ran on, and uneven
spacing in vendor names. Main dev was checked after every round; rounds 1 and 2 briefly
broke it, and both breaks were fixed before moving on. Two fixes are real bugs that would hit any bill, not
quirks of the hard data: a bill number that swallowed the rest of its line, and a stray
currency figure taken as the total.

**The one hard-test error (H0019, R2.2).** A meal bill submitted as a PDF lists
"House red (glass)". PDF text extraction drops indentation, and the item reader only
reads indented lines, so the drink was never seen and the claim was approved instead of
rejected. Fix (not applied, the test set is sealed): read items between the item header
and the first total line, regardless of indentation.

**Honest limits of these numbers.**
- The second pass was developed against hard dev, which comes from the same generator as
  hard test. 98% on hard test is therefore an optimistic estimate for real bills, whose
  layouts are far more varied than any generator.
- The LLM path (`app/llm.py`) is wired in for fields both passes miss, but no result here
  uses it. Its value on real, scanned or handwritten bills is untested.
- Both test sets are small (40 and 50 claims): one claim is 2 to 2.5 percentage points.
