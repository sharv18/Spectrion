"""LangGraph node functions. Scientific work is deterministic Python (app/dsp); the model is used only in
`llm_dsp_router` and `llm_report`, both with deterministic fallbacks and output validation."""
from __future__ import annotations

import functools
import json
import logging
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from langgraph.errors import GraphInterrupt
from langgraph.types import Send, interrupt
from pydantic import BaseModel, Field

from app.db import models
from app.db.session import SessionLocal
from app.dsp.analysis import run_frequency_domain, run_statistical, run_time_domain
from app.dsp.signal import OPERATION_IDS, load_cached, operation_availability, profile_signal
from app.graph.state import RunState
from app.llm.manager import LLMUnavailable, get_llm_manager
from app.rag.store import normalise_quantity, retrieve
from app.schemas.api import QualityIssue, SignalMetadata
from app.storage.local import get_storage

log = logging.getLogger("signalsleuth.graph")

OP_DOMAIN = {"waveform_stats": "time", "envelope": "time", "autocorrelation": "time", "spectrum": "frequency", "psd": "frequency",
             "spectrogram": "frequency", "histogram": "statistical", "outliers": "statistical", "stationarity": "statistical"}
SPECIALIST_NODE = {"time": "time_domain_specialist", "frequency": "frequency_domain_specialist", "statistical": "statistical_specialist"}
ACQUISITION_CODES = {"unreadable", "too_short", "non_finite", "constant_signal", "possible_clipping", "non_uniform_sampling", "no_sample_rate"}
REVIEW_CONFIDENCE = 0.5
FINDING_TRIGGER = {"amplitude_outliers": "outlier_count", "non_stationary_level": "rms_variation", "impulsive_content": "excess_kurtosis",
                   "narrowband_component": "peak_frequency_hz", "acquisition_artifact": "possible_clipping"}


# ------------------------------------------------------------------ events and tracing
def emit(analysis_id: str, node: str, type_: str, payload: dict | None = None) -> None:
    try:
        with SessionLocal() as db:
            db.add(models.WorkflowEvent(analysis_id=analysis_id, node=node, type=type_, payload_json=payload or {}))
            db.commit()
    except Exception:
        log.exception("could not record workflow event")


class RecoverableNodeError(Exception):
    """A branch failed but the run can continue. `fallback` is the state update recorded instead of results."""

    def __init__(self, message: str, fallback: dict):
        super().__init__(message)
        self.fallback = fallback


def traced(name: str):
    def deco(fn):
        @functools.wraps(fn)
        def run(state: dict) -> dict:
            aid = state["analysis_id"]
            t0 = time.perf_counter()
            emit(aid, name, "node_started")
            try:
                out = dict(fn(state) or {})
            except GraphInterrupt:
                emit(aid, name, "log", {"message": "Paused for human review"})
                raise
            except RecoverableNodeError as exc:
                ms = (time.perf_counter() - t0) * 1000
                emit(aid, name, "node_failed", {"error": str(exc), "duration_ms": round(ms, 1), "recovered": True})
                return {**exc.fallback, "node_timings": {name: ms}}
            except Exception as exc:
                emit(aid, name, "node_failed", {"error": f"{type(exc).__name__}: {exc}"[:300]})
                raise
            ms = (time.perf_counter() - t0) * 1000
            out["node_timings"] = {name: ms}
            emit(aid, name, "node_completed", {"duration_ms": round(ms, 1)})
            return out
        return run
    return deco


def _fmt(v: float) -> str:
    return f"{v:.0f}" if abs(v) >= 1e4 else f"{v:.4g}"  # large values as plain digits, not 4.41e+04


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


# ------------------------------------------------------------------ intake, profiling, quality
@traced("signal_intake")
def signal_intake(state: RunState) -> dict:
    with SessionLocal() as db:
        a = db.get(models.Analysis, state["analysis_id"])
        d = db.get(models.Dataset, a.dataset_id) if a else None
        if not a or not d:
            raise ValueError("analysis or dataset no longer exists")
        opts = a.options_json or {}
        return {
            "dataset_id": d.id, "objective": a.objective, "mode": a.mode, "requested_ops": opts.get("operations"),
            "signal_ref": {"storage_key": d.storage_key, "format": d.format, "user_sample_rate": d.user_sample_rate},
            "signal_metadata": d.metadata_json or {}, "quality": d.quality_json or [],
        }


