"""Runs analyses in background threads so API requests never wait on a workflow."""
import logging
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from sqlalchemy import select

from app.config import get_settings
from app.db import models
from app.db.session import SessionLocal
from app.graph.build import build_graph
from app.graph.nodes import emit

log = logging.getLogger("signalsleuth.runner")
_pool: ThreadPoolExecutor | None = None
_graph = None
_conn: sqlite3.Connection | None = None
_lock = threading.Lock()


def _get_pool() -> ThreadPoolExecutor:
    global _pool
    with _lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="analysis")
        return _pool


def get_graph():
    global _graph, _conn
    if _graph is None:
        path = Path(get_settings().storage_dir).parent / "checkpoints.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(path, check_same_thread=False)
        _graph = build_graph(SqliteSaver(_conn))
    return _graph


def _set_status(analysis_id: str, status: str) -> None:
    with SessionLocal() as db:
        a = db.get(models.Analysis, analysis_id)
        if a:
            a.status = status
            if status in ("completed", "failed"):
                a.completed_at = datetime.now(UTC)
            db.commit()


def _execute(analysis_id: str, graph_input) -> None:
    config = {"configurable": {"thread_id": analysis_id}}
    try:
        _set_status(analysis_id, "running")
        result = get_graph().invoke(graph_input, config)
        if result.get("__interrupt__"):
            _set_status(analysis_id, "escalated")
            emit(analysis_id, "human_review", "log", {"message": "Waiting for a reviewer to accept or reject the results."})
        else:
            _set_status(analysis_id, "completed")
    except Exception as exc:
        log.exception("analysis %s failed", analysis_id)
        emit(analysis_id, "workflow", "node_failed", {"error": f"{type(exc).__name__}: {exc}"[:300]})
        _set_status(analysis_id, "failed")


def submit(analysis_id: str) -> None:
    _get_pool().submit(_execute, analysis_id, {"analysis_id": analysis_id})


def resume(analysis_id: str, decision: str, note: str | None) -> None:
    _get_pool().submit(_execute, analysis_id, Command(resume={"decision": decision, "note": note}))


def recover_interrupted() -> int:
    """After a restart, continue analyses that were mid-run from their last checkpoint (or restart them if none exists)."""
    with SessionLocal() as db:
        ids = list(db.scalars(select(models.Analysis.id).where(models.Analysis.status.in_(("queued", "running")))))
    for aid in ids:
        state = get_graph().get_state({"configurable": {"thread_id": aid}})
        emit(aid, "workflow", "log", {"message": "Resumed after a server restart"})
        _get_pool().submit(_execute, aid, None if state.next else {"analysis_id": aid})
    return len(ids)


def shutdown() -> None:
    global _pool, _graph, _conn
    with _lock:
        pool, conn, _pool, _graph, _conn = _pool, _conn, None, None, None
    if pool:
        pool.shutdown(wait=True, cancel_futures=True)  # let running analyses reach a checkpoint boundary
    if conn:
        conn.close()
