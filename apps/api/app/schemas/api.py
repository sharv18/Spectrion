"""API contracts. The frontend's TypeScript types are generated from these via OpenAPI."""
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.dsp import DspResult, Series, SignalInsights, SignalProfile

DatasetStatus = Literal["uploaded", "validated", "invalid"]
AnalysisStatus = Literal["queued", "running", "completed", "failed", "escalated"]
AnalysisMode = Literal["auto", "controlled"]



class SignalMetadata(BaseModel):
    """Extracted by the loader. A field is None when the file did not provide it."""

    sample_rate_hz: float | None = None
    sampling_source: Literal["time_column", "file_header", "user"] | None = None
    n_samples: int | None = None
    n_channels: int | None = None
    duration_s: float | None = None
    channel_names: list[str] | None = None
    load_time_ms: float | None = None


class QualityIssue(BaseModel):
    severity: Literal["info", "warning", "error"]
    code: str
    message: str


class OperationAvailability(BaseModel):
    id: str
    label: str
    available: bool
    reason: str | None = None  # why it is unavailable for this signal


class DatasetOut(BaseModel):
    id: str
    name: str
    filename: str
    format: str
    size_bytes: int
    status: DatasetStatus
    metadata: SignalMetadata | None = None
    quality: list[QualityIssue] | None = None
    profile: SignalProfile | None = None
    operations: list[OperationAvailability] | None = None
    created_at: datetime


class DatasetPatch(BaseModel):
    sample_rate_hz: float = Field(gt=0, le=1e12)


class PreviewChannel(BaseModel):
    name: str
    y_min: list[float]
    y_max: list[float]  # equals y_min when the signal was not decimated


class PreviewOut(BaseModel):
    x: list[float]
    x_label: str
    decimated: bool
    n_samples: int
    channels: list[PreviewChannel]


class AnalysisCreate(BaseModel):
    dataset_id: str
    objective: str = Field(min_length=3, max_length=2000)
    mode: AnalysisMode = "auto"
    options: dict[str, Any] = Field(default_factory=dict)


class AnalysisOut(BaseModel):
    id: str
    dataset_id: str
    objective: str
    mode: AnalysisMode
    status: AnalysisStatus
    created_at: datetime
    completed_at: datetime | None = None


class WorkflowEventOut(BaseModel):
    id: int
    analysis_id: str
    ts: datetime
    node: str
    type: Literal["node_started", "node_completed", "node_failed", "route_decision", "tool_selected", "llm_call", "retry", "log"]
    payload: dict[str, Any] = Field(default_factory=dict)


class ReportOut(BaseModel):
    id: str
    analysis_id: str
    generation: Literal["template", "llm"]
    content: dict[str, Any]
    created_at: datetime


class FeedbackIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)


class FeedbackOut(FeedbackIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    analysis_id: str
    created_at: datetime


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=500)


class AskOut(BaseModel):
    status: Literal["answered", "not_measured", "withheld", "unavailable"]
    answer: str
    evidence: list[str] = []


class DemoInfo(BaseModel):
    id: str
    title: str
    description: str


class DemoOut(DemoInfo):
    highlights: list[str]
    waveform: Series
    results: dict[str, DspResult]
    insights: SignalInsights


class Features(BaseModel):
    """What the running backend can actually do. The UI disables controls for false entries."""

    upload: bool
    dsp_engine: bool
    workflow: bool
    llm: bool
    rag: bool


class ReviewIn(BaseModel):
    decision: Literal["accept", "reject"]
    note: str | None = Field(default=None, max_length=1000)


class LlmUsageOut(BaseModel):
    model: str | None
    state: str
    window_hours: int
    requests: int
    cache_hits: int
    rate_limited: int
    errors: int
    retries: int
    total_tokens: int
    cached_tokens: int
    avg_duration_ms: float | None
    avg_queue_wait_ms: float | None
    daily_limit: int | None
    rpm_limit: int


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    database: bool
    storage: bool
    llm_configured: bool
    llm_state: str
    features: Features


class WorkflowNode(BaseModel):
    id: str
    label: str
    kind: Literal["deterministic", "llm_optional", "router", "specialist", "terminal"]
    description: str


class WorkflowEdge(BaseModel):
    source: str
    target: str
    conditional: bool = False
    label: str | None = None


class WorkflowTopology(BaseModel):
    nodes: list[WorkflowNode]
    edges: list[WorkflowEdge]
