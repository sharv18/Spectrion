"use client";
import type { Data } from "plotly.js";
import { PlotFrame, SERIES_COLORS } from "@/components/charts/plot-frame";
import type { DspResult } from "@/lib/api";

type Series = { x: number[]; y: number[]; x_label: string; y_label: string };
const line = (s: Series, name: string, color: string, extra: Partial<Data> = {}): Data => ({ x: s.x, y: s.y, type: "scatter", mode: "lines", name, line: { color, width: 1.4 }, ...extra } as Data);

/** One chart per operation that actually ran, per channel. Nothing is drawn for operations that did not run. */
export function ResultCharts({ results }: { results: Record<string, DspResult> }) {
  const charts: React.ReactNode[] = [];

  results.time?.time?.forEach((c, i) => {
    const color = SERIES_COLORS[i % SERIES_COLORS.length];
    if (c.envelope) charts.push(<PlotFrame key={`env-${c.name}`} title={`Envelope: ${c.name}`} xTitle={c.envelope.x_label} yTitle={c.envelope.y_label} height={240} data={[line(c.envelope, c.name, color)]} />);
    if (c.autocorrelation) {
      const marks: Data[] = c.autocorr_peak_lag_s != null && c.autocorr_peak_value != null
        ? [{ x: [c.autocorr_peak_lag_s], y: [c.autocorr_peak_value], type: "scatter", mode: "markers", name: "First strong peak", marker: { color: "#b45309", size: 9, symbol: "diamond" } }] : [];
      charts.push(<PlotFrame key={`ac-${c.name}`} title={`Autocorrelation: ${c.name}`} xTitle={c.autocorrelation.x_label} yTitle={c.autocorrelation.y_label} height={240} data={[line(c.autocorrelation, c.name, color), ...marks]} />);
    }
  });

  results.frequency?.frequency?.forEach((c, i) => {
    const color = SERIES_COLORS[i % SERIES_COLORS.length];
    if (c.spectrum) {
      const peaks: Data = { x: c.peaks.map((p) => p.frequency_hz), y: c.peaks.map((p) => p.amplitude), type: "scatter", mode: "markers", name: "Peaks",
        marker: { color: "#b45309", size: 9, symbol: "diamond" }, hovertemplate: "%{x:.4g} Hz, amplitude %{y:.4g}<extra>peak</extra>" };
      charts.push(<PlotFrame key={`sp-${c.name}`} title={`Amplitude spectrum: ${c.name}`} xTitle={c.spectrum.x_label} yTitle={c.spectrum.y_label} height={280} data={[line(c.spectrum, c.name, color), peaks]} />);
    }
    if (c.psd) charts.push(<PlotFrame key={`psd-${c.name}`} title={`Power spectral density: ${c.name}`} xTitle={c.psd.x_label} yTitle={c.psd.y_label} height={280}
      layout={{ yaxis: { type: "log", title: { text: c.psd.y_label }, gridcolor: "#dfe5ea", automargin: true } }} data={[line(c.psd, c.name, color)]} />);
    if (c.spectrogram) charts.push(<PlotFrame key={`sg-${c.name}`} title={`Spectrogram: ${c.name}`} xTitle="Time (s)" yTitle="Frequency (Hz)" height={300} layout={{ hovermode: "closest" }}
      data={[{ x: c.spectrogram.t_s, y: c.spectrogram.f_hz, z: c.spectrogram.power_db, type: "heatmap", colorscale: "Viridis", colorbar: { title: { text: "dB" } } } as Data]} />);
  });

  results.statistical?.statistical?.forEach((c, i) => {
    const color = SERIES_COLORS[i % SERIES_COLORS.length];
    if (c.histogram) {
      const e = c.histogram.bin_edges;
      const centres = c.histogram.density.map((_, k) => (e[k] + e[k + 1]) / 2);
      charts.push(<PlotFrame key={`h-${c.name}`} title={`Amplitude distribution: ${c.name}`} xTitle="Amplitude (signal units)" yTitle="Density" height={240}
        data={[{ x: centres, y: c.histogram.density, type: "bar", name: c.name, marker: { color } } as Data]} />);
    }
    if (c.window_rms) charts.push(<PlotFrame key={`w-${c.name}`} title={`RMS level by window: ${c.name}`} xTitle="Window" yTitle="RMS (signal units)" height={240}
      data={[{ x: c.window_rms.map((_, k) => k + 1), y: c.window_rms, type: "scatter", mode: "lines+markers", name: c.name, line: { color, width: 1.6 } } as Data]} />);
  });

  if (!charts.length) return null;
  return <div className="grid gap-5 xl:grid-cols-2">{charts}</div>;
}
