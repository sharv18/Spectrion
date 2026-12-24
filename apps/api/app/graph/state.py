"""Typed graph state. Holds small values and storage references only: signal arrays and full DSP results live in storage."""
from __future__ import annotations

from typing import Annotated, Any, TypedDict


def merge_dicts(a: dict | None, b: dict | None) -> dict:
    """Reducer for parallel specialist branches: each writes its own key."""
    return {**(a or {}), **(b or {})}


def concat(a: list | None, b: list | None) -> list:
    return [*(a or []), *(b or [])]


class RunState(TypedDict, total=False):
    analysis_id: str
    dataset_id: str
    objective: str
    mode: str  # "auto" | "controlled"
    requested_ops: list[str] | None
    signal_ref: dict[str, Any]  # {storage_key, format, user_sample_rate}
    signal_metadata: dict[str, Any]
    signal_profile: dict[str, Any]
    quality: list[dict[str, Any]]
    acquisition_ok: bool
    available_ops: list[str]
    use_llm_router: bool
    use_llm_report: bool
    router_used: str  # "llm" | "template"
    router_rationale: str
    selected_tools: dict[str, list[str]]  # domain -> operation ids
    results_refs: Annotated[dict[str, str], merge_dicts]  # domain -> storage key of the full DSP result
    specialist_summaries: Annotated[dict[str, Any], merge_dicts]  # domain -> compact measurements
    combined_evidence: list[dict[str, Any]]
    conflicts: list[dict[str, Any]]
    retrieved_documents: list[dict[str, Any]]
    scientific_claims: list[dict[str, Any]]
    verified_claims: list[dict[str, Any]]
    blocked_claims: list[dict[str, Any]]
    anomaly_results: list[dict[str, Any]]
    confidence: dict[str, Any]
    escalation_status: str | None  # None | "accepted" | "rejected"
    report: dict[str, Any]
    budget_information: dict[str, Any]
    node_timings: Annotated[dict[str, float], merge_dicts]
    execution_status: str
    unavailable_ai: Annotated[list[str], concat]  # which AI-assisted steps fell back, and why
    processing_provenance: Annotated[list[dict[str, Any]], concat]
