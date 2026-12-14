"""Split the generated claims into a dev set and a sealed test set. Owner: Member 1.

    python -m scripts.split              # default seed 52, 40 test claims

The split is stratified by decision, so dev and test have the same mix of
APPROVE, REJECT and NEEDS_INFO. It writes:
    data/labels/dev.csv            claim_id, decision, rule_id, scenario (tune on this)
    data/labels/test.csv           the sealed test labels: never tune on these
    data/splits/split_manifest.json  seed, claim IDs per split and a SHA-256 of every
                                     test claim, so anyone can check the test set was
                                     not changed after the split was committed

The manifest is the seal. This script refuses to overwrite it unless --force is
given, and --force should only ever be used before any modelling has started.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
LABELS = ROOT / "data" / "labels"
MANIFEST = ROOT / "data" / "splits" / "split_manifest.json"
LABEL_COLUMNS = ["claim_id", "decision", "rule_id", "scenario"]


def claim_hash(claim_line: str) -> str:
    return hashlib.sha256(claim_line.strip().encode("utf-8")).hexdigest()


def stratified_split(rows: list[dict], n_test: int, seed: int) -> tuple[list[dict], list[dict]]:
    rng = random.Random(seed)
    by_decision: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_decision[row["decision"]].append(row)

    test_ids: set[str] = set()
    for decision in sorted(by_decision):
        group = sorted(by_decision[decision], key=lambda r: r["claim_id"])
        rng.shuffle(group)
        share = round(n_test * len(group) / len(rows))
        test_ids |= {r["claim_id"] for r in group[:share]}

    dev = [r for r in rows if r["claim_id"] not in test_ids]
    test = [r for r in rows if r["claim_id"] in test_ids]
    return dev, test


def write_labels(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=LABEL_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def verify() -> None:
    """Fail if any regenerated test claim differs from the one sealed in the manifest."""
    with open(MANIFEST, encoding="utf-8") as f:
        sealed = json.load(f)["test_claim_sha256"]
    current = {}
    with open(RAW / "claims.jsonl", encoding="utf-8") as f:
        for line in f:
            current[json.loads(line)["claim_id"]] = claim_hash(line)
    changed = [cid for cid, digest in sealed.items() if current.get(cid) != digest]
    if changed:
        raise SystemExit(
            f"{len(changed)} sealed test claims differ from the manifest: {changed[:5]}"
        )
    print(f"OK: all {len(sealed)} sealed test claims match the manifest")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=52)
    parser.add_argument("--n-test", type=int, default=40)
    parser.add_argument("--force", action="store_true", help="overwrite an existing manifest")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="check regenerated test claims against the committed manifest",
    )
    args = parser.parse_args()

    if args.verify:
        verify()
        return
    if MANIFEST.exists() and not args.force:
        raise SystemExit(
            f"{MANIFEST.relative_to(ROOT)} exists: the test set is already sealed. "
            "Use --force only if no modelling has happened yet."
        )

    with open(RAW / "labels_all.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    claim_lines = {}
    with open(RAW / "claims.jsonl", encoding="utf-8") as f:
        for line in f:
            claim_lines[json.loads(line)["claim_id"]] = line

    dev, test = stratified_split(rows, args.n_test, args.seed)
    LABELS.mkdir(parents=True, exist_ok=True)
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    write_labels(LABELS / "dev.csv", dev)
    write_labels(LABELS / "test.csv", test)

    def counts(part):
        out: dict[str, int] = {}
        for r in part:
            out[r["decision"]] = out.get(r["decision"], 0) + 1
        return dict(sorted(out.items()))

    manifest = {
        "seed": args.seed,
        "n_dev": len(dev),
        "n_test": len(test),
        "dev_counts": counts(dev),
        "test_counts": counts(test),
        "dev_claim_ids": [r["claim_id"] for r in dev],
        "test_claim_sha256": {r["claim_id"]: claim_hash(claim_lines[r["claim_id"]]) for r in test},
    }
    with open(MANIFEST, "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    print(f"dev={len(dev)} {manifest['dev_counts']}  test={len(test)} {manifest['test_counts']}")


if __name__ == "__main__":
    main()
