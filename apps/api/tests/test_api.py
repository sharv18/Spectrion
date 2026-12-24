import io

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    from app.main import app
    with TestClient(app) as c:
        yield c


def test_health_reports_real_feature_state(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["features"]["upload"] is True
    assert h["features"]["dsp_engine"] is True and h["features"]["workflow"] is True and h["features"]["llm"] is False and h["llm_state"] == "unconfigured"


def test_upload_list_delete(client):
    r = client.post("/api/datasets", files={"file": ("tone.csv", io.BytesIO(b"t,x\n0,1\n"))})
    assert r.status_code == 201
    d = r.json()
    # a single row cannot define a time axis: stored, flagged invalid, and nothing is invented
    assert d["status"] == "invalid" and d["metadata"] is None and d["quality"][0]["severity"] == "error"
    assert len(client.get("/api/datasets").json()) == 1
    assert client.delete(f"/api/datasets/{d['id']}").status_code == 204
    assert client.get("/api/datasets").json() == []


def test_upload_rejects_bad_type_empty_and_oversize(client):
    assert client.post("/api/datasets", files={"file": ("a.exe", io.BytesIO(b"x"))}).status_code == 415
    assert client.post("/api/datasets", files={"file": ("a.csv", io.BytesIO(b""))}).status_code == 422
    assert client.post("/api/datasets", files={"file": ("a.csv", io.BytesIO(b"x" * (2 * 1024 * 1024)))}).status_code == 413


def test_analysis_refused_for_invalid_dataset(client):
    d = client.post("/api/datasets", files={"file": ("a.csv", io.BytesIO(b"1\n2\n"))}).json()
    assert d["status"] == "invalid"
    assert client.post("/api/analyses", json={"dataset_id": d["id"], "objective": "find tones"}).status_code == 409
    assert client.post("/api/analyses", json={"dataset_id": "nope", "objective": "find tones"}).status_code == 404


def test_topology_edges_reference_nodes(client):
    t = client.get("/api/workflow/topology").json()
    ids = {n["id"] for n in t["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in t["edges"])


def test_upload_profiles_and_previews(client):
    import numpy as np
    t = np.arange(2000) / 500.0
    body = "time,x\n" + "\n".join(f"{a},{np.sin(2 * np.pi * 25 * a)}" for a in t)
    d = client.post("/api/datasets", files={"file": ("tone.csv", io.BytesIO(body.encode()))}).json()
    assert d["status"] == "validated" and d["metadata"]["sample_rate_hz"] == pytest.approx(500.0)
    assert d["metadata"]["n_samples"] == 2000 and d["profile"]["channels"][0]["rms"] == pytest.approx(0.7071, abs=1e-2)
    assert {o["id"]: o["available"] for o in d["operations"]}["spectrogram"] is True
    pv = client.get(f"/api/datasets/{d['id']}/preview?max_points=500").json()
    assert pv["decimated"] and len(pv["x"]) <= 500 and pv["x_label"] == "Time (s)"


def test_patch_sample_rate_enables_frequency_ops(client):
    d = client.post("/api/datasets", files={"file": ("raw.txt", io.BytesIO(b"\n".join(str(i % 7).encode() for i in range(600))))}).json()
    assert d["metadata"]["sample_rate_hz"] is None
    assert {o["id"]: o["available"] for o in d["operations"]}["spectrum"] is False
    d2 = client.patch(f"/api/datasets/{d['id']}", json={"sample_rate_hz": 100}).json()
    assert d2["metadata"]["sample_rate_hz"] == 100 and {o["id"]: o["available"] for o in d2["operations"]}["spectrum"] is True


def test_invalid_file_is_stored_but_flagged(client):
    d = client.post("/api/datasets", files={"file": ("bad.wav", io.BytesIO(b"junk"))}).json()
    assert d["status"] == "invalid" and d["quality"][0]["severity"] == "error"
    assert client.get(f"/api/datasets/{d['id']}/preview").status_code == 409


def test_demos_are_measured_and_never_stored(client):
    assert [d["id"] for d in client.get("/api/demos").json()] == ["two-tones", "sudden-spikes"]
    tones = client.get("/api/demos/two-tones").json()
    peaks = sorted(round(p["frequency_hz"]) for p in tones["results"]["frequency"]["frequency"][0]["peaks"][:2])
    assert peaks == [50, 180]
    spikes = client.get("/api/demos/sudden-spikes").json()
    assert spikes["results"]["statistical"]["statistical"][0]["outlier_count"] == 3
    assert client.get("/api/demos/nope").status_code == 404
    assert client.get("/api/datasets").json() == [] and client.get("/api/analyses").json() == []