@traced("signal_profiler")
def signal_profiler(state: RunState) -> dict:
    ref = state["signal_ref"]
    if not state.get("signal_metadata"):
        return {"signal_profile": {}}  # unreadable file: the quality step will end the run
    sig = load_cached(get_storage().path_for(ref["storage_key"]), ref["format"], ref["user_sample_rate"])
    profile = profile_signal(sig)
    return {"signal_profile": profile.model_dump(), "processing_provenance": [{"step": "profile", "load_time_ms": round(sig.load_time_ms, 1)}]}


@traced("acquisition_quality_separator")
def acquisition_quality_separator(state: RunState) -> dict:
    quality = state.get("quality", [])
    blocking = [q for q in quality if q["severity"] == "error"]
    ok = not blocking and bool(state.get("signal_metadata"))
    meta = SignalMetadata(**state["signal_metadata"]) if state.get("signal_metadata") else None
    ops = [o.id for o in operation_availability(meta, [QualityIssue(**q) for q in quality]) if o.available] if meta else []
    emit(state["analysis_id"], "acquisition_quality_separator", "route_decision", {
        "to": "budget_gate_router" if ok else "acquisition_report", "reason": "usable signal" if ok else "blocking data-quality error",
        "acquisition_issues": [q["code"] for q in quality if q["code"] in ACQUISITION_CODES]})
    return {"acquisition_ok": ok, "available_ops": ops}


# ------------------------------------------------------------------ routing
class RouterChoice(BaseModel):
    operations: list[str] = Field(max_length=9, description="ids of the DSP operations to run")
    rationale: str = Field(max_length=300)


