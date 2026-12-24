import re

from app.rag.store import load_docs, normalise_quantity, retrieve


def test_every_note_is_complete_and_cites_a_source():
    docs = load_docs()
    assert len(docs) >= 10
    for d in docs:
        assert d.title and d.body and d.triggers
        assert re.search(r"\(\d{4}\)", d.source), f"{d.id} needs a dated citation"


def test_retrieval_matches_only_what_was_measured():
    ids = {r["id"] for r in retrieve({"outlier_count"})}
    assert ids == {"robust-outliers"}
    assert retrieve({"nothing_measured"}) == []
    assert retrieve(set()) == []


def test_peak_rank_is_normalised_and_objective_breaks_ties():
    assert normalise_quantity("peak2_frequency_hz") == "peak_frequency_hz"
    got = retrieve({"peak_frequency_hz"}, "harmonics of a repeating source", k=1)
    assert got[0]["id"] == "harmonics"
