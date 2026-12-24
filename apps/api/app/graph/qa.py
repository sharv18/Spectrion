"""Questions about one analysed signal. The model only sees measured facts from the stored report and results (never raw
samples), and an answer containing a number that is not among those facts is withheld."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.graph.nodes import _numbers
from app.llm.manager import LLMUnavailable, get_llm_manager
from app.storage.local import get_storage

log = logging.getLogger("signalsleuth.qa")


class _Answer(BaseModel):
    answerable: bool
    answer: str = Field(max_length=2000, description="the one-sentence direct answer")
    points: list[str] = Field(description="3 to 5 'Label: text' points for summary questions, otherwise an empty list")
    evidence_ids: list[str]

    @field_validator("evidence_ids")
    @classmethod
    def _trim(cls, ids: list[str]) -> list[str]:
        return ids[:12]  # a long list is harmless; rejecting the whole answer over it is not


SYSTEM = (
    "You explain one analysed signal to someone who is not a signal-processing expert, using only the facts given.\n"
    "Truth rules: never state a number that is not in the facts or the question; keep units as the facts give them; do not calculate "
    "new values; copy numbers exactly as written and never round them yourself; do not predict the future; do not name physical causes (bearings, gears, faults) or call something a harmonic unless "
    "the facts say so. If the facts cannot answer, set answerable=false and say what was not measured.\n"
    "Style: put one short sentence that answers the question directly in 'answer'. For a narrow question leave 'points' empty. For a "
    "summary, overview or description, put 3 to 5 items in 'points', each a short label, a colon and under 25 words, for example "
    "'Main tone: ...'. Use everyday words. Combine channels that behave alike. Never mention spectral flatness, spectral centroid, "
    "crest factor, RMS or z-scores unless the question uses that word; say loudness or level instead. Call outliers 'samples far from "
    "the typical level', not faults. No headings, no bold, no measurement ids in the text.\n"
    'Reply with one flat JSON object with exactly the keys "answerable", "answer", "points" and "evidence_ids" (at most six measurement ids such '
    'as E1), for example {"answerable": true, "answer": "...", "points": [], "evidence_ids": ["E1"]}. Never repeat the schema and never nest the values '
    'under "properties".'
)


BROAD = re.compile(r"summar|overview|describe|tell me about|explain (this|the)|what('s| is) in", re.IGNORECASE)


def _readable(facts: str) -> str:
    """Write numbers the way people say them, so the model only has to copy them: large frequencies as plain digits
    (older reports store 4.41e+04) and decimals to three significant figures. Counts and tiny values stay exact."""
    def plain(m: re.Match) -> str:
        v = float(m[1])
        return f"{v:.0f} Hz ({v / 1000:g} kHz)"

    def short(m: re.Match) -> str:
        v = float(m[0])
        return f"{v:.0f}" if v >= 1000 else f"{v:.3g}"

    facts = re.sub(r"(?<![\w.])\d+\.\d+(?![\d.]|e[+-])", short, facts)
    return re.sub(r"(\d+(?:\.\d+)?e\+\d+) Hz", plain, facts)


def _facts(analysis_id: str, report: dict[str, Any]) -> str:
    lines: list[str] = []
    for s in report.get("sections", []):
        if s["title"] in ("Signal characteristics", "Processing methods"):
            lines.append(s["body"].split("Rationale:")[0].strip())
    lines += [f"{m['id']}: {m['text']}" for m in report.get("measurements", [])[:40]]
    lines += [f"Finding ({f['severity']}): {f['text']}" for f in report.get("findings", [])]
    key = f"analyses/{analysis_id}/statistical.json"
    if get_storage().path_for(key).exists():
        for c in json.loads(get_storage().read_bytes(key)).get("statistical") or []:
            if c.get("window_rms"):
                values = ", ".join(f"{v:.4g}" for v in c["window_rms"])
                lines.append(f"RMS of '{c['name']}' in equal time windows, in time order: {values}.")
    conf = report.get("confidence") or {}
    lines.append(f"Confidence {conf.get('score')} of 1. " + "; ".join(conf.get("reasons", [])))
    lines += [f"Limitation: {x}" for x in report.get("limitations", [])[:6]]
    return "\n".join(lines)


def _unmeasured(answer: str, allowed_text: str) -> list[float]:
    """Numbers in the answer that match nothing in the facts or the question."""
    allowed = _numbers(allowed_text)
    return sorted(n for n in _numbers(answer) if not any(abs(n - a) <= 0.005 * max(abs(a), 1e-9) + 1e-9 for a in allowed))


def _grounded(answer: str, allowed_text: str) -> bool:
    return not _unmeasured(answer, allowed_text)


def ask(analysis_id: str, report: dict[str, Any], question: str, extra: list[str] | None = None) -> dict[str, Any]:
    """Returns status 'answered', 'not_measured', 'withheld' or 'unavailable' with a message for the user."""
    facts = _readable("\n".join([_facts(analysis_id, report), *(extra or [])]))
    user = f"Facts:\n{facts}\n\nQuestion: {question}"
    if BROAD.search(question):
        user += ("\n\nThis asks for a summary: fill 'points' with 4 items labelled Length and channels, Main tone, Loudness, "
                 "Unusual moments or noise.")
    for _ in range(2):  # one retry when the model slips in a number of its own
        try:
            out = get_llm_manager().invoke_structured(_Answer, SYSTEM, user, purpose="ask", analysis_id=None, max_tokens=900)
        except LLMUnavailable as exc:
            return {"status": "unavailable", "answer": f"The language model is not available right now ({exc.reason.replace('_', ' ')}). "
                    "The measurements on this page are still valid.", "evidence": []}
        text = "\n".join([out.answer, *(f"- {p.lstrip('- ')}" for p in out.points[:6])])
        missing = _unmeasured(text, f"{facts}\n{question}")
        if not missing:
            break
        log.warning("answer used unmeasured numbers %s", missing)
        user += (f"\n\nYour previous answer used {', '.join(f'{n:g}' for n in missing)}, which are not in the facts. "
                 "Copy numbers exactly as written in the facts, or leave them out.")
    else:
        return {"status": "withheld", "answer": "The model's answer used a number that was not measured, so it is not shown. "
                "Try asking about the values in the Measured values table.", "evidence": []}
    by_id = {m["id"]: m for m in report.get("measurements", [])}
    evidence = [by_id[i]["text"] for i in dict.fromkeys(out.evidence_ids) if i in by_id]
    return {"status": "answered" if out.answerable else "not_measured", "answer": text, "evidence": evidence}
