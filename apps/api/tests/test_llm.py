"""LLM manager behaviour with a fake provider: nothing here touches the network."""
import pathlib
import re
import time

import groq
import httpx
import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel

from app.config import Settings


class Out(BaseModel):
    answer: str


def _settings(**kw) -> Settings:
    base = {"groq_api_key": "k", "groq_model": "m", "groq_rpm_safety_limit": 3, "groq_max_retries": 2, "groq_max_queue_wait": 1.0, "groq_tpm_safety_limit": 0}
    return Settings(**{**base, **kw})


def _result(text="ok", total=50):
    raw = AIMessage(content="", usage_metadata={"input_tokens": total - 10, "output_tokens": 10, "total_tokens": total})
    return {"raw": raw, "parsed": Out(answer=text), "parsing_error": None}


def _status_error(cls, code, headers=None):
    req = httpx.Request("POST", "http://x")
    return cls("boom", response=httpx.Response(code, headers=headers or {}, request=req), body=None)


@pytest.fixture()
def mgr():
    import app.llm.manager as m
    return m


def fake(m, manager, outcomes):
    calls = []
    def factory(schema, max_tokens):
        def call(messages):
            calls.append(messages)
            o = outcomes.pop(0) if len(outcomes) > 1 else outcomes[0]
            if isinstance(o, Exception):
                raise o
            return o
        return call
    manager._structured_factory = factory
    return calls


def test_unconfigured_is_unavailable(mgr):
    m = mgr.LLMManager(_settings(groq_api_key=""))
    assert m.state() == "unconfigured" and not m.available()
    with pytest.raises(mgr.LLMUnavailable):
        m.invoke_structured(Out, "s", "u", purpose="t")


def test_success_records_usage_and_caches(mgr):
    m = mgr.LLMManager(_settings())
    calls = fake(mgr, m, [_result("hello", 60)])
    assert m.invoke_structured(Out, "s", "u", purpose="p").answer == "hello"
    assert m.invoke_structured(Out, "s", "u", purpose="p").answer == "hello"  # served from cache
    assert len(calls) == 1 and m.counters["cache_hits"] == 1
    summ = m.usage_summary()
    assert summ["requests"] == 1 and summ["cache_hits"] == 1 and summ["total_tokens"] == 60


def test_rpm_limit_blocks_after_budget(mgr):
    m = mgr.LLMManager(_settings(groq_rpm_safety_limit=2, groq_max_queue_wait=0.2))
    fake(mgr, m, [_result()])
    for i in range(2):
        m.invoke_structured(Out, "s", f"u{i}", purpose="p")
    assert m.state() == "rate_limited"
    with pytest.raises(mgr.LLMUnavailable) as e:
        m.invoke_structured(Out, "s", "u-new", purpose="p")
    assert e.value.reason == "rate_limited"


def test_limiter_waits_for_room_then_proceeds(mgr):
    m = mgr.LLMManager(_settings(groq_rpm_safety_limit=1, groq_max_queue_wait=5))
    m._rpm.span = 0.6  # shorten the window so the test is quick
    fake(mgr, m, [_result()])
    m.invoke_structured(Out, "s", "a", purpose="p")
    t = time.monotonic()
    m.invoke_structured(Out, "s", "b", purpose="p")
    assert time.monotonic() - t >= 0.4  # second call was held back, not rejected


def test_retries_429_honouring_retry_after(mgr):
    m = mgr.LLMManager(_settings(groq_rpm_safety_limit=10))
    calls = fake(mgr, m, [_status_error(groq.RateLimitError, 429, {"retry-after": "0.3"}), _result("late")])
    t = time.monotonic()
    assert m.invoke_structured(Out, "s", "u", purpose="p").answer == "late"
    assert len(calls) == 2 and time.monotonic() - t >= 0.3 and m.counters["rate_limited"] == 1


def test_long_retry_after_falls_back_instead_of_stalling(mgr):
    m = mgr.LLMManager(_settings(groq_rpm_safety_limit=10, groq_max_queue_wait=1))
    fake(mgr, m, [_status_error(groq.RateLimitError, 429, {"retry-after": "600"})])
    with pytest.raises(mgr.LLMUnavailable) as e:
        m.invoke_structured(Out, "s", "u", purpose="p")
    assert e.value.reason == "rate_limited"


def test_auth_error_is_not_retried_and_opens_breaker(mgr):
    m = mgr.LLMManager(_settings(groq_rpm_safety_limit=10))
    calls = fake(mgr, m, [_status_error(groq.AuthenticationError, 401)])
    with pytest.raises(mgr.LLMUnavailable) as e:
        m.invoke_structured(Out, "s", "u", purpose="p")
    assert e.value.reason == "auth" and len(calls) == 1 and m.state() == "cooling_down"


