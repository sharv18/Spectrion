"""Static description of the LangGraph workflow, served to the UI so it can draw the graph.
Phase 3 builds the executable graph from the same node ids; execution state always comes from events."""
from app.schemas.api import WorkflowEdge as E
from app.schemas.api import WorkflowNode as N
from app.schemas.api import WorkflowTopology

_nodes = [
    N(id="signal_intake", label="Signal intake", kind="deterministic", description="Validates the input and loads a reference to the signal."),
    N(id="signal_profiler", label="Signal profiler", kind="deterministic", description="Measures sampling, length, channels, and basic statistics."),
    N(id="acquisition_quality_separator", label="Acquisition quality", kind="deterministic", description="Separates data-quality problems from genuine signal behaviour."),
    N(id="acquisition_report", label="Acquisition report", kind="deterministic", description="Writes a data-quality report when the signal is unusable, then ends the run."),
    N(id="budget_gate_router", label="Budget gate (routing)", kind="router", description="Chooses LLM-assisted or deterministic DSP routing based on LLM availability."),
    N(id="llm_dsp_router", label="LLM DSP router", kind="llm_optional", description="Selects DSP operations from a compact signal profile."),
    N(id="template_dsp_router", label="Template DSP router", kind="deterministic", description="Selects DSP operations with fixed compatibility rules."),
    N(id="time_domain_specialist", label="Time-domain", kind="specialist", description="Waveform, envelope, autocorrelation, amplitude measures."),
    N(id="frequency_domain_specialist", label="Frequency-domain", kind="specialist", description="FFT, power spectral density, spectrogram."),
    N(id="statistical_specialist", label="Statistical", kind="specialist", description="Distribution, noise, and outlier statistics."),
    N(id="evidence_triangulator", label="Evidence triangulator", kind="deterministic", description="Combines specialist outputs and flags conflicts."),
    N(id="rag_knowledge_retriever", label="Knowledge retriever", kind="deterministic", description="Retrieves cited reference passages for the claims."),
    N(id="scientific_claim_checker", label="Claim checker", kind="deterministic", description="Checks each claim against stored measurements."),
    N(id="claim_explainer", label="Claim explainer", kind="deterministic", description="Records why a claim could not be verified so it is not reported as a finding."),
    N(id="anomaly_assessment", label="Anomaly assessment", kind="deterministic", description="Scores unusual patterns using the verified evidence."),
    N(id="confidence_check", label="Confidence check", kind="router", description="Routes low confidence or conflicting evidence to human review."),
    N(id="human_review", label="Human review", kind="router", description="Pauses the run until a person accepts or rejects the evidence."),
    N(id="budget_gate_report", label="Budget gate (report)", kind="router", description="Chooses LLM-assisted or template report generation."),
    N(id="llm_report", label="LLM report", kind="llm_optional", description="Writes the report narrative from structured evidence."),
    N(id="template_report", label="Template report", kind="deterministic", description="Builds the report deterministically from results."),
    N(id="feedback_capture", label="Feedback capture", kind="deterministic", description="Records run outcome and user feedback."),
]

_edges = [
    E(source="signal_intake", target="signal_profiler"),
    E(source="signal_profiler", target="acquisition_quality_separator"),
    E(source="acquisition_quality_separator", target="acquisition_report", conditional=True, label="insufficient quality"),
    E(source="acquisition_quality_separator", target="budget_gate_router", conditional=True, label="usable"),
    E(source="budget_gate_router", target="llm_dsp_router", conditional=True, label="LLM available"),
    E(source="budget_gate_router", target="template_dsp_router", conditional=True, label="fallback"),
    *[E(source=r, target=s, conditional=True, label="Send()") for r in ("llm_dsp_router", "template_dsp_router")
      for s in ("time_domain_specialist", "frequency_domain_specialist", "statistical_specialist")],
    *[E(source=s, target="evidence_triangulator") for s in ("time_domain_specialist", "frequency_domain_specialist", "statistical_specialist")],
    E(source="evidence_triangulator", target="rag_knowledge_retriever"),
    E(source="rag_knowledge_retriever", target="scientific_claim_checker"),
    E(source="scientific_claim_checker", target="anomaly_assessment", conditional=True, label="verified"),
    E(source="scientific_claim_checker", target="claim_explainer", conditional=True, label="blocked / insufficient"),
    E(source="claim_explainer", target="anomaly_assessment"),
    E(source="anomaly_assessment", target="confidence_check"),
    E(source="confidence_check", target="human_review", conditional=True, label="low confidence / conflict"),
    E(source="confidence_check", target="budget_gate_report", conditional=True, label="confident"),
    E(source="human_review", target="budget_gate_report", label="reviewed"),
    E(source="budget_gate_report", target="llm_report", conditional=True, label="LLM available"),
    E(source="budget_gate_report", target="template_report", conditional=True, label="fallback"),
    E(source="acquisition_report", target="feedback_capture"),
    E(source="llm_report", target="feedback_capture"),
    E(source="template_report", target="feedback_capture"),
]

TOPOLOGY = WorkflowTopology(nodes=_nodes, edges=_edges)
