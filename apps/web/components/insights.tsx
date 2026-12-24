"use client";
import { useState } from "react";
import type { Data } from "plotly.js";
import { PlotFrame } from "@/components/charts/plot-frame";
import { Panel, StatusPill, type Tone } from "@/components/kit";
import type { Insights } from "@/lib/api";

const STATUS: Record<string, [string, Tone]> = { found: ["Worth a look", "warn"], clear: ["Checked", "ok"], unknown: ["Can’t tell", "neutral"] };
type S = { x: number[]; y: number[]; x_label: string; y_label: string };

/** Plain answers to the hard questions, plus the graphs behind them. */
export function InsightsView({ insights }: { insights: Insights }) {
  const [index, setIndex] = useState(0);
  const c = insights.channels[Math.min(index, insights.channels.length - 1)];
  if (!c) return null;
  const chart = (title: string, s: S, trace: Partial<Data>, zero = false) => (
    <PlotFrame key={`${c.name}-${title}`} title={title} xTitle={s.x_label} yTitle={s.y_label} height={240} layout={zero ? { yaxis: { rangemode: "tozero", title: { text: s.y_label }, gridcolor: "#dfe5ea", automargin: true } } : undefined} data={[{ x: s.x, y: s.y, name: title, ...trace } as Data]} />
  );
  return (
    <>
      <Panel title="Quick answers" description="Things that are hard to see in a raw plot, measured from your file."
        actions={insights.channels.length > 1 ? (
          <select aria-label="Channel" className="rounded-sm border border-input bg-background px-2 py-1 text-sm" value={index} onChange={(e) => setIndex(Number(e.target.value))}>
            {insights.channels.map((ch, i) => <option key={ch.name} value={i}>{ch.name}</option>)}
          </select>
        ) : undefined}>
        <ul className="grid gap-3 sm:grid-cols-2">
          {c.answers.map((a, i) => (
            <li key={a.question} className="appear rounded-md border border-border p-3 transition hover:-translate-y-0.5 hover:border-primary" style={{ animationDelay: `${i * 0.05}s` }}>
              <div className="flex items-start justify-between gap-2"><h3 className="text-sm font-semibold">{a.question}</h3><StatusPill tone={STATUS[a.status][1]}>{STATUS[a.status][0]}</StatusPill></div>
              <p className="mt-1.5 text-sm text-muted-foreground">{a.answer}</p>
            </li>
          ))}
        </ul>
      </Panel>
      <Panel title="Deeper view">
        <div className="grid gap-5 xl:grid-cols-2">
          {chart("Level over time", c.level_over_time, { type: "scatter", mode: "lines", line: { color: "#2446c7", width: 1.6 } })}
          {c.events.x.length > 0 && chart("Sudden events", c.events, { type: "scatter", mode: "markers", marker: { color: "#b45309", size: 10, symbol: "diamond" } })}
          {c.frequency_over_time && chart("Strongest frequency over time", c.frequency_over_time, { type: "scatter", mode: "lines+markers", line: { color: "#166b4a", width: 1.4 }, marker: { size: 4 } }, true)}
          {c.energy_by_band && chart("Power by frequency band", c.energy_by_band, { type: "bar", marker: { color: "#7a3e9d" } })}
          {c.energy_buildup && chart("Power build-up", c.energy_buildup, { type: "scatter", mode: "lines", fill: "tozeroy", line: { color: "#0e7490", width: 1.4 } })}
        </div>
      </Panel>
    </>
  );
}
