"use client";
import { useState } from "react";
import { InsightsView } from "@/components/insights";
import { ResultCharts } from "@/components/charts/result-charts";
import { PlotFrame, SERIES_COLORS } from "@/components/charts/plot-frame";
import { Notice, PageHeader, Panel, Skeleton, StatusPill } from "@/components/kit";
import { useDemo, useDemos } from "@/lib/queries";
import { cn } from "@/lib/utils";

const STEPS = [
  ["Upload", "Add a CSV, TXT, WAV or NPY file in Data Explorer."],
  ["Ask", "Type your question in the box on the Overview page, or run the file from the DSP Workbench."],
  ["Measure", "Spectrion measures the signal and checks each finding against those measurements."],
  ["Explore", "Read the charts and report, and ask questions about your file."],
];

export default function HowItWorksPage() {
  const demos = useDemos();
  const [selected, setSelected] = useState<string | null>(null);
  const demo = useDemo(selected);

  return (
    <>
      <PageHeader title="How it works?" description="Four steps from a file to an answer. Try a demo signal below to see the kind of result you get." />
      <svg viewBox="0 0 600 60" preserveAspectRatio="none" className="h-14 w-full" aria-hidden>
        <path className="trace-loop" pathLength={1} fill="none" stroke="var(--color-primary)" strokeWidth="2" vectorEffect="non-scaling-stroke"
          d="M0 30 C20 30 25 8 40 8 S60 52 80 52 S100 8 120 8 S140 52 160 52 S180 30 210 30 H270 L285 4 L300 56 L315 30 H360 C380 30 385 18 400 18 S420 42 440 42 S460 18 480 18 S500 42 520 42 S540 30 600 30" />
      </svg>
      <ol className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {STEPS.map(([title, text], i) => (
          <li key={title} className="appear border-t-2 border-primary pt-2" style={{ animationDelay: `${i * 0.12}s` }}>
            <h2 className="text-sm font-semibold">{i + 1}. {title}</h2>
            <p className="mt-1 text-sm text-muted-foreground">{text}</p>
          </li>
        ))}
      </ol>

      <h2 className="mt-2 text-base font-semibold">Try a demo</h2>
      {demos.error && <Notice tone="error">{demos.error.message}</Notice>}
      <div className="grid gap-4 sm:grid-cols-2">
        {demos.data?.map((d) => (
          <button key={d.id} type="button" aria-pressed={selected === d.id} onClick={() => setSelected(d.id)}
            className={cn("rounded-md border bg-card p-4 text-left outline-none transition hover:-translate-y-0.5 hover:border-primary focus-visible:border-ring",
              selected === d.id ? "border-primary bg-primary/5" : "border-border")}>
            <span className="block text-sm font-semibold">{d.title}</span>
            <span className="mt-1 block text-sm text-muted-foreground">{d.description}</span>
          </button>
        ))}
      </div>

      {selected && (demo.error ? <Notice tone="error">{demo.error.message}</Notice> : !demo.data ? <Skeleton className="h-64" /> : (
        <div key={demo.data.id} className="appear flex flex-col gap-5">
          <Panel title={`Demo result: ${demo.data.title}`} description="Example data built into Spectrion. It is not saved with your files." actions={<StatusPill tone="info">demo</StatusPill>}>
            <ul className="mb-3 list-disc pl-5 text-sm">{demo.data.highlights.map((h) => <li key={h}>{h}</li>)}</ul>
            <PlotFrame title="Raw waveform" xTitle={demo.data.waveform.x_label} yTitle={demo.data.waveform.y_label} height={260}
              data={[{ x: demo.data.waveform.x, y: demo.data.waveform.y, type: "scatter", mode: "lines", name: "signal", line: { color: SERIES_COLORS[0], width: 1 } }]} />
          </Panel>
          <InsightsView insights={demo.data.insights} />
          <Panel title="Charts"><ResultCharts results={demo.data.results} /></Panel>
        </div>
      ))}
    </>
  );
}
