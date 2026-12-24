"""The two built-in demonstration signals. They are measured on request by the same DSP code as uploads, but are never
stored as datasets or analyses, so demo data cannot appear among the user's own results. No model call is made."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.dsp.analysis import run_frequency_domain, run_statistical, run_time_domain
from app.dsp.insights import channel_insights
from app.dsp.signal import load_signal
from app.graph.nodes import _measurements

DEMOS = {
    "two-tones": ("two_tones.csv", "Two steady tones", "A machine-like hum made of two constant frequencies with a little noise."),
    "sudden-spikes": ("sudden_spikes.csv", "Sudden spikes", "A single tone with a few sharp knocks hidden in it."),
}
_RUNNERS = (("time", run_time_domain, ["waveform_stats", "envelope"]),
            ("frequency", run_frequency_domain, ["spectrum", "psd", "spectrogram"]),
            ("statistical", run_statistical, ["histogram", "outliers", "stationarity"]))
_HIGHLIGHTS = ("rms", "peak0_frequency_hz", "peak1_frequency_hz", "outlier_count", "rms_variation")


def listing() -> list[dict]:
    return [{"id": k, "title": title, "description": text} for k, (_, title, text) in DEMOS.items()]


@lru_cache(maxsize=len(DEMOS))
def run_demo(demo_id: str) -> dict:
    filename, title, text = DEMOS[demo_id]
    sig = load_signal(Path(__file__).parent / filename, "csv", None)
    results, highlights = {}, []
    for domain, runner, ops in _RUNNERS:
        result = runner(sig, ops)
        results[domain] = result
        highlights += [m["text"] for m in _measurements(domain, result) if m["quantity"] in _HIGHLIGHTS]
    y = sig.data[:, 0] if sig.data.ndim == 2 else sig.data
    x = [i / sig.fs for i in range(len(y))]
    return {"insights": {"time_unit": "s", "channels": [channel_insights(sig.channel_names[0], y, sig.fs)]}, "id": demo_id, "title": title, "description": text, "highlights": highlights, "results": results,
            "waveform": {"x": x, "y": y.tolist(), "x_label": "Time (s)", "y_label": "Amplitude (signal units)"}}
