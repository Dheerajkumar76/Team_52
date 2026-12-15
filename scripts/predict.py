"""Run the decision engine over a set of claims and write claim_id,decision,rule_id to CSV.

    python -m scripts.predict --split dev                  # tune on this
    python -m scripts.predict --set hard --split dev       # the hard set, dev part
    python -m scripts.predict --split test --final         # once, at the very end
    python -m scripts.predict --set hard --split test --final

A sealed test set (data/labels/test.csv, hard_test.csv) is refused unless --final is given, so
nobody runs it by accident while tuning. Claims come from data/raw/claims.jsonl (main set,
scripts/generate_data.py) or data/raw_hard/claims.jsonl (scripts/generate_hard.py); the split
decides which claim IDs are run.

Options:
    --no-db     skip PostgreSQL: the duplicate (R1.5) and daily meal cap (R2.1) checks then only
                see the bills inside one claim, so those two rules are weaker.
    --no-llm    rules and regex only, no LLM calls.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

from app.db import get_conn
from app.decide import decide
from app.schemas import PREDICTION_COLUMNS, ClaimInput

ROOT = Path(__file__).resolve().parent.parent
# Per set: where its claims are, and the file prefix of its labels and predictions.
SETS = {
    "main": {"claims": ROOT / "data" / "raw" / "claims.jsonl", "prefix": ""},
    "hard": {"claims": ROOT / "data" / "raw_hard" / "claims.jsonl", "prefix": "hard_"},
}

log = logging.getLogger("predict")


def load_claims(claims_path: Path, claim_ids: list[str]) -> list[ClaimInput]:
    wanted = set(claim_ids)
    by_id: dict[str, ClaimInput] = {}
    with claims_path.open(encoding="utf-8") as handle:
        for line in handle:
            data = json.loads(line)
            if data["claim_id"] in wanted:
                for bill in data["bills"]:
                    if bill.get("pdf_path") and not Path(bill["pdf_path"]).is_absolute():
                        bill["pdf_path"] = str(ROOT / bill["pdf_path"])
                by_id[data["claim_id"]] = ClaimInput(**data)
    missing = [cid for cid in claim_ids if cid not in by_id]
    if missing:
        raise SystemExit(f"claims not found in {claims_path}: {', '.join(missing[:5])} ...")
    return [by_id[cid] for cid in claim_ids]


def read_ids(labels_path: Path) -> list[str]:
    with labels_path.open(encoding="utf-8", newline="") as handle:
        return [row["claim_id"] for row in csv.DictReader(handle)]


def write_predictions(path: Path, rows: list[tuple[str, str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(PREDICTION_COLUMNS)
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--set", choices=sorted(SETS), default="main", dest="data_set")
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--final", action="store_true", help="required to run the sealed test set")
    parser.add_argument("--claims", type=Path, default=None, help="default: the set's claims.jsonl")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--no-db", action="store_true")
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args(argv)

    if args.split == "test" and not args.final:
        print(
            "The sealed test set is run once, at the end. Add --final if this is the final run.",
            file=sys.stderr,
        )
        return 2
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    cfg = SETS[args.data_set]
    labels_path = ROOT / "data" / "labels" / f"{cfg['prefix']}{args.split}.csv"
    claims = load_claims(args.claims or cfg["claims"], read_ids(labels_path))
    rows: list[tuple[str, str, str]] = []
    with nullcontext() if args.no_db else get_conn() as conn:
        for claim in claims:
            decision = decide(claim, conn, use_llm=not args.no_llm)
            if conn is not None:
                conn.commit()
            rows.append((claim.claim_id, decision.decision.value, decision.rule_id))
            log.info(
                "%s -> %s %s | %s",
                claim.claim_id,
                decision.decision.value,
                decision.rule_id,
                decision.reason,
            )

    output = args.output or ROOT / "predictions" / f"{cfg['prefix']}{args.split}_predictions.csv"
    write_predictions(output, rows)
    print(f"wrote {len(rows)} predictions to {output}")
    print("decisions:", dict(Counter(r[1] for r in rows)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
