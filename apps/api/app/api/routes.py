import time
import uuid
from pathlib import PurePath

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import models
from app.db.session import SessionLocal, get_db
from app.demo import catalog
from app.dsp.insights import channel_insights
from app.dsp.signal import SignalLoadError, clear_signal_cache, ingest, load_cached, operation_availability, preview
from app.graph import qa, runner
from app.graph.topology import TOPOLOGY
from app.llm.manager import get_llm_manager
from app.rag.store import load_docs
from app.reports.markdown import report_to_markdown
from app.schemas.api import (
    AnalysisCreate,
    AnalysisOut,
    AskIn,
    AskOut,
    DatasetOut,
    DatasetPatch,
    DemoInfo,
    DemoOut,
    Features,
    FeedbackIn,
    FeedbackOut,
    HealthOut,
    LlmUsageOut,
    PreviewChannel,
    PreviewOut,
    QualityIssue,
    ReportOut,
    ReviewIn,
    SignalMetadata,
    WorkflowEventOut,
    WorkflowTopology,
)
from app.schemas.dsp import DspResult, SignalInsights, SignalProfile
from app.storage.local import get_storage

router = APIRouter()

# Formats the loaders in app/dsp/signal.py can read. Anything else is rejected at upload.
SUPPORTED_FORMATS = {"csv", "txt", "wav", "npy"}


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _dataset_out(d: models.Dataset) -> DatasetOut:
    meta = SignalMetadata(**d.metadata_json) if d.metadata_json else None
    quality = [QualityIssue(**q) for q in d.quality_json] if d.quality_json is not None else None
    return DatasetOut(
        id=d.id, name=d.name, filename=d.filename, format=d.format, size_bytes=d.size_bytes, status=d.status,
        metadata=meta, quality=quality, profile=SignalProfile(**d.profile_json) if d.profile_json else None,
        operations=operation_availability(meta, quality) if meta and quality is not None else None,
        created_at=d.created_at,
    )


def _apply_ingest(d: models.Dataset) -> None:
    result = ingest(get_storage().path_for(d.storage_key), d.format, d.user_sample_rate)
    d.status = result.status
    d.metadata_json = result.metadata.model_dump() if result.metadata else None
    d.profile_json = result.profile.model_dump() if result.profile else None
    d.quality_json = [q.model_dump() for q in result.quality]


def _analysis_out(a: models.Analysis) -> AnalysisOut:
    return AnalysisOut(id=a.id, dataset_id=a.dataset_id, objective=a.objective, mode=a.mode, status=a.status,
                       created_at=a.created_at, completed_at=a.completed_at)


@router.get("/health", response_model=HealthOut, tags=["system"])
def health(db: Session = Depends(get_db)) -> HealthOut:
    s = get_settings()
    try:
        db.execute(text("SELECT 1")); db_ok = True
    except Exception:
        db_ok = False
    try:
        get_storage(); storage_ok = True
    except Exception:
        storage_ok = False
    return HealthOut(
        status="ok" if db_ok and storage_ok else "degraded", version=s.app_version, database=db_ok, storage=storage_ok,
        llm_configured=bool(s.groq_api_key and s.groq_model), llm_state=get_llm_manager().state(),
        # Flipped to true only when the corresponding phase ships and is verified.
        features=Features(upload=True, dsp_engine=True, workflow=True, llm=get_llm_manager().available(), rag=bool(load_docs())),
    )


@router.get("/workflow/topology", response_model=WorkflowTopology, tags=["workflow"])
def workflow_topology() -> WorkflowTopology:
    return TOPOLOGY


@router.get("/datasets", response_model=list[DatasetOut], tags=["datasets"])
def list_datasets(db: Session = Depends(get_db)) -> list[DatasetOut]:
    rows = db.scalars(select(models.Dataset).order_by(models.Dataset.created_at.desc())).all()
    return [_dataset_out(d) for d in rows]


