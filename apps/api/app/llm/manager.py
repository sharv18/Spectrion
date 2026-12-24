"""The ONLY module that talks to Groq. Every request is rate limited, queued, retried, cached, tracked and
circuit-broken here; callers get a parsed Pydantic object or an LLMUnavailable they must handle with a deterministic fallback."""
from __future__ import annotations

import hashlib
import logging
import random
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

import groq
from pydantic import BaseModel
from sqlalchemy import func, select

from app.config import Settings, get_settings
from app.db import models
from app.db.session import SessionLocal

log = logging.getLogger("signalsleuth.llm")
T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(Exception):
    """The model cannot be used right now. `reason` is a short machine-readable code shown in the UI."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


@dataclass
class _Window:
    """Sliding 60 s window of (timestamp, cost) entries shared by the request and token limiters."""

    limit: int
    span: float = 60.0
    items: deque = field(default_factory=deque)

    def _prune(self, now: float) -> None:
        while self.items and now - self.items[0][0] >= self.span:
            self.items.popleft()

    def used(self, now: float) -> int:
        self._prune(now)
        return sum(c for _, c in self.items)

    def wait_for(self, cost: int, now: float) -> float:
        """Seconds until `cost` fits; 0 if it fits now; inf if it can never fit."""
        if self.limit <= 0:
            return 0.0
        if cost > self.limit:
            return float("inf")
        self._prune(now)
        total = sum(c for _, c in self.items)
        if total + cost <= self.limit:
            return 0.0
        for ts, c in self.items:  # drop the oldest entries until the request fits; wait for the last one dropped to expire
            total -= c
            if total + cost <= self.limit:
                return max(0.0, ts + self.span - now)
        return 0.0


class LLMManager:
    def __init__(self, settings: Settings | None = None):
        self.s = settings or get_settings()
        self._lock = threading.Lock()
        self._slots = threading.Semaphore(max(1, self.s.groq_max_concurrent_requests))
        self._rpm = _Window(self.s.groq_rpm_safety_limit)
        self._tpm = _Window(self.s.groq_tpm_safety_limit)
        self._cache: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._failures = 0
        self._open_until = 0.0
        self._open_reason = ""
        self._structured_factory = self._default_structured  # replaced in tests
        self.counters = {"requests": 0, "cache_hits": 0, "retries": 0, "rate_limited": 0, "errors": 0}

    # ------------------------------------------------------------------ status
    @property
    def configured(self) -> bool:
        return bool(self.s.groq_api_key and self.s.groq_model)

    def state(self) -> str:
        """ready | unconfigured | cooling_down | rate_limited | daily_limit"""
        if not self.configured:
            return "unconfigured"
        now = time.monotonic()
        if now < self._open_until:
            return "cooling_down"
        if self._daily_exhausted():
            return "daily_limit"
        with self._lock:
            rpm_full = self._rpm.wait_for(1, now) > self.s.groq_max_queue_wait
            tpm_full = self._tpm.limit > 0 and self._tpm.used(now) >= self._tpm.limit
        return "rate_limited" if rpm_full or tpm_full else "ready"

    def available(self) -> bool:
        return self.state() == "ready"

    def _daily_exhausted(self) -> bool:
        cap = self.s.groq_daily_request_limit
        if cap <= 0:
            return False
        since = datetime.now(UTC) - timedelta(hours=24)
        try:
            with SessionLocal() as db:
                n = db.scalar(select(func.count()).select_from(models.LlmUsage).where(
                    models.LlmUsage.ts >= since, models.LlmUsage.status.in_(("ok", "rate_limited", "error"))))
            return (n or 0) >= cap
        except Exception:
            return False

    # ------------------------------------------------------------------ public call
    def invoke_structured(self, schema: type[T], system: str, user: str, *, purpose: str, analysis_id: str | None = None,
                          max_tokens: int | None = None, cache: bool = True) -> T:
        if not self.configured:
            raise LLMUnavailable("unconfigured")
        state = self.state()
        if state != "ready":
            raise LLMUnavailable(state)
        max_tokens = min(max_tokens or self.s.groq_max_completion_tokens, self.s.groq_max_completion_tokens)
        key = hashlib.sha256("\x00".join([self.s.groq_model, system, user, schema.__name__, str(schema.model_json_schema()), str(max_tokens)]).encode()).hexdigest()
        if cache and (hit := self._cache_get(key)):
            self.counters["cache_hits"] += 1
            self._record(purpose, analysis_id, "cache_hit")
            return schema.model_validate_json(hit)

        est_tokens = (len(system) + len(user)) // 3 + max_tokens  # conservative pre-estimate; replaced by actual usage
        t_queue = time.monotonic()
        with self._slots:  # bounded concurrency; waiting threads form the queue
            self._reserve(est_tokens, t_queue)
            queue_wait = (time.monotonic() - t_queue) * 1000
            return self._call_with_retries(schema, system, user, purpose, analysis_id, max_tokens, est_tokens, queue_wait, key if cache else None)

    # ------------------------------------------------------------------ internals
    def _reserve(self, est_tokens: int, started: float) -> None:
        """Block until both limiters have room, or give up after groq_max_queue_wait so the caller can fall back."""
        while True:
            with self._lock:
                now = time.monotonic()
                w = max(self._rpm.wait_for(1, now), self._tpm.wait_for(est_tokens, now))
                if w == 0:
                    self._rpm.items.append((now, 1))
                    if self._tpm.limit > 0:
                        self._tpm.items.append((now, est_tokens))
                    return
            if w == float("inf") or (now - started) + w > self.s.groq_max_queue_wait:
                raise LLMUnavailable("rate_limited", "waiting for limiter room would exceed the queue wait limit")
            time.sleep(min(w, 1.0) + 0.01)

    def _call_with_retries(self, schema, system, user, purpose, analysis_id, max_tokens, est_tokens, queue_wait, cache_key) -> Any:
        attempt, t0 = 0, time.monotonic()
        while True:
            try:
                result = self._structured_factory(schema, max_tokens)([("system", system), ("human", user)])
                parsed, usage = self._unpack(result, schema)
                self._success(est_tokens, usage)
                dur = (time.monotonic() - t0) * 1000
                self._record(purpose, analysis_id, "ok", usage=usage, duration=dur, queue_wait=queue_wait, retries=attempt)
                if cache_key:
                    self._cache_put(cache_key, parsed.model_dump_json())
                self.counters["requests"] += 1
                return parsed
            except LLMUnavailable:
                raise
            except Exception as exc:  # classify provider errors
                kind, retry_after = self._classify(exc)
                self.counters["errors"] += 1
                if kind == "rate_limited":
                    self.counters["rate_limited"] += 1
                if kind in ("auth", "invalid"):
                    if kind == "auth":
                        self._trip("auth_failed", 3600)
                    self._record(purpose, analysis_id, "error", error=kind, duration=(time.monotonic() - t0) * 1000, queue_wait=queue_wait, retries=attempt)
                    raise LLMUnavailable(kind, str(exc)[:200]) from exc
                attempt += 1
                self.counters["retries"] += 1
                if attempt > self.s.groq_max_retries:
                    self._failure(kind)
                    self._record(purpose, analysis_id, "rate_limited" if kind == "rate_limited" else "error", error=kind,
                                 duration=(time.monotonic() - t0) * 1000, queue_wait=queue_wait, retries=attempt - 1)
                    raise LLMUnavailable(kind, str(exc)[:200]) from exc
                delay = retry_after if retry_after is not None else min(20.0, (2 ** (attempt - 1)) + random.uniform(0, 0.5))
                if delay > self.s.groq_max_queue_wait:  # server wants a long pause: do not hold the analysis hostage
                    self._failure(kind)
                    self._record(purpose, analysis_id, "rate_limited", error=kind, duration=(time.monotonic() - t0) * 1000, queue_wait=queue_wait, retries=attempt - 1)
                    raise LLMUnavailable("rate_limited", f"provider asked to wait {delay:.0f}s") from exc
                log.warning("LLM %s failed (%s), retry %d in %.1fs", purpose, kind, attempt, delay)
                time.sleep(delay)
                with self._lock:  # a retry is a new request against the provider quota
                    self._rpm.items.append((time.monotonic(), 1))

    @staticmethod
    def _classify(exc: Exception) -> tuple[str, float | None]:
        if isinstance(exc, groq.RateLimitError):
            ra = None
            try:
                ra = float(exc.response.headers.get("retry-after", ""))
            except (ValueError, AttributeError, TypeError):
                pass
            return "rate_limited", ra
        if isinstance(exc, groq.AuthenticationError | groq.PermissionDeniedError):
            return "auth", None
        if isinstance(exc, groq.BadRequestError | groq.UnprocessableEntityError | groq.NotFoundError):
            return "invalid", None
        if isinstance(exc, groq.APITimeoutError):
            return "timeout", None
        if isinstance(exc, groq.APIConnectionError):
            return "connection", None
        if isinstance(exc, groq.APIStatusError):
            return ("server" if exc.status_code >= 500 else "invalid"), None
        return "invalid", None  # parsing problems and other local errors are not retryable

    def _unpack(self, result: Any, schema: type[T]) -> tuple[T, dict]:
        raw, parsed = result.get("raw"), result.get("parsed")
        if parsed is None:
            raise ValueError(f"model output did not match {schema.__name__}: {result.get('parsing_error')}")
        meta = getattr(raw, "usage_metadata", None) or {}
        details = meta.get("input_token_details", {}) or {}
        return parsed, {"prompt": meta.get("input_tokens", 0), "completion": meta.get("output_tokens", 0),
                        "total": meta.get("total_tokens", 0), "cached": details.get("cache_read", 0)}

    def _success(self, est_tokens: int, usage: dict) -> None:
        with self._lock:
            self._failures = 0
            if self._tpm.limit > 0 and usage.get("total"):
                for i in range(len(self._tpm.items) - 1, -1, -1):  # swap our estimate for the real token count
                    if self._tpm.items[i][1] == est_tokens:
                        self._tpm.items[i] = (self._tpm.items[i][0], usage["total"])
                        break

    def _failure(self, kind: str) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= 3:
                self._trip(f"repeated_{kind}", 60, locked=True)

    def _trip(self, reason: str, seconds: float, locked: bool = False) -> None:
        if not locked:
            with self._lock:
                self._trip(reason, seconds, True)
            return
        self._open_until, self._open_reason = time.monotonic() + seconds, reason
        log.error("LLM circuit open for %.0fs (%s)", seconds, reason)

    def _cache_get(self, key: str) -> str | None:
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[0] < self.s.groq_cache_ttl:
                self._cache.move_to_end(key)
                return hit[1]
            self._cache.pop(key, None)
        return None

    def _cache_put(self, key: str, value: str) -> None:
        with self._lock:
            self._cache[key] = (time.monotonic(), value)
            while len(self._cache) > 256:
                self._cache.popitem(last=False)

    def _record(self, purpose: str, analysis_id: str | None, status: str, *, usage: dict | None = None, error: str | None = None,
                duration: float = 0, queue_wait: float = 0, retries: int = 0) -> None:
        u = usage or {}
        try:
            with SessionLocal() as db:
                db.add(models.LlmUsage(model=self.s.groq_model, purpose=purpose, analysis_id=analysis_id, status=status, error_code=error,
                                       prompt_tokens=u.get("prompt", 0), completion_tokens=u.get("completion", 0), total_tokens=u.get("total", 0),
                                       cached_tokens=u.get("cached", 0), duration_ms=duration, queue_wait_ms=queue_wait, retries=retries))
                if analysis_id:
                    db.add(models.WorkflowEvent(analysis_id=analysis_id, node=purpose, type="llm_call", payload_json={
                        "model": self.s.groq_model, "status": status, "total_tokens": u.get("total", 0), "prompt_tokens": u.get("prompt", 0),
                        "completion_tokens": u.get("completion", 0), "queue_wait_ms": round(queue_wait), "duration_ms": round(duration),
                        "retries": retries, **({"error": error} if error else {})}))
                db.commit()
        except Exception:
            log.exception("could not record LLM usage")

    def _default_structured(self, schema: type[BaseModel], max_tokens: int):
        from langchain_groq import ChatGroq  # the only place a Groq client is created

        llm = ChatGroq(model=self.s.groq_model, api_key=self.s.groq_api_key, max_tokens=max_tokens, temperature=0,
                       timeout=self.s.groq_request_timeout, max_retries=0, reasoning_effort="low")
        return llm.with_structured_output(schema, method="json_schema", include_raw=True).invoke

    # ------------------------------------------------------------------ reporting
    def usage_summary(self) -> dict:
        since = datetime.now(UTC) - timedelta(hours=24)
        with SessionLocal() as db:
            rows = db.execute(select(models.LlmUsage.status, func.count(), func.coalesce(func.sum(models.LlmUsage.total_tokens), 0),
                                     func.coalesce(func.sum(models.LlmUsage.cached_tokens), 0), func.coalesce(func.avg(models.LlmUsage.duration_ms), 0),
                                     func.coalesce(func.avg(models.LlmUsage.queue_wait_ms), 0), func.coalesce(func.sum(models.LlmUsage.retries), 0))
                              .where(models.LlmUsage.ts >= since).group_by(models.LlmUsage.status)).all()
        by = {r[0]: r for r in rows}
        sent = sum(by[k][1] for k in ("ok", "rate_limited", "error") if k in by)
        ok = by.get("ok")
        return {
            "model": self.s.groq_model or None, "state": self.state(), "window_hours": 24,
            "requests": sent, "cache_hits": by["cache_hit"][1] if "cache_hit" in by else 0,
            "rate_limited": by["rate_limited"][1] if "rate_limited" in by else 0, "errors": by["error"][1] if "error" in by else 0,
            "retries": int(sum(r[6] for r in rows)), "total_tokens": int(sum(r[2] for r in rows)), "cached_tokens": int(sum(r[3] for r in rows)),
            "avg_duration_ms": round(ok[4], 1) if ok else None, "avg_queue_wait_ms": round(ok[5], 1) if ok else None,
            "daily_limit": self.s.groq_daily_request_limit or None, "rpm_limit": self.s.groq_rpm_safety_limit,
        }


_manager: LLMManager | None = None
_mgr_lock = threading.Lock()


def get_llm_manager() -> LLMManager:
    global _manager
    with _mgr_lock:
        if _manager is None:
            _manager = LLMManager()
        return _manager


def reset_llm_manager() -> None:
    global _manager
    with _mgr_lock:
        _manager = None
