"""Split the generated claims into a dev set and a sealed test set. Owner: Member 1.

    python -m scripts.split              # default seed 52, 40 test claims
    python -m scripts.split --set hard   # the hard set: 30 dev, 50 sealed test, own manifest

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
LABELS = ROOT / "data" / "labels"
# Each set has its own data folder, label file prefix and manifest.
SETS = {
    "main": {
        "raw": ROOT / "data" / "raw",
        "prefix": "",
        "n_test": 40,
        "seed": 52,
        "manifest": ROOT / "data" / "splits" / "split_manifest.json",
    },
    "hard": {
        "raw": ROOT / "data" / "raw_hard",
        "prefix": "hard_",
        "n_test": 50,
        "seed": 2027,
        "manifest": ROOT / "data" / "splits" / "hard_split_manifest.json",
    },
}
RAW = SETS["main"]["raw"]
MANIFEST = SETS["main"]["manifest"]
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


def verify(raw: Path = RAW, manifest: Path = MANIFEST) -> None:
    """Fail if any regenerated test claim differs from the one sealed in the manifest."""
    with open(manifest, encoding="utf-8") as f:
        sealed = json.load(f)["test_claim_sha256"]
    current = {}
    with open(raw / "claims.jsonl", encoding="utf-8") as f:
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
    parser.add_argument("--set", choices=sorted(SETS), default="main")
    parser.add_argument("--seed", type=int, help="default: 52 for main, 2027 for hard")
    parser.add_argument("--n-test", type=int, help="default: 40 for main, 50 for hard")
    parser.add_argument("--force", action="store_true", help="overwrite an existing manifest")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="check regenerated test claims against the committed manifest",
    )
    args = parser.parse_args()
    cfg = SETS[args.set]
    raw, manifest_path, prefix = cfg["raw"], cfg["manifest"], cfg["prefix"]
    seed = cfg["seed"] if args.seed is None else args.seed
    n_test = cfg["n_test"] if args.n_test is None else args.n_test

    if args.verify:
        verify(raw, manifest_path)
        return
    if manifest_path.exists() and not args.force:
        raise SystemExit(
            f"{manifest_path.relative_to(ROOT)} exists: the test set is already sealed. "
            "Use --force only if no modelling has happened yet."
        )

    with open(raw / "labels_all.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    claim_lines = {}
    with open(raw / "claims.jsonl", encoding="utf-8") as f:
        for line in f:
            claim_lines[json.loads(line)["claim_id"]] = line

    dev, test = stratified_split(rows, n_test, seed)
    LABELS.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    write_labels(LABELS / f"{prefix}dev.csv", dev)
    write_labels(LABELS / f"{prefix}test.csv", test)

    def counts(part):
        out: dict[str, int] = {}
        for r in part:
            out[r["decision"]] = out.get(r["decision"], 0) + 1
        return dict(sorted(out.items()))

    manifest = {
        "set": args.set,
        "seed": seed,
        "n_dev": len(dev),
        "n_test": len(test),
        "dev_counts": counts(dev),
        "test_counts": counts(test),
        "dev_claim_ids": [r["claim_id"] for r in dev],
        "test_claim_sha256": {r["claim_id"]: claim_hash(claim_lines[r["claim_id"]]) for r in test},
    }
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    print(f"dev={len(dev)} {manifest['dev_counts']}  test={len(test)} {manifest['test_counts']}")


if __name__ == "__main__":
    main()