@router.post("/datasets", response_model=DatasetOut, status_code=201, tags=["datasets"])
def upload_dataset(file: UploadFile, sample_rate_hz: float | None = Form(None, gt=0, le=1e12), db: Session = Depends(get_db)) -> DatasetOut:
    s = get_settings()
    filename = PurePath(file.filename or "").name
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in SUPPORTED_FORMATS:
        raise HTTPException(415, f"Unsupported file type '.{ext}'. Supported: {', '.join(sorted(SUPPORTED_FORMATS))}.")
    ds_id = _new_id()
    key = f"datasets/{ds_id}/{ds_id}.{ext}"
    try:
        size = get_storage().write_stream(key, file.file, s.max_upload_mb * 1024 * 1024)
    except OverflowError:
        raise HTTPException(413, f"File exceeds the {s.max_upload_mb} MB upload limit.")
    if size == 0:
        get_storage().delete(key)
        raise HTTPException(422, "The file is empty.")
    d = models.Dataset(id=ds_id, name=filename.rsplit(".", 1)[0], filename=filename, format=ext, size_bytes=size, storage_key=key,
                       user_sample_rate=sample_rate_hz)
    _apply_ingest(d)
    db.add(d); db.commit()
    return _dataset_out(d)


@router.get("/datasets/{dataset_id}", response_model=DatasetOut, tags=["datasets"])
def get_dataset(dataset_id: str, db: Session = Depends(get_db)) -> DatasetOut:
    d = db.get(models.Dataset, dataset_id)
    if not d:
        raise HTTPException(404, "Dataset not found.")
    return _dataset_out(d)


@router.patch("/datasets/{dataset_id}", response_model=DatasetOut, tags=["datasets"])
def set_sample_rate(dataset_id: str, body: DatasetPatch, db: Session = Depends(get_db)) -> DatasetOut:
    """Provide the sampling rate for files that carry none, then re-profile."""
    d = db.get(models.Dataset, dataset_id)
    if not d:
        raise HTTPException(404, "Dataset not found.")
    d.user_sample_rate = body.sample_rate_hz
    _apply_ingest(d)
    db.commit()
    clear_signal_cache()
    return _dataset_out(d)


@router.get("/datasets/{dataset_id}/preview", response_model=PreviewOut, tags=["datasets"])
def dataset_preview(dataset_id: str, max_points: int = 2000, db: Session = Depends(get_db)) -> PreviewOut:
    d = db.get(models.Dataset, dataset_id)
    if not d:
        raise HTTPException(404, "Dataset not found.")
    if d.status != "validated":
        raise HTTPException(409, "This dataset is not valid, so it cannot be previewed.")
    path = get_storage().path_for(d.storage_key)
    try:
        sig = load_cached(path, d.format, d.user_sample_rate)
    except SignalLoadError as exc:
        raise HTTPException(422, str(exc))
    pv = preview(sig, max(100, min(max_points, 10000)))
    return PreviewOut(x=pv["x"].tolist(), x_label=pv["x_label"], decimated=pv["decimated"], n_samples=pv["n"],
                      channels=[PreviewChannel(name=n, y_min=lo.tolist(), y_max=hi.tolist()) for n, lo, hi in pv["channels"]])


@router.delete("/datasets/{dataset_id}", status_code=204, tags=["datasets"])
def delete_dataset(dataset_id: str, db: Session = Depends(get_db)) -> None:
    d = db.get(models.Dataset, dataset_id)
    if not d:
        raise HTTPException(404, "Dataset not found.")
    get_storage().delete(d.storage_key)
    db.delete(d); db.commit()


@router.get("/analyses", response_model=list[AnalysisOut], tags=["analyses"])
def list_analyses(db: Session = Depends(get_db)) -> list[AnalysisOut]:
    rows = db.scalars(select(models.Analysis).order_by(models.Analysis.created_at.desc())).all()
    return [_analysis_out(a) for a in rows]


@router.post("/analyses", response_model=AnalysisOut, status_code=201, tags=["analyses"])
def create_analysis(body: AnalysisCreate, db: Session = Depends(get_db)) -> AnalysisOut:
    if not db.get(models.Dataset, body.dataset_id):
        raise HTTPException(404, "Dataset not found.")
    d = db.get(models.Dataset, body.dataset_id)
    if d.status != "validated":
        raise HTTPException(409, "This dataset did not pass validation. Fix the data-quality errors or upload a different file.")
    a = models.Analysis(id=_new_id(), dataset_id=d.id, objective=body.objective.strip(), mode=body.mode, options_json=body.options)
    db.add(a); db.commit()
    runner.submit(a.id)
    return _analysis_out(a)


