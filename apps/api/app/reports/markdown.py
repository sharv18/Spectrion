"""Plain-text export of a stored report. Pure function: the exported file contains exactly what the report holds."""
from __future__ import annotations

from typing import Any

LABELS = {"measured": "measured by DSP code", "algorithmic": "algorithmic finding", "llm": "model-written", "reference": "retrieved reference", "assumption": "assumption"}


def _g(v: Any) -> str:
    return f"{v:.5g}" if isinstance(v, float) else str(v)


def report_to_markdown(content: dict[str, Any], report_id: str, created_at: str) -> str:
    out = [f"# {content.get('title', 'Analysis report')}", "", f"Report {report_id} · created {created_at} · generated with: {content.get('generated_with', 'unknown')}", "",
           f"**Objective:** {content.get('objective', '')}", ""]
    for n in content.get("unavailable_ai", []):
        out.append(f"> Note: {n}")
    if content.get("unavailable_ai"):
        out.append("")
    for s in content.get("sections", []):
        label = LABELS.get(s.get("provenance", ""), s.get("provenance", ""))
        out += [f"## {s['title']}", f"*Source: {label}*", "", s.get("body", ""), ""]
    ms = content.get("measurements", [])
    if ms:
        out += ["## Measured values", "", "| Channel | Quantity | Value | Unit |", "|---|---|---|---|"]
        out += [f"| {m['channel']} | {m['quantity'].replace('_', ' ')} | {_g(m['value'])} | {m['unit']} |" for m in ms]
        out.append("")
    claims = content.get("claims", {})
    if claims:
        out += ["## Claim verification", "", f"{claims.get('verified', 0)} claim(s) verified against stored results; {len(claims.get('blocked', []))} blocked."]
        out += [f"- Blocked: {b['text']} ({b['reason']})" for b in claims.get("blocked", [])]
        out.append("")
    if content.get("conflicts"):
        out += ["## Conflicting evidence", ""] + [f"- {c['message']}" for c in content["conflicts"]] + [""]
    if content.get("limitations"):
        out += ["## Limitations", ""] + [f"- {x}" for x in content["limitations"]] + [""]
    if content.get("references"):
        out += ["## References", ""] + [f"- [{r['ref']}] {r['title']}. {r['source']}" for r in content["references"]] + [""]
    return "\n".join(out).rstrip() + "\n"