def test_invalid_request_is_not_retried(mgr):
    m = mgr.LLMManager(_settings(groq_rpm_safety_limit=10))
    calls = fake(mgr, m, [_status_error(groq.BadRequestError, 400)])
    with pytest.raises(mgr.LLMUnavailable):
        m.invoke_structured(Out, "s", "u", purpose="p")
    assert len(calls) == 1


def test_repeated_server_errors_open_the_breaker(mgr, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    m = mgr.LLMManager(_settings(groq_rpm_safety_limit=50, groq_max_retries=1))
    calls = fake(mgr, m, [_status_error(groq.InternalServerError, 500)])
    for i in range(3):
        with pytest.raises(mgr.LLMUnavailable):
            m.invoke_structured(Out, "s", f"u{i}", purpose="p")
    assert m.state() == "cooling_down"
    n = len(calls)
    with pytest.raises(mgr.LLMUnavailable):
        m.invoke_structured(Out, "s", "again", purpose="p")
    assert len(calls) == n  # no provider call while the circuit is open


def test_daily_cap_blocks_requests(mgr):
    m = mgr.LLMManager(_settings(groq_rpm_safety_limit=50, groq_daily_request_limit=2))
    fake(mgr, m, [_result()])
    m.invoke_structured(Out, "s", "a", purpose="p"); m.invoke_structured(Out, "s", "b", purpose="p")
    assert m.state() == "daily_limit"


def test_token_limiter_estimates_and_corrects(mgr):
    m = mgr.LLMManager(_settings(groq_rpm_safety_limit=50, groq_tpm_safety_limit=2000, groq_max_completion_tokens=500, groq_max_queue_wait=0.2))
    fake(mgr, m, [_result(total=40)])
    m.invoke_structured(Out, "s", "short", purpose="p")
    assert m._tpm.used(time.monotonic()) == 40  # estimate replaced by the provider's real count
    with pytest.raises(mgr.LLMUnavailable):
        m.invoke_structured(Out, "s", "x" * 9000, purpose="p", max_tokens=500)  # alone exceeds the 2000 TPM guard


def test_only_the_manager_imports_groq():
    root = pathlib.Path(__file__).resolve().parent.parent / "app"
    offenders = [str(p.relative_to(root)) for p in root.rglob("*.py")
                 if p.name != "manager.py" and re.search(r"^\s*(import|from)\s+(groq|langchain_groq)\b", p.read_text(encoding="utf-8"), re.MULTILINE)]
    assert offenders == []


def test_question_answer_with_many_evidence_ids_is_trimmed_not_rejected():
    from app.graph.qa import _Answer

    out = _Answer.model_validate({"answerable": True, "answer": "A" * 1200, "points": [], "evidence_ids": [f"E{i}" for i in range(14)]})
    assert out.evidence_ids == [f"E{i}" for i in range(12)] and len(out.answer) == 1200


def test_number_guard_reads_scientific_notation():
    from app.graph.qa import _grounded

    facts = "sampled at 4.41e+04 Hz"
    assert _grounded("The sampling rate is 44,100 Hz.", facts)
    assert not _grounded("The sampling rate is 48,000 Hz.", facts)


def test_facts_are_given_to_the_model_in_readable_numbers():
    from app.graph.nodes import _fmt
    from app.graph.qa import _grounded, _readable

    assert _fmt(44100.0) == "44100" and _fmt(142.857) == "142.9"
    facts = _readable("sampled at 4.41e+04 Hz")
    assert facts == "sampled at 44100 Hz (44.1 kHz)" and _grounded("It was sampled at 44.1 kHz.", facts)


def test_facts_are_prerounded_and_an_invented_number_gets_one_retry(monkeypatch):
    from app.graph import qa

    assert qa._readable("below 344.5 Hz, 9782 samples, flatness 5.205e-05, 8.334 s") == "below 344 Hz, 9782 samples, flatness 5.205e-05, 8.33 s"
    replies = ["Power is below about 350 Hz.", "Power is below 344 Hz."]
    prompts = []

    class Fake:
        def invoke_structured(self, schema, system, user, **kwargs):
            prompts.append(user)
            return schema(answerable=True, answer=replies[len(prompts) - 1], points=[], evidence_ids=[])

    monkeypatch.setattr(qa, "get_llm_manager", lambda: Fake())
    monkeypatch.setattr(qa, "_facts", lambda *a: "90% of power is below 344.5 Hz.")
    out = qa.ask("none", {}, "Where is the energy?")
    assert out["status"] == "answered" and out["answer"] == replies[1] and "350" in prompts[1]