@router.get("/analyses/{analysis_id}", response_model=AnalysisOut, tags=["analyses"])
def get_analysis(analysis_id: str, db: Session = Depends(get_db)) -> AnalysisOut:
    a = db.get(models.Analysis, analysis_id)
    if not a:
        raise HTTPException(404, "Analysis not found.")
    return _analysis_out(a)


@router.get("/analyses/{analysis_id}/events/stream", tags=["workflow"])
def stream_events(analysis_id: str, request: Request, after_id: int = 0) -> StreamingResponse:
    """Server-sent events. Replays anything after `after_id` (or the Last-Event-ID header), then follows the run until it
    finishes or pauses for review. The stream reads the same table as the polling endpoint, so both always agree."""
    last = int(request.headers.get("last-event-id") or after_id or 0)

    def gen():
        nonlocal last
        deadline = time.monotonic() + 900
        yield "retry: 3000\n\n"
        while time.monotonic() < deadline:
            with SessionLocal() as db:
                a = db.get(models.Analysis, analysis_id)
                if not a:
                    yield 'event: end\ndata: {"status": "missing"}\n\n'
                    return
                rows = db.scalars(select(models.WorkflowEvent).where(models.WorkflowEvent.analysis_id == analysis_id,
                                                                     models.WorkflowEvent.id > last).order_by(models.WorkflowEvent.id)).all()
                status = a.status
                for e in rows:
                    last = e.id
                    body = WorkflowEventOut(id=e.id, analysis_id=e.analysis_id, ts=e.ts, node=e.node, type=e.type, payload=e.payload_json)
                    yield f"id: {e.id}\nevent: workflow\ndata: {body.model_dump_json()}\n\n"
            if status in ("completed", "failed", "escalated") and not rows:
                yield f'event: end\ndata: {{"status": "{status}"}}\n\n'
                return
            time.sleep(0.3)
        yield 'event: end\ndata: {"status": "timeout"}\n\n'

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/analyses/{analysis_id}/events", response_model=list[WorkflowEventOut], tags=["workflow"])
def list_events(analysis_id: str, after_id: int = 0, db: Session = Depends(get_db)) -> list[WorkflowEventOut]:
    rows = db.scalars(select(models.WorkflowEvent).where(models.WorkflowEvent.analysis_id == analysis_id,
                                                         models.WorkflowEvent.id > after_id).order_by(models.WorkflowEvent.id)).all()
    return [WorkflowEventOut(id=e.id, analysis_id=e.analysis_id, ts=e.ts, node=e.node, type=e.type, payload=e.payload_json) for e in rows]


@router.post("/analyses/{analysis_id}/review", response_model=AnalysisOut, tags=["analyses"])
def review_analysis(analysis_id: str, body: ReviewIn, db: Session = Depends(get_db)) -> AnalysisOut:
    a = db.get(models.Analysis, analysis_id)
    if not a:
        raise HTTPException(404, "Analysis not found.")
    if a.status != "escalated":
        raise HTTPException(409, "This analysis is not waiting for review.")
    a.status = "running"; db.commit()
    runner.resume(analysis_id, body.decision, body.note)
    return _analysis_out(a)


@router.get("/llm/usage", response_model=LlmUsageOut, tags=["system"])
def llm_usage() -> dict:
    return get_llm_manager().usage_summary()


