"""End-to-end workflow tests through the real API, background runner, LangGraph graph and DSP code (no network)."""
import io
import json
import re
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.db import models
from app.db.session import SessionLocal
from app.graph import nodes
from app.llm.manager import LLMUnavailable


@pytest.fixture()
def client():
    from app.main import app
    with TestClient(app) as c:
        yield c


def vib_csv(n=8000, fs=2000.0, spike=True) -> bytes:
    t = np.arange(n) / fs
    x = np.sin(2 * np.pi * 120 * t) + 0.4 * np.sin(2 * np.pi * 350 * t) + 0.2 * np.random.default_rng(0).normal(size=n)
    if spike:
        x[n // 3] += 6
    return ("time,accel\n" + "\n".join(f"{a:.6f},{b:.6f}" for a, b in zip(t, x))).encode()


def upload(client, body: bytes, name="sig.csv") -> dict:
    r = client.post("/api/datasets", files={"file": (name, io.BytesIO(body))})
    assert r.status_code == 201, r.text
    return r.json()


def run(client, dataset_id, objective="Find dominant tones and unusual events", **extra) -> str:
    r = client.post("/api/analyses", json={"dataset_id": dataset_id, "objective": objective, **extra})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def wait(client, aid, until=("completed", "failed", "escalated"), timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        a = client.get(f"/api/analyses/{aid}").json()
        if a["status"] in until:
            return a
        time.sleep(0.2)
    raise AssertionError(f"analysis stuck in {a['status']}")


def events(client, aid):
    return client.get(f"/api/analyses/{aid}/events").json()


def report_of(client, aid):
    return next(r for r in client.get("/api/reports").json() if r["analysis_id"] == aid)["content"]


def test_full_deterministic_run_without_llm(client):
    aid = run(client, upload(client, vib_csv())["id"])
    assert wait(client, aid)["status"] == "completed"
    ev = events(client, aid)
    done = [e["node"] for e in ev if e["type"] == "node_completed"]
    for n in ["signal_intake", "signal_profiler", "acquisition_quality_separator", "template_dsp_router", "time_domain_specialist",
              "frequency_domain_specialist", "statistical_specialist", "evidence_triangulator", "scientific_claim_checker",
              "anomaly_assessment", "confidence_check", "template_report", "feedback_capture"]:
        assert n in done, n
    assert "llm_dsp_router" not in done and "llm_report" not in done and not [e for e in ev if e["type"] == "llm_call"]
    assert all(e["payload"].get("duration_ms") is not None for e in ev if e["type"] == "node_completed")

    rep = report_of(client, aid)
    assert rep["generated_with"] == "template" and rep["execution"] == "complete"
    peaks = sorted(round(m["value"]) for m in rep["measurements"] if m["quantity"].endswith("_frequency_hz") and m["quantity"].startswith("peak"))
    assert peaks[:2] == [120, 350]
    assert any(f["type"] == "amplitude_outliers" for f in rep["findings"])
    assert rep["claims"]["verified"] >= 3 and rep["claims"]["blocked"] == []
    assert any("language model" in n for n in rep["unavailable_ai"])
    assert {s["provenance"] for s in rep["sections"]} <= {"measured", "algorithmic", "assumption", "llm", "reference"}


def test_report_cites_retrieved_notes_for_findings(client):
    aid = run(client, upload(client, vib_csv())["id"])
    wait(client, aid)
    rep = report_of(client, aid)
    refs = {r["ref"]: r for r in rep["references"]}
    assert refs and all(r["source"] and r["title"] for r in refs.values())
    outlier = next(f for f in rep["findings"] if f["type"] == "amplitude_outliers")
    assert "robust-outliers" in outlier["reference_ids"]
    body = next(s for s in rep["sections"] if s["title"] == "Findings")["body"]
    cited = set(re.findall(r"R\d+", body))
    assert cited and cited <= set(refs)  # only citations that exist
    bg = next(s for s in rep["sections"] if s["title"] == "Background")
    assert bg["provenance"] == "reference"
    assert client.get("/api/health").json()["features"]["rag"] is True
    ev = events(client, aid)
    assert any(e["node"] == "rag_knowledge_retriever" and e["payload"].get("documents") for e in ev if e["type"] == "log")


def test_branches_run_in_parallel_and_join(client):
    aid = run(client, upload(client, vib_csv())["id"])
    wait(client, aid)
    ev = events(client, aid)
    idx = {(e["node"], e["type"]): i for i, e in enumerate(ev)}
    specs = ["time_domain_specialist", "frequency_domain_specialist", "statistical_specialist"]
    started = max(idx[(s, "node_started")] for s in specs)
    finished = max(idx[(s, "node_completed")] for s in specs)
    assert started < finished  # every branch started before the last one finished
    assert idx[("evidence_triangulator", "node_started")] > finished  # join waits for all branches


def test_only_compatible_branches_are_dispatched(client):
    body = "\n".join(str(v) for v in np.random.default_rng(1).normal(size=800)).encode()
    d = upload(client, body, "nofs.txt")
    assert d["metadata"]["sample_rate_hz"] is None
    aid = run(client, d["id"])
    wait(client, aid)
    started = {e["node"] for e in events(client, aid) if e["type"] == "node_started"}
    assert "frequency_domain_specialist" not in started and "time_domain_specialist" in started
    assert any("No sampling rate" in lim for lim in report_of(client, aid)["limitations"])


def test_controlled_mode_runs_only_requested_operations(client):
    d = upload(client, vib_csv())
    aid = run(client, d["id"], mode="controlled", options={"operations": ["psd", "outliers"]})
    wait(client, aid)
    ev = events(client, aid)
    sel = next(e for e in ev if e["type"] == "tool_selected")["payload"]
    assert set(sel["operations"]) == {"psd", "outliers"} and set(sel["domains"]) == {"frequency", "statistical"}
    assert "time_domain_specialist" not in {e["node"] for e in ev if e["type"] == "node_started"}


def test_blocking_quality_error_ends_with_acquisition_report(client):
    d = upload(client, vib_csv(2000))
    with SessionLocal() as db:
        row = db.get(models.Dataset, d["id"])
        row.quality_json = [*row.quality_json, {"severity": "error", "code": "constant_signal", "message": "Channel is constant."}]
        db.commit()
    aid = run(client, d["id"])
    assert wait(client, aid)["status"] == "completed"
    ev = events(client, aid)
    assert "budget_gate_router" not in {e["node"] for e in ev} and "acquisition_report" in {e["node"] for e in ev}
    rep = report_of(client, aid)
    assert rep["execution"] == "acquisition_only" and rep["measurements"] == []


def test_low_confidence_escalates_then_resumes(client, monkeypatch):
    monkeypatch.setattr(nodes, "REVIEW_CONFIDENCE", 1.1)  # force every run to need a reviewer
    aid = run(client, upload(client, vib_csv(2000))["id"])
    assert wait(client, aid)["status"] == "escalated"
    assert "human_review" in {e["node"] for e in events(client, aid)}
    assert not [r for r in client.get("/api/reports").json() if r["analysis_id"] == aid]  # no report until a decision
    assert client.post(f"/api/analyses/{aid}/review", json={"decision": "reject", "note": "noisy"}).status_code == 200
    assert wait(client, aid, ("completed", "failed"))["status"] == "completed"
    rep = report_of(client, aid)
    assert rep["human_review"] == "rejected" and "rejected" in rep["sections"][0]["body"]
    assert client.post(f"/api/analyses/{aid}/review", json={"decision": "accept"}).status_code == 409


def test_failed_branch_is_recorded_and_run_continues(client, monkeypatch):
    def boom(sig, ops):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(nodes, "frequency_domain_specialist", nodes.traced("frequency_domain_specialist")(nodes._specialist("frequency", boom)))
    from app.graph import build
    monkeypatch.setattr(build.n, "frequency_domain_specialist", nodes.frequency_domain_specialist)
    from app.graph import runner
    monkeypatch.setattr(runner, "_graph", None)
    aid = run(client, upload(client, vib_csv(3000))["id"])
    a = wait(client, aid)
    ev = events(client, aid)
    assert any(e["node"] == "frequency_domain_specialist" and e["type"] == "node_failed" and e["payload"]["recovered"] for e in ev)
    assert a["status"] == "escalated"  # a failed branch lowers confidence and always asks for review


# ----------------------------------------------------------------------- LLM paths with a fake manager
class FakeManager:
    def __init__(self, router_ops=("spectrum", "bogus"), narrative="The signal shows tones at 120 Hz and 350 Hz.", fail_report=False):
        self.router_ops, self.narrative, self.fail_report, self.calls = router_ops, narrative, fail_report, []

    def state(self):
        return "ready"

    def invoke_structured(self, schema, system, user, *, purpose, **kw):
        self.calls.append((purpose, user))
        if purpose == "llm_report" and self.fail_report:
            raise LLMUnavailable("rate_limited")
        if purpose == "llm_dsp_router":
            return schema(operations=list(self.router_ops), rationale="Tones need a spectrum.")
        return schema(summary=self.narrative, interpretation="Consistent with two sinusoidal components.")


def test_llm_router_is_validated_and_report_uses_llm(client, monkeypatch):
    fm = FakeManager()
    monkeypatch.setattr(nodes, "get_llm_manager", lambda: fm)
    aid = run(client, upload(client, vib_csv())["id"])
    wait(client, aid)
    ev = events(client, aid)
    sel = next(e for e in ev if e["type"] == "tool_selected")["payload"]
    assert sel["operations"] == ["waveform_stats", "spectrum"]  # invented id dropped, baseline added
    assert [c[0] for c in fm.calls] == ["llm_dsp_router", "llm_report"]  # exactly two model calls
    assert "signal_samples" not in fm.calls[0][1] and len(fm.calls[0][1]) < 1500  # compact summary, no arrays
    rep = report_of(client, aid)
    assert rep["generated_with"] == "llm" and rep["sections"][0]["provenance"] == "llm"


def test_ungrounded_numbers_from_the_model_are_rejected(client, monkeypatch):
    monkeypatch.setattr(nodes, "get_llm_manager", lambda: FakeManager(narrative="The dominant tone is at 777 Hz."))
    aid = run(client, upload(client, vib_csv())["id"])
    wait(client, aid)
    rep = report_of(client, aid)
    assert rep["generated_with"] == "template" and "777" not in json.dumps(rep["sections"])
    assert any("ungrounded" in n for n in rep["unavailable_ai"])


def test_small_ungrounded_integers_are_also_rejected(client, monkeypatch):
    monkeypatch.setattr(nodes, "get_llm_manager", lambda: FakeManager(narrative="The signal shows 7 distinct tones."))
    aid = run(client, upload(client, vib_csv())["id"])
    wait(client, aid)
    assert report_of(client, aid)["generated_with"] == "template"


def test_model_failure_during_report_falls_back(client, monkeypatch):
    monkeypatch.setattr(nodes, "get_llm_manager", lambda: FakeManager(fail_report=True))
    aid = run(client, upload(client, vib_csv())["id"])
    assert wait(client, aid)["status"] == "completed"
    assert report_of(client, aid)["generated_with"] == "template"


def test_claim_checker_blocks_values_that_do_not_match_stored_results(client):
    from app.storage.local import get_storage
    aid = run(client, upload(client, vib_csv(3000))["id"])
    wait(client, aid)
    key = f"analyses/{aid}/frequency.json"
    doc = json.loads(get_storage().read_bytes(key))
    ev = [{"id": "E1", "channel": "accel", "quantity": "peak0_frequency_hz", "value": doc["frequency"][0]["peaks"][0]["frequency_hz"] + 5.0,
           "path": ["frequency", 0, "peaks", 0, "frequency_hz"], "text": "x", "domain": "frequency", "unit": "Hz"}]
    out = nodes.scientific_claim_checker({"analysis_id": aid, "combined_evidence": ev, "results_refs": {"frequency": key}})
    assert out["verified_claims"] == [] and len(out["blocked_claims"]) == 1 and "differs" in out["blocked_claims"][0]["reason"]


def test_event_stream_replays_and_ends_with_status(client):
    aid = run(client, upload(client, vib_csv(3000))["id"])
    wait(client, aid)
    with client.stream("GET", f"/api/analyses/{aid}/events/stream") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        text = "".join(r.iter_text())
    ids = [int(x) for x in re.findall(r"^id: (\d+)$", text, re.MULTILINE)]
    assert ids == sorted(ids) and len(ids) == len(events(client, aid))
    assert 'event: end\ndata: {"status": "completed"}' in text
    # reconnecting after the last event delivers nothing new
    with client.stream("GET", f"/api/analyses/{aid}/events/stream", headers={"Last-Event-ID": str(ids[-1])}) as r:
        again = "".join(r.iter_text())
    assert "event: workflow" not in again and "event: end" in again
    with client.stream("GET", "/api/analyses/nope/events/stream") as r:
        assert '"missing"' in "".join(r.iter_text())


def test_results_endpoint_returns_only_what_ran(client):
    aid = run(client, upload(client, vib_csv())["id"], mode="controlled", options={"operations": ["psd"]})
    wait(client, aid)
    res = client.get(f"/api/analyses/{aid}/results").json()
    assert set(res) == {"frequency"}
    f = res["frequency"]["frequency"][0]
    assert f["psd"] and f["spectrum"] is None and len(f["psd"]["x"]) <= 2000
    assert client.get("/api/analyses/nope/results").status_code == 404


def test_markdown_export_and_feedback_roundtrip(client):
    aid = run(client, upload(client, vib_csv())["id"])
    wait(client, aid)
    rid = next(r for r in client.get("/api/reports").json() if r["analysis_id"] == aid)["id"]
    r = client.get(f"/api/reports/{rid}/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    md = r.text
    for part in ("## Measured values", "## Limitations", "## References", "Source: retrieved reference", "Harris"):
        assert part in md
    assert client.get("/api/reports/nope/export").status_code == 404
    assert client.get(f"/api/analyses/{aid}/feedback").json() == []
    assert client.post(f"/api/analyses/{aid}/feedback", json={"rating": 4, "comment": "clear"}).status_code == 201
    assert client.post(f"/api/analyses/{aid}/feedback", json={"rating": 9}).status_code == 422
    fb = client.get(f"/api/analyses/{aid}/feedback").json()
    assert len(fb) == 1 and fb[0]["rating"] == 4 and fb[0]["comment"] == "clear"


class FakeAsker:
    def __init__(self, answer="The strongest component is at 120 Hz.", answerable=True, fail=False):
        self.answer, self.answerable, self.fail, self.prompts = answer, answerable, fail, []

    def invoke_structured(self, schema, system, user, **kw):
        self.prompts.append(user)
        if self.fail:
            raise LLMUnavailable("daily_limit")
        return schema(answerable=self.answerable, answer=self.answer, points=[], evidence_ids=["E1", "made-up"])


def test_questions_are_answered_from_measurements_only(client, monkeypatch):
    from app.graph import qa
    aid = run(client, upload(client, vib_csv())["id"])
    wait(client, aid)

    def ask(fake, question="What is the strongest frequency?"):
        monkeypatch.setattr(qa, "get_llm_manager", lambda: fake)
        r = client.post(f"/api/analyses/{aid}/ask", json={"question": question})
        assert r.status_code == 200, r.text
        return r.json(), fake

    good, fake = ask(FakeAsker())
    assert good["status"] == "answered" and len(good["evidence"]) == 1  # unknown evidence id dropped
    assert "equal time windows" in fake.prompts[0] and len(fake.prompts[0]) < 6000  # compact facts, no raw samples
    assert ask(FakeAsker(answer="It is at 777 Hz."))[0]["status"] == "withheld"
    assert ask(FakeAsker(answer="No peak at 500 Hz was measured.", answerable=False), "Is there a 500 Hz tone?")[0]["status"] == "not_measured"
    assert ask(FakeAsker(fail=True))[0]["status"] == "unavailable"
    assert client.post("/api/analyses/nope/ask", json={"question": "hello there"}).status_code == 404
    assert client.post(f"/api/analyses/{aid}/ask", json={"question": "a"}).status_code == 422
