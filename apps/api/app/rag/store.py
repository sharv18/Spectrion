"""Small curated knowledge base with deterministic retrieval.

Documents are project-written summaries of standard references (see each file's `source`). Retrieval picks documents
whose `triggers` match what the analysis actually measured, then ranks them with BM25 on the objective text. It never
fabricates a citation: the only things that can be cited are the files in `kb/`.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

KB_DIR = Path(__file__).parent / "kb"
_TOKEN = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class Doc:
    id: str
    title: str
    source: str
    triggers: frozenset[str]
    body: str


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def _parse(path: Path) -> Doc:
    head, _, body = path.read_text(encoding="utf-8").partition("\n---\n")
    meta = dict(line.split(":", 1) for line in head.splitlines() if ":" in line)
    return Doc(
        id=meta["id"].strip(), title=meta["title"].strip(), source=meta["source"].strip(),
        triggers=frozenset(t.strip() for t in meta["triggers"].split(",") if t.strip()), body=body.strip(),
    )


@lru_cache(maxsize=1)
def load_docs() -> tuple[Doc, ...]:
    return tuple(sorted((_parse(p) for p in KB_DIR.glob("*.md")), key=lambda d: d.id))


def normalise_quantity(q: str) -> str:
    """peak2_frequency_hz -> peak_frequency_hz so triggers do not depend on peak rank."""
    return re.sub(r"^peak\d+_", "peak_", q)


def _bm25(query: list[str], docs: list[Doc], k1: float = 1.5, b: float = 0.75) -> dict[str, float]:
    toks = {d.id: _tokens(d.title + " " + d.body) for d in docs}
    avg = sum(len(t) for t in toks.values()) / max(len(toks), 1)
    n = len(docs)
    scores: dict[str, float] = {}
    for d in docs:
        t, s = toks[d.id], 0.0
        for q in set(query):
            tf = t.count(q)
            if not tf:
                continue
            df = sum(1 for x in toks.values() if q in x)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            s += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(t) / avg))
        scores[d.id] = s
    return scores


def retrieve(triggers: set[str], objective: str = "", k: int = 6) -> list[dict]:
    """Documents whose triggers intersect what was measured, most relevant first. Empty if nothing matches."""
    docs = [d for d in load_docs() if d.triggers & triggers]
    if not docs:
        return []
    text = _bm25(_tokens(objective), docs) if objective.strip() else {}
    ranked = sorted(docs, key=lambda d: (-len(d.triggers & triggers), -text.get(d.id, 0.0), d.id))
    chosen: list[Doc] = []
    for trig in sorted(triggers):  # every measured quantity gets its best note before any quantity gets a second
        if not any(trig in d.triggers for d in chosen):
            best = next((d for d in ranked if trig in d.triggers), None)
            if best:
                chosen.append(best)
    chosen += [d for d in ranked if d not in chosen]
    return [{"id": d.id, "title": d.title, "source": d.source, "matched": sorted(d.triggers & triggers), "text": d.body} for d in chosen[:k]]