@router.get("/reports/{report_id}/export", tags=["reports"])
def export_report(report_id: str, db: Session = Depends(get_db)) -> Response:
    r = db.get(models.Report, report_id)
    if not r:
        raise HTTPException(404, "Report not found.")
    md = report_to_markdown(r.content_json, r.id, r.created_at.isoformat(timespec="seconds"))
    return Response(md, media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="spectrion-report-{r.id}.md"'})


@router.get("/analyses/{analysis_id}/feedback", response_model=list[FeedbackOut], tags=["analyses"])
def list_feedback(analysis_id: str, db: Session = Depends(get_db)) -> list[models.Feedback]:
    return list(db.scalars(select(models.Feedback).where(models.Feedback.analysis_id == analysis_id).order_by(models.Feedback.id.desc())))


@router.get("/demos", response_model=list[DemoInfo], tags=["demo"])
def list_demos() -> list[dict]:
    return catalog.listing()


@router.get("/demos/{demo_id}", response_model=DemoOut, tags=["demo"])
def get_demo(demo_id: str) -> dict:
    if demo_id not in catalog.DEMOS:
        raise HTTPException(404, "Demo not found.")
    return catalog.run_demo(demo_id)


@router.get("/knowledge", tags=["system"])
def knowledge() -> list[dict]:
    return [{"id": d.id, "title": d.title, "source": d.source, "triggers": sorted(d.triggers)} for d in load_docs()]


def _insights(d: models.Dataset) -> SignalInsights:
    sig = load_cached(get_storage().path_for(d.storage_key), d.format, d.user_sample_rate)
    data = sig.data if sig.data.ndim == 2 else sig.data[:, None]
    channels = [channel_insights(name, data[:, i], sig.fs) for i, name in enumerate(sig.channel_names[:8])]
    return SignalInsights(time_unit="s" if sig.fs else "sample", channels=channels)


@router.get("/analyses/{analysis_id}/insights", response_model=SignalInsights, tags=["analyses"])
def analysis_insights(analysis_id: str, db: Session = Depends(get_db)) -> SignalInsights:
    a = db.get(models.Analysis, analysis_id)
    if not a:
        raise HTTPException(404, "Analysis not found.")
    d = db.get(models.Dataset, a.dataset_id)
    if d.status != "validated":
        raise HTTPException(409, "This file did not pass the data-quality checks.")
    return _insights(d)


@router.post("/analyses/{analysis_id}/ask", response_model=AskOut, tags=["analyses"])
def ask_question(analysis_id: str, body: AskIn, db: Session = Depends(get_db)) -> dict:
    if not db.get(models.Analysis, analysis_id):
        raise HTTPException(404, "Analysis not found.")
    report = db.scalars(select(models.Report).where(models.Report.analysis_id == analysis_id).order_by(models.Report.created_at.desc())).first()
    if not report or report.content_json.get("execution") != "complete":
        raise HTTPException(409, "Questions can be asked once this analysis has finished with results.")
    d = db.get(models.Dataset, db.get(models.Analysis, analysis_id).dataset_id)
    extra = [f"{c.name}: {q.question} {q.answer}" for c in _insights(d).channels for q in c.answers]
    return qa.ask(analysis_id, report.content_json, body.question.strip(), extra)


@router.get("/analyses/{analysis_id}/results", response_model=dict[str, DspResult], tags=["analyses"])
def analysis_results(analysis_id: str, db: Session = Depends(get_db)) -> dict[str, DspResult]:
    """Stored DSP results by domain, exactly as the specialists produced them. Only operations that ran are present."""
    if not db.get(models.Analysis, analysis_id):
        raise HTTPException(404, "Analysis not found.")
    out: dict[str, DspResult] = {}
    for domain in ("time", "frequency", "statistical"):
        key = f"analyses/{analysis_id}/{domain}.json"
        if get_storage().path_for(key).exists():
            out[domain] = DspResult.model_validate_json(get_storage().read_bytes(key))
    return out


@router.get("/reports", response_model=list[ReportOut], tags=["reports"])
def list_reports(db: Session = Depends(get_db)) -> list[ReportOut]:
    rows = db.scalars(select(models.Report).order_by(models.Report.created_at.desc())).all()
    return [ReportOut(id=r.id, analysis_id=r.analysis_id, generation=r.generation, content=r.content_json, created_at=r.created_at) for r in rows]


@router.post("/analyses/{analysis_id}/feedback", status_code=201, tags=["analyses"])
def submit_feedback(analysis_id: str, body: FeedbackIn, db: Session = Depends(get_db)) -> dict[str, bool]:
    if not db.get(models.Analysis, analysis_id):
        raise HTTPException(404, "Analysis not found.")
    db.add(models.Feedback(analysis_id=analysis_id, rating=body.rating, comment=body.comment)); db.commit()
    return {"ok": True}