def _by_domain(ops: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for op in OPERATION_IDS:
        if op in ops:
            out.setdefault(OP_DOMAIN[op], []).append(op)
    return out


@traced("budget_gate_router")
def budget_gate_router(state: RunState) -> dict:
    mgr = get_llm_manager()
    st = mgr.state()
    use_llm = st == "ready" and state["mode"] == "auto" and len(state["available_ops"]) > 1
    reason = "language model available" if use_llm else ("controlled mode: operations chosen by the user" if state["mode"] != "auto" else f"language model {st}")
    emit(state["analysis_id"], "budget_gate_router", "route_decision", {"to": "llm_dsp_router" if use_llm else "template_dsp_router", "reason": reason})
    out: dict = {"use_llm_router": use_llm, "budget_information": {"llm_state_at_routing": st}}
    if state["mode"] == "auto" and st != "ready":
        out["unavailable_ai"] = [f"DSP routing used fixed compatibility rules because the language model was {st}."]
    return out


def _tools_event(state: RunState, ops: list[str], router: str, rationale: str) -> dict:
    tools = _by_domain(ops)
    emit(state["analysis_id"], f"{router}_dsp_router", "tool_selected", {"operations": ops, "domains": list(tools), "rationale": rationale})
    return {"selected_tools": tools, "router_used": router, "router_rationale": rationale}


def _template_choice(state: RunState) -> tuple[list[str], str]:
    avail = state["available_ops"]
    if state["mode"] == "controlled" and state.get("requested_ops"):
        ops = [o for o in avail if o in state["requested_ops"]]
        skipped = [o for o in state["requested_ops"] if o not in avail]
        return ops, "Operations chosen by the user" + (f"; unavailable and skipped: {', '.join(skipped)}." if skipped else ".")
    return list(avail), "Every operation this signal supports (fixed compatibility rules)."


@traced("template_dsp_router")
def template_dsp_router(state: RunState) -> dict:
    ops, why = _template_choice(state)
    return _tools_event(state, ops, "template", why)


@traced("llm_dsp_router")
def llm_dsp_router(state: RunState) -> dict:
    meta, avail = state["signal_metadata"], state["available_ops"]
    prof = (state.get("signal_profile") or {}).get("channels", [{}])[0]
    facts = (f"samples={meta.get('n_samples')}, sample_rate_hz={meta.get('sample_rate_hz')}, channels={meta.get('n_channels')}, "
             f"first-channel rms={_fmt(prof.get('rms', 0))}, crest_factor={prof.get('crest_factor')}, excess_kurtosis={prof.get('excess_kurtosis')}")
    labels = {o.id: o.label for o in operation_availability(SignalMetadata(**meta), [QualityIssue(**q) for q in state["quality"]])}
    user = f"Objective: {state['objective']}\nSignal: {facts}\nAllowed operations:\n" + "\n".join(f"- {o}: {labels[o]}" for o in avail)
    system = ("You select digital signal processing operations for an analysis. Choose only ids from the allowed list that help the objective. "
              "Prefer a focused set; always include waveform_stats. Do not invent ids.")
    try:
        choice = get_llm_manager().invoke_structured(RouterChoice, system, user, purpose="llm_dsp_router", analysis_id=state["analysis_id"], max_tokens=600)
        ops = [o for o in dict.fromkeys(choice.operations) if o in avail]  # never trust the model: keep only allowed ids
        if "waveform_stats" in avail and "waveform_stats" not in ops:
            ops.insert(0, "waveform_stats")
        if not ops:
            raise LLMUnavailable("invalid", "model chose no valid operations")
        return {**_tools_event(state, ops, "llm", choice.rationale), "unavailable_ai": []}
    except LLMUnavailable as exc:
        ops, why = _template_choice(state)
        note = f"DSP routing fell back to fixed rules: language model {exc.reason}."
        return {**_tools_event(state, ops, "template", why), "unavailable_ai": [note]}


def dispatch(state: RunState) -> list[Send] | str:
    """Send one branch per relevant domain; branches run in parallel and merge through reducers."""
    sends = [Send(SPECIALIST_NODE[d], {"analysis_id": state["analysis_id"], "signal_ref": state["signal_ref"], "ops": ops, "domain": d})
             for d, ops in state.get("selected_tools", {}).items() if ops]
    return sends or "evidence_triangulator"


# ------------------------------------------------------------------ specialists
def _m(ch: str, quantity: str, value: float, unit: str, path: list, text: str) -> dict:
    return {"channel": ch, "quantity": quantity, "value": float(value), "unit": unit, "path": path, "text": text}


def _measurements(domain: str, result: Any) -> list[dict]:
    out: list[dict] = []
    if domain == "time":
        for i, c in enumerate(result.time):
            out += [_m(c.name, "rms", c.rms, "signal units", ["time", i, "rms"], f"RMS of '{c.name}' is {_fmt(c.rms)} signal units."),
                    _m(c.name, "peak_abs", c.peak_abs, "signal units", ["time", i, "peak_abs"], f"Peak absolute amplitude of '{c.name}' is {_fmt(c.peak_abs)}.")]
            if c.crest_factor is not None:
                out.append(_m(c.name, "crest_factor", c.crest_factor, "ratio", ["time", i, "crest_factor"], f"Crest factor of '{c.name}' is {_fmt(c.crest_factor)}."))
            if c.periodicity_hz is not None:
                out.append(_m(c.name, "periodicity_hz", c.periodicity_hz, "Hz", ["time", i, "periodicity_hz"],
                              f"Autocorrelation of '{c.name}' shows periodicity near {_fmt(c.periodicity_hz)} Hz."))
    elif domain == "frequency":
        for i, c in enumerate(result.frequency):
            for k, p in enumerate(c.peaks[:3]):
                out += [_m(c.name, f"peak{k}_frequency_hz", p.frequency_hz, "Hz", ["frequency", i, "peaks", k, "frequency_hz"],
                           f"Spectral peak {k + 1} of '{c.name}' is at {_fmt(p.frequency_hz)} Hz."),
                        _m(c.name, f"peak{k}_amplitude", p.amplitude, "signal units", ["frequency", i, "peaks", k, "amplitude"],
                           f"Spectral peak {k + 1} of '{c.name}' has amplitude {_fmt(p.amplitude)} ({_fmt(p.relative_to_median_db)} dB above the median spectrum).")]
            if c.spectral_centroid_hz is not None:
                out.append(_m(c.name, "spectral_centroid_hz", c.spectral_centroid_hz, "Hz", ["frequency", i, "spectral_centroid_hz"],
                              f"Spectral centroid of '{c.name}' is {_fmt(c.spectral_centroid_hz)} Hz."))
            if c.spectral_flatness is not None:
                out.append(_m(c.name, "spectral_flatness", c.spectral_flatness, "ratio", ["frequency", i, "spectral_flatness"],
                              f"Spectral flatness of '{c.name}' is {_fmt(c.spectral_flatness)} (1 is noise-like, near 0 is tonal)."))
            if c.peak_to_median_psd_db is not None:
                out.append(_m(c.name, "peak_to_median_psd_db", c.peak_to_median_psd_db, "dB", ["frequency", i, "peak_to_median_psd_db"],
                              f"The strongest PSD component of '{c.name}' is {_fmt(c.peak_to_median_psd_db)} dB above the median PSD."))
    else:
        for i, c in enumerate(result.statistical):
            if c.excess_kurtosis is not None:
                out.append(_m(c.name, "excess_kurtosis", c.excess_kurtosis, "ratio", ["statistical", i, "excess_kurtosis"],
                              f"Excess kurtosis of '{c.name}' is {_fmt(c.excess_kurtosis)} (0 for Gaussian data)."))
            if c.outlier_count is not None:
                out.append(_m(c.name, "outlier_count", c.outlier_count, "samples", ["statistical", i, "outlier_count"],
                              f"'{c.name}' has {c.outlier_count} outlier sample(s) by the robust z-score rule (|z| > 4)."))
            if c.rms_variation is not None:
                out.append(_m(c.name, "rms_variation", c.rms_variation, "ratio", ["statistical", i, "rms_variation"],
                              f"RMS level of '{c.name}' varies by {_fmt(c.rms_variation)} (std/mean across 10 windows)."))
    return out


def _specialist(domain: str, runner):
    def body(state: dict) -> dict:
        ref = state["signal_ref"]
        try:
            sig = load_cached(get_storage().path_for(ref["storage_key"]), ref["format"], ref["user_sample_rate"])
            result = runner(sig, state["ops"])
        except Exception as exc:  # one failed branch must not sink the whole analysis
            raise RecoverableNodeError(str(exc), {"specialist_summaries": {domain: {"error": str(exc)[:300], "measurements": []}}}) from exc
        key = f"analyses/{state['analysis_id']}/{domain}.json"
        get_storage().write_bytes(key, result.model_dump_json().encode())
        prov = result.provenance.model_dump()
        emit(state["analysis_id"], SPECIALIST_NODE[domain], "log", {"operations": prov["operations"], "duration_ms": round(prov["duration_ms"], 1)})
        return {"results_refs": {domain: key}, "specialist_summaries": {domain: {"measurements": _measurements(domain, result), "operations": prov["operations"]}},
                "processing_provenance": [prov]}
    return body


time_domain_specialist = traced("time_domain_specialist")(_specialist("time", run_time_domain))
frequency_domain_specialist = traced("frequency_domain_specialist")(_specialist("frequency", run_frequency_domain))
statistical_specialist = traced("statistical_specialist")(_specialist("statistical", run_statistical))


# ------------------------------------------------------------------ evidence, retrieval, claims
@traced("evidence_triangulator")
def evidence_triangulator(state: RunState) -> dict:
    evidence: list[dict] = []
    for domain in ("time", "frequency", "statistical"):
        for m in state.get("specialist_summaries", {}).get(domain, {}).get("measurements", []):
            evidence.append({**m, "id": f"E{len(evidence) + 1}", "domain": domain})
    conflicts = []
    for ch in {e["channel"] for e in evidence}:
        per = [e for e in evidence if e["channel"] == ch]
        period = next((e for e in per if e["quantity"] == "periodicity_hz"), None)
        peaks = [e["value"] for e in per if re.fullmatch(r"peak\d_frequency_hz", e["quantity"])]
        if period and peaks:
            f = period["value"]
            consistent = any(abs(p - f * r) <= 0.1 * p for p in peaks for r in (1, 2, 3, 0.5, 1 / 3))
            if not consistent:
                conflicts.append({"channel": ch, "type": "periodicity_vs_spectrum", "evidence_ids": [period["id"]],
                                  "message": f"Autocorrelation periodicity ({_fmt(f)} Hz) does not match any of the top spectral peaks ({', '.join(_fmt(p) for p in peaks)} Hz)."})
    emit(state["analysis_id"], "evidence_triangulator", "log", {"evidence_items": len(evidence), "conflicts": len(conflicts)})
    return {"combined_evidence": evidence, "conflicts": conflicts}


@traced("rag_knowledge_retriever")
def rag_knowledge_retriever(state: RunState) -> dict:
    """Pick reference notes that match what was measured. Retrieved text explains; it is never evidence of a measurement."""
    triggers = {normalise_quantity(e["quantity"]) for e in state.get("combined_evidence", [])}
    triggers |= {o for s in state.get("specialist_summaries", {}).values() for o in s.get("operations", [])}
    triggers |= {q["code"] for q in state.get("quality", [])}
    if (state["signal_metadata"].get("n_samples") or 0) < 1000:
        triggers.add("short_record")
    docs = retrieve(triggers, state["objective"], k=6)
    emit(state["analysis_id"], "rag_knowledge_retriever", "log", {"documents": [d["id"] for d in docs], "matched_on": sorted(triggers)})
    return {"retrieved_documents": docs}


def _claims(evidence: list[dict]) -> list[dict]:
    claims: list[dict] = []
    by = {}
    for e in evidence:
        by.setdefault(e["channel"], {})[e["quantity"]] = e
    for ch, q in by.items():
        if "peak0_frequency_hz" in q:
            e = q["peak0_frequency_hz"]
            claims.append({"kind": "dominant_peak", "text": f"'{ch}' has its strongest spectral component at {_fmt(e['value'])} Hz.", "evidence_ids": [e["id"]], "path": e["path"], "value": e["value"]})
        if "periodicity_hz" in q:
            e = q["periodicity_hz"]
            claims.append({"kind": "value", "text": f"'{ch}' is periodic near {_fmt(e['value'])} Hz.", "evidence_ids": [e["id"]], "path": e["path"], "value": e["value"]})
        if "outlier_count" in q and q["outlier_count"]["value"] > 0:
            e = q["outlier_count"]
            claims.append({"kind": "value", "text": f"'{ch}' contains {int(e['value'])} outlier sample(s).", "evidence_ids": [e["id"]], "path": e["path"], "value": e["value"]})
        if "rms_variation" in q and q["rms_variation"]["value"] > 0.3:
            e = q["rms_variation"]
            claims.append({"kind": "value", "text": f"The level of '{ch}' changes substantially over the recording.", "evidence_ids": [e["id"]], "path": e["path"], "value": e["value"]})
        if "excess_kurtosis" in q and q["excess_kurtosis"]["value"] > 1:
            e = q["excess_kurtosis"]
            claims.append({"kind": "value", "text": f"The amplitude distribution of '{ch}' is heavy-tailed.", "evidence_ids": [e["id"]], "path": e["path"], "value": e["value"]})
    for i, c in enumerate(claims):
        c["id"] = f"C{i + 1}"
    return claims


def _lookup(doc: Any, path: list) -> Any:
    for p in path:
        doc = doc[p]
    return doc


@traced("scientific_claim_checker")
def scientific_claim_checker(state: RunState) -> dict:
    """Re-reads the stored DSP results and checks each claim against them. Retrieved text is never treated as proof of a measurement."""
    claims = _claims(state.get("combined_evidence", []))
    docs: dict[str, Any] = {}
    verified, blocked = [], []
    for c in claims:
        domain = c["path"][0]
        try:
            if domain not in docs:
                docs[domain] = json.loads(get_storage().read_bytes(state["results_refs"][domain]))
            doc = docs[domain]
            actual = _lookup(doc, c["path"])
            if abs(actual - c["value"]) > 1e-9 * max(1.0, abs(actual)):
                raise ValueError(f"stored value {_fmt(actual)} differs from claimed {_fmt(c['value'])}")
            if c["kind"] == "dominant_peak":
                peaks = doc["frequency"][c["path"][1]]["peaks"]
                if max(peaks, key=lambda p: p["amplitude"])["frequency_hz"] != actual:
                    raise ValueError("a stronger peak exists in the stored spectrum")
            verified.append({**c, "status": "verified"})
        except Exception as exc:
            blocked.append({**c, "status": "blocked", "reason": str(exc)[:200]})
    nxt = "claim_explainer" if blocked else "anomaly_assessment"
    emit(state["analysis_id"], "scientific_claim_checker", "route_decision", {"to": nxt, "verified": len(verified), "blocked": len(blocked)})
    return {"scientific_claims": claims, "verified_claims": verified, "blocked_claims": blocked}


@traced("claim_explainer")
def claim_explainer(state: RunState) -> dict:
    blocked = [{**b, "explanation": f"Not reported as a finding: {b['reason']}."} for b in state["blocked_claims"]]
    return {"blocked_claims": blocked}


# ------------------------------------------------------------------ anomalies, confidence, review
@traced("anomaly_assessment")
def anomaly_assessment(state: RunState) -> dict:
    ev = {e["id"]: e for e in state.get("combined_evidence", [])}
    findings: list[dict] = []
    for c in state.get("verified_claims", []):
        e = ev[c["evidence_ids"][0]]
        if e["quantity"] == "outlier_count":
            frac = e["value"] / max(state["signal_metadata"].get("n_samples") or 1, 1)
            findings.append({"type": "amplitude_outliers", "severity": "high" if frac > 0.01 else "low", "channel": e["channel"], "evidence_ids": [e["id"]],
                             "text": c["text"], "basis": "robust z-score rule (median/MAD), |z| > 4"})
        elif e["quantity"] == "rms_variation":
            findings.append({"type": "non_stationary_level", "severity": "medium", "channel": e["channel"], "evidence_ids": [e["id"]], "text": c["text"], "basis": "std/mean of RMS over 10 windows > 0.3"})
        elif e["quantity"] == "excess_kurtosis":
            findings.append({"type": "impulsive_content", "severity": "medium", "channel": e["channel"], "evidence_ids": [e["id"]], "text": c["text"], "basis": "excess kurtosis > 1"})
        elif e["quantity"] == "peak0_frequency_hz":
            findings.append({"type": "narrowband_component", "severity": "info", "channel": e["channel"], "evidence_ids": [e["id"]], "text": c["text"], "basis": "strongest peak at least 6x the median spectrum"})
    for q in state.get("quality", []):
        if q["code"] in ("possible_clipping", "non_finite"):
            findings.append({"type": "acquisition_artifact", "severity": "medium", "channel": None, "evidence_ids": [], "text": q["message"], "basis": "data-quality check"})
    docs = state.get("retrieved_documents", [])
    for f in findings:
        key = FINDING_TRIGGER.get(f["type"])
        f["reference_ids"] = [d["id"] for d in docs if key and key in d["matched"]]
    return {"anomaly_results": findings}


@traced("confidence_check")
def confidence_check(state: RunState) -> dict:
    score, reasons = 1.0, []
    warns = [q for q in state.get("quality", []) if q["severity"] == "warning"]
    if warns:
        score -= min(0.25, 0.05 * len(warns)); reasons.append(f"{len(warns)} data-quality warning(s)")
    n = state["signal_metadata"].get("n_samples") or 0
    if n < 1000:
        score -= 0.15; reasons.append(f"short recording ({n} samples)")
    total = len(state.get("verified_claims", [])) + len(state.get("blocked_claims", []))
    if state.get("blocked_claims"):
        score -= 0.4 * len(state["blocked_claims"]) / max(total, 1); reasons.append(f"{len(state['blocked_claims'])} claim(s) could not be verified")
    if state.get("conflicts"):
        score -= min(0.4, 0.2 * len(state["conflicts"])); reasons.append("evidence from different methods disagrees")
    failed = [d for d, s in state.get("specialist_summaries", {}).items() if s.get("error")]
    if failed:
        score -= 0.2 * len(failed); reasons.append(f"analysis branch failed: {', '.join(failed)}")
    score = round(max(0.0, min(1.0, score)), 2)
    needs_review = score < REVIEW_CONFIDENCE or bool(state.get("conflicts")) or bool(failed)
    emit(state["analysis_id"], "confidence_check", "route_decision", {"to": "human_review" if needs_review else "budget_gate_report", "score": score, "reasons": reasons})
    return {"confidence": {"score": score, "reasons": reasons, "needs_review": needs_review}}


@traced("human_review")
def human_review(state: RunState) -> dict:
    decision = interrupt({"reason": state["confidence"]["reasons"], "score": state["confidence"]["score"],
                          "conflicts": [c["message"] for c in state.get("conflicts", [])]})
    accepted = (decision or {}).get("decision") == "accept"
    emit(state["analysis_id"], "human_review", "log", {"decision": "accept" if accepted else "reject", "note": (decision or {}).get("note")})
    return {"escalation_status": "accepted" if accepted else "rejected"}


# ------------------------------------------------------------------ reports
class Narrative(BaseModel):
    summary: str = Field(max_length=900)
    interpretation: str = Field(max_length=900)


def _signal_line(state: RunState) -> str:
    m = state["signal_metadata"]
    parts = [f"{m.get('n_samples'):,} samples", f"{m.get('n_channels')} channel(s)"]
    if m.get("sample_rate_hz"):
        parts.insert(1, f"sampled at {_fmt(m['sample_rate_hz'])} Hz")
    if m.get("duration_s"):
        parts.append(f"{_fmt(m['duration_s'])} s long")
    return "The signal has " + ", ".join(parts) + "."


def _numbers(text: str) -> set[float]:
    return {float(x) for x in re.findall(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", text.replace(",", ""))}


def _numbers_grounded(narrative: str, state: RunState) -> bool:
    """Every number the model wrote must appear in the facts it was given (to display rounding)."""
    facts = " ".join([_signal_line(state), state["objective"]] + [e["text"] for e in state.get("combined_evidence", [])]
                     + [f["text"] for f in state.get("anomaly_results", [])] + [str(state["confidence"]["score"])])
    allowed = _numbers(facts)
    return all(any(abs(n - a) <= 0.005 * max(abs(a), 1e-9) + 1e-9 for a in allowed) for n in _numbers(narrative))


def _limitations(state: RunState) -> list[str]:
    lim = ["Findings describe this recording only; no forecasting method was applied.",
           "Spectral peak amplitudes are bin amplitudes and can be under-read by up to 1.4 dB for tones between FFT bins."]
    meta = state["signal_metadata"]
    if not meta.get("sample_rate_hz"):
        lim.append("No sampling rate was available, so frequency-domain analysis was not performed.")
    if (meta.get("n_samples") or 0) < 1000:
        lim.append("The recording is short, so spectral and statistical estimates are coarse.")
    lim += [q["message"] for q in state.get("quality", []) if q["severity"] == "warning"]
    lim += [f"Branch '{d}' failed: {s['error']}" for d, s in state.get("specialist_summaries", {}).items() if s.get("error")]
    lim.append("Background notes are project-written summaries of the cited texts, not quotations; check the original source before relying on them."
               if state.get("retrieved_documents") else "No reference notes matched this analysis, so no citations are given.")
    return lim


def _build_report(state: RunState, narrative: Narrative | None) -> dict:
    ev = state.get("combined_evidence", [])
    findings = state.get("anomaly_results", [])
    docs = state.get("retrieved_documents", [])
    refs = {d["id"]: f"R{i + 1}" for i, d in enumerate(docs)}
    ops = sorted({o for s in state.get("specialist_summaries", {}).values() for o in s.get("operations", [])})
    key_ev = [e for e in ev if e["quantity"] in ("rms", "peak0_frequency_hz", "periodicity_hz", "outlier_count", "rms_variation")]
    template_summary = " ".join([_signal_line(state)] + [e["text"] for e in key_ev[:6]])
    if state.get("escalation_status") == "rejected":
        template_summary += " A human reviewer rejected these results."
    sections = [
        {"title": "Summary", "body": narrative.summary if narrative else template_summary, "provenance": "llm" if narrative else "algorithmic", "evidence_ids": [e["id"] for e in key_ev[:6]]},
        {"title": "Signal characteristics", "body": _signal_line(state), "provenance": "measured", "evidence_ids": []},
        {"title": "Processing methods", "body": ("Operations run: " + ", ".join(ops) + ". ") + f"Selected by {'a language model, validated against the allowed list' if state.get('router_used') == 'llm' else 'fixed compatibility rules'}. "
         + f"Rationale: {state.get('router_rationale', '')}", "provenance": "algorithmic", "evidence_ids": []},
        {"title": "Findings", "body": "\n".join(f"- {f['text']} ({f['severity']}; {f['basis']})" + _cite(f.get("reference_ids", []), refs) for f in findings) or "No unusual patterns were flagged by the checks that ran.",
         "provenance": "algorithmic", "evidence_ids": [i for f in findings for i in f["evidence_ids"]]},
    ]
    if narrative:
        sections.append({"title": "Interpretation", "body": narrative.interpretation, "provenance": "llm", "evidence_ids": []})
    conf = state["confidence"]
    if docs:
        sections.append({"title": "Background", "body": "\n".join(f"[{refs[d['id']]}] {d['title']}: {d['text']}" for d in docs),
                         "provenance": "reference", "evidence_ids": []})
    sections.append({"title": "Confidence", "body": f"Confidence {conf['score']:.2f} out of 1." + (" Reduced by: " + "; ".join(conf["reasons"]) + "." if conf["reasons"] else " No reducing factors were found."),
                     "provenance": "algorithmic", "evidence_ids": []})
    sections.append({"title": "Assumptions", "body": "Time columns are in seconds. Amplitudes are in the file's own units (WAV files are normalised to full scale). Missing values were interpolated only when noted in the limitations.", "provenance": "assumption", "evidence_ids": []})
    return {
        "title": f"Analysis of {state['signal_ref']['storage_key'].split('/')[-1]}", "analysis_id": state["analysis_id"], "objective": state["objective"],
        "generated_with": "llm" if narrative else "template", "execution": "complete", "sections": sections, "measurements": ev, "findings": findings,
        "claims": {"verified": len(state.get("verified_claims", [])), "blocked": [{"text": b["text"], "reason": b["reason"]} for b in state.get("blocked_claims", [])]},
        "conflicts": state.get("conflicts", []), "confidence": conf, "human_review": state.get("escalation_status"), "limitations": _limitations(state),
        "unavailable_ai": state.get("unavailable_ai", []),
        "references": [{"ref": refs[d["id"]], "id": d["id"], "title": d["title"], "source": d["source"], "matched": d["matched"]} for d in docs],
        "provenance": state.get("processing_provenance", []), "timings_ms": {k: round(v, 1) for k, v in state.get("node_timings", {}).items()},
    }


def _cite(ids: list[str], refs: dict[str, str]) -> str:
    return f" [{', '.join(refs[i] for i in ids if i in refs)}]" if any(i in refs for i in ids) else ""


def _save_report(analysis_id: str, content: dict) -> str:
    rid = _new_id()
    with SessionLocal() as db:
        db.add(models.Report(id=rid, analysis_id=analysis_id, generation=content["generated_with"], content_json=content))
        db.commit()
    return rid


@traced("budget_gate_report")
def budget_gate_report(state: RunState) -> dict:
    st = get_llm_manager().state()
    emit(state["analysis_id"], "budget_gate_report", "route_decision", {"to": "llm_report" if st == "ready" else "template_report", "reason": "language model available" if st == "ready" else f"language model {st}"})
    out: dict = {"use_llm_report": st == "ready"}
    if st != "ready":
        out["unavailable_ai"] = [f"The report was written from a template because the language model was {st}."]
    return out


@traced("llm_report")
def llm_report(state: RunState) -> dict:
    facts = "\n".join([_signal_line(state)] + [f"{e['id']}: {e['text']}" for e in state.get("combined_evidence", [])[:30]]
                      + [f"Finding ({f['severity']}): {f['text']}" for f in state.get("anomaly_results", [])])
    user = f"Objective: {state['objective']}\nConfidence: {state['confidence']['score']} ({'; '.join(state['confidence']['reasons']) or 'no reducing factors'})\nFacts:\n{facts}"
    system = ("You write the narrative of a signal-analysis report from the facts given. Rules: use only the facts provided; never introduce a number "
              "that is not in the facts; do not predict future events; do not call one component a harmonic of another unless the facts state their frequency ratio, and do not name physical causes (bearings, gears, faults) that the facts do not mention; state measurements plainly and hedge interpretations ('suggests', 'is consistent with'); "
              "mention uncertainty when confidence is below 0.7. 'summary' is 2-4 sentences. 'interpretation' explains what the findings could mean for the objective.")
    try:
        narrative = get_llm_manager().invoke_structured(Narrative, system, user, purpose="llm_report", analysis_id=state["analysis_id"], max_tokens=1100)
        if not _numbers_grounded(narrative.summary + " " + narrative.interpretation, state):
            raise LLMUnavailable("ungrounded", "the model wrote a number that is not in the evidence")
        content = _build_report(state, narrative)
        extra: list[str] = []
    except LLMUnavailable as exc:
        extra = [f"The report was written from a template: language model {exc.reason}."]
        content = _build_report({**state, "unavailable_ai": [*state.get("unavailable_ai", []), *extra]}, None)
    return {"report": content, "unavailable_ai": extra, "execution_status": "report_ready"}


@traced("template_report")
def template_report(state: RunState) -> dict:
    return {"report": _build_report(state, None), "execution_status": "report_ready"}


@traced("acquisition_report")
def acquisition_report(state: RunState) -> dict:
    issues = state.get("quality", [])
    content = {
        "title": "Acquisition report", "analysis_id": state["analysis_id"], "objective": state["objective"], "generated_with": "template", "execution": "acquisition_only",
        "sections": [{"title": "Why the analysis stopped", "body": "The signal did not pass the data-quality gate, so no scientific processing was run.", "provenance": "algorithmic", "evidence_ids": []},
                     {"title": "Data-quality findings", "body": "\n".join(f"- [{q['severity']}] {q['message']}" for q in issues) or "No details were recorded.", "provenance": "measured", "evidence_ids": []}],
        "measurements": [], "findings": [], "claims": {"verified": 0, "blocked": []}, "conflicts": [], "confidence": {"score": 0.0, "reasons": ["blocking data-quality error"], "needs_review": False},
        "limitations": ["No measurements were produced."], "unavailable_ai": [], "references": [], "provenance": [], "timings_ms": {},
    }
    return {"report": content, "execution_status": "acquisition_only"}


@traced("feedback_capture")
def feedback_capture(state: RunState) -> dict:
    content = {**state["report"], "timings_ms": {k: round(v, 1) for k, v in state.get("node_timings", {}).items()}, "unavailable_ai": state.get("unavailable_ai", [])}
    rid = _save_report(state["analysis_id"], content)
    with SessionLocal() as db:
        a = db.get(models.Analysis, state["analysis_id"])
        a.status, a.completed_at = "completed", datetime.now(UTC)
        db.commit()
    emit(state["analysis_id"], "feedback_capture", "log", {"report_id": rid, "message": "Run recorded; feedback can be added from the Reports page."})
    return {"execution_status": "completed"}
