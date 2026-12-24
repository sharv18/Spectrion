"""Graph assembly. Node ids match app/graph/topology.py, which the UI draws."""
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from app.graph import nodes as n
from app.graph.state import RunState

SPECIALISTS = ["time_domain_specialist", "frequency_domain_specialist", "statistical_specialist"]


def build_graph(checkpointer: BaseCheckpointSaver | None = None):
    g = StateGraph(RunState)
    for name in ["signal_intake", "signal_profiler", "acquisition_quality_separator", "acquisition_report", "budget_gate_router", "llm_dsp_router",
                 "template_dsp_router", *SPECIALISTS, "evidence_triangulator", "rag_knowledge_retriever", "scientific_claim_checker",
                 "claim_explainer", "anomaly_assessment", "confidence_check", "human_review", "budget_gate_report", "llm_report",
                 "template_report", "feedback_capture"]:
        g.add_node(name, getattr(n, name))

    g.add_edge(START, "signal_intake")
    g.add_edge("signal_intake", "signal_profiler")
    g.add_edge("signal_profiler", "acquisition_quality_separator")
    g.add_conditional_edges("acquisition_quality_separator", lambda s: "budget_gate_router" if s["acquisition_ok"] else "acquisition_report",
                            ["budget_gate_router", "acquisition_report"])
    g.add_edge("acquisition_report", "feedback_capture")
    g.add_conditional_edges("budget_gate_router", lambda s: "llm_dsp_router" if s["use_llm_router"] else "template_dsp_router",
                            ["llm_dsp_router", "template_dsp_router"])
    for router in ("llm_dsp_router", "template_dsp_router"):
        g.add_conditional_edges(router, n.dispatch, [*SPECIALISTS, "evidence_triangulator"])  # Send() fan-out
    for s in SPECIALISTS:
        g.add_edge(s, "evidence_triangulator")  # waits for every dispatched branch
    g.add_edge("evidence_triangulator", "rag_knowledge_retriever")
    g.add_edge("rag_knowledge_retriever", "scientific_claim_checker")
    g.add_conditional_edges("scientific_claim_checker", lambda s: "claim_explainer" if s["blocked_claims"] else "anomaly_assessment",
                            ["claim_explainer", "anomaly_assessment"])
    g.add_edge("claim_explainer", "anomaly_assessment")
    g.add_edge("anomaly_assessment", "confidence_check")
    g.add_conditional_edges("confidence_check", lambda s: "human_review" if s["confidence"]["needs_review"] else "budget_gate_report",
                            ["human_review", "budget_gate_report"])
    g.add_edge("human_review", "budget_gate_report")
    g.add_conditional_edges("budget_gate_report", lambda s: "llm_report" if s["use_llm_report"] else "template_report", ["llm_report", "template_report"])
    g.add_edge("llm_report", "feedback_capture")
    g.add_edge("template_report", "feedback_capture")
    g.add_edge("feedback_capture", END)
    return g.compile(checkpointer=checkpointer)
