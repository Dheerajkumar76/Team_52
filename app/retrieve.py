"""Policy retrieval (RAG). Owner: Member 2.

The policy is split into one chunk per rule (R0, R1.1, R1.2, ...). For a question about a
claim, `retrieve` returns the few rules most relevant to it, and decide.py puts only those in
the LLM prompt.

Ranking is PostgreSQL full-text search (`to_tsvector` / `ts_rank`) when a connection is
given, and a plain token-overlap score otherwise (tests, no database). The chunks are passed
to PostgreSQL inline, so no extra table is needed.

Where retrieval helps and where it does not: with about 20 short rules, a lookup by bill
category would work for every standard bill. Retrieval earns its place on the cases a lookup
misses: an expense nobody planned for ("spa treatment", "movie ticket"), or free text such as
"a pint of lager" or "taxi from the bus stand". There the question text is matched to the
rule wording instead of to a fixed list. It does not understand meaning: it is keyword
matching with stemming, so a synonym the policy never uses will not be found (a pgvector
embedding index would be the next step).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

POLICY_PATH = Path(__file__).resolve().parent.parent / "policy" / "policy.md"
RULE_START = re.compile(r"^(R\d+(?:\.\d+)?)\.?\s+(\S.*)$")
STOPWORDS = {
    "a",
    "an",
    "the",
    "of",
    "to",
    "is",
    "are",
    "and",
    "or",
    "in",
    "on",
    "for",
    "it",
    "if",
    "be",
    "by",
    "any",
    "with",
    "at",
    "as",
    "this",
    "that",
    "than",
    "must",
    "not",
    "no",
    "from",
}


@dataclass(frozen=True)
class Chunk:
    rule_id: str
    text: str


def load_chunks(path: Path = POLICY_PATH) -> list[Chunk]:
    """Split the policy into one chunk per rule. Tables stay with the rule above them."""
    chunks: list[tuple[str, list[str]]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            continue  # section headings
        match = RULE_START.match(line)
        if match:
            chunks.append((match.group(1), [line.strip()]))
        elif chunks and line.strip():
            chunks[-1][1].append(line.strip())
    return [Chunk(rule_id, " ".join(lines)) for rule_id, lines in chunks]


def policy_rule_ids(path: Path = POLICY_PATH) -> set[str]:
    return {chunk.rule_id for chunk in load_chunks(path)}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w.rstrip("s") for w in words if w not in STOPWORDS and len(w) > 1}


def _rank_in_memory(chunks: list[Chunk], query: str) -> list[tuple[Chunk, float]]:
    wanted = _tokens(query)
    scored = []
    for chunk in chunks:
        overlap = len(wanted & _tokens(chunk.text))
        scored.append((chunk, overlap / (len(_tokens(chunk.text)) ** 0.5 or 1)))
    return scored


def _rank_postgres(conn, chunks: list[Chunk], query: str) -> list[tuple[Chunk, float]]:
    # OR the query terms: websearch_to_tsquery would AND them and match almost nothing.
    terms = sorted(_tokens(query))
    if not terms:
        return [(chunk, 0.0) for chunk in chunks]
    rows = conn.execute(
        """
        SELECT rule_id, ts_rank(to_tsvector('english', body), to_tsquery('english', %s)) AS score
        FROM unnest(%s::text[], %s::text[]) AS t(rule_id, body)
        """,
        (" | ".join(terms), [c.rule_id for c in chunks], [c.text for c in chunks]),
    ).fetchall()
    scores = {
        (r["rule_id"] if isinstance(r, dict) else r[0]): float(
            r["score"] if isinstance(r, dict) else r[1]
        )
        for r in rows
    }
    return [(chunk, scores.get(chunk.rule_id, 0.0)) for chunk in chunks]


def retrieve(query: str, conn=None, k: int = 4, always: tuple[str, ...] = ("R0",)) -> list[Chunk]:
    """The k rules that best match the query, plus the rules in `always`, in rule order."""
    chunks = load_chunks()
    try:
        ranked = (
            _rank_postgres(conn, chunks, query)
            if conn is not None
            else _rank_in_memory(chunks, query)
        )
    except Exception:  # database trouble must not stop a decision
        ranked = _rank_in_memory(chunks, query)
    ranked.sort(key=lambda pair: (-pair[1], pair[0].rule_id))
    chosen = {chunk.rule_id for chunk, score in ranked[:k] if score > 0} | set(always)
    keep = [chunk for chunk in chunks if chunk.rule_id in chosen]
    return keep
