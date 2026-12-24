"use client";
import Link from "next/link";
import { useState } from "react";
import { AudioWaveform } from "lucide-react";
import { Button } from "@/components/ui/button";
import { EmptyState, Fields, Notice, PageHeader, Panel, Skeleton, StatusPill, type Tone } from "@/components/kit";
import { api } from "@/lib/api";
import { InsightsView } from "@/components/insights";
import { RunStatus } from "@/components/run-status";
import { AskBar } from "@/components/ask-bar";
import { RawPreview } from "@/components/charts/raw-waveform";
import { ResultCharts } from "@/components/charts/result-charts";
import { useAnalyses, useDatasets, useInsights, useReports, useResults } from "@/lib/queries";
import { formatDateTime } from "@/lib/format";

type Measurement = { id: string; channel: string; quantity: string; value: number; unit: string; text: string };
type Finding = { type: string; severity: string; text: string; basis: string; reference_ids?: string[] };
type ReportContent = { measurements?: Measurement[]; findings?: Finding[]; confidence?: { score: number; reasons: string[] }; execution?: string };

const STATUS_TONE: Record<string, Tone> = { queued: "neutral", running: "info", completed: "ok", failed: "error", escalated: "warn" };

export default function AnalysisPage() {
  const { data: analyses, isPending } = useAnalyses();
  const { data: datasets } = useDatasets();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = analyses?.find((a) => a.id === (selectedId ?? analyses[0]?.id));
  const dataset = datasets?.find((d) => d.id === selected?.dataset_id);
  const hasResults = selected?.status === "completed" || selected?.status === "escalated";
  const { data: results, isPending: resultsPending, error: resultsError } = useResults(selected?.id, hasResults);
  const { data: reports } = useReports();
  const insights = useInsights(dataset?.status === "validated" ? selected?.id : undefined);
  const content = reports?.find((r) => r.analysis_id === selected?.id)?.content as ReportContent | undefined;
  const hasCharts = !!results && Object.values(results).some((r) => r.time?.length || r.frequency?.length || r.statistical?.length);

  return (
    <>
      <PageHeader
        title="Analysis"
        description="Answers, graphs and findings for your file. Ask anything in the box at the bottom."
        actions={analyses?.length ? (
          <select aria-label="Analysis" className="rounded-sm border border-input bg-background px-2.5 py-1.5 text-sm" value={selected?.id} onChange={(e) => setSelectedId(e.target.value)}>
            {analyses.map((a) => <option key={a.id} value={a.id}>{datasets?.find((d) => d.id === a.dataset_id)?.filename ?? "File"} · {formatDateTime(a.created_at)}</option>)}
          </select>
        ) : undefined}
      />
      {isPending ? null : !selected ? (
        <Panel>
          <EmptyState icon={AudioWaveform} title="No results to show" action={<Button variant="outline" nativeButton={false} render={<Link href="/workbench" />}>Open DSP Workbench</Button>}>
            Charts appear here only for operations that actually ran on your signal. A short or non-uniform signal will show fewer charts than a long, evenly sampled one.
          </EmptyState>
        </Panel>
      ) : (
        <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
          <div className="flex min-w-0 flex-col gap-5">
            <RunStatus key={`run-${selected.id}`} run={selected} />
            {insights.data && <InsightsView key={`insights-${selected.id}`} insights={insights.data} />}
            {dataset && <Panel title="Signal"><RawPreview d={dataset} /></Panel>}
            {!hasResults ? null
              : resultsError ? <Panel title="Results"><Notice tone="error">{resultsError.message}</Notice></Panel>
              : resultsPending ? <Panel title="Results"><Skeleton className="h-48" /></Panel>
              : hasCharts ? <Panel title="Charts" description="Drawn from the stored DSP results. Spectra keep narrow peaks when thinned for display."><ResultCharts results={results} /></Panel>
              : <Panel title="Results"><Notice>No charts: this analysis stopped before any operation ran{content?.execution === "acquisition_only" ? " because the signal did not pass the data-quality check" : ""}.</Notice></Panel>}
            {content?.measurements && content.measurements.length > 0 && (
              <Panel title="Measured values" description="Computed by DSP code. Each row traces to a stored result." flush>
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead><tr className="text-left text-xs text-muted-foreground"><th className="px-4 py-2 font-medium">Channel</th><th className="px-4 py-2 font-medium">Quantity</th><th className="px-4 py-2 text-right font-medium">Value</th><th className="px-4 py-2 font-medium">Unit</th></tr></thead>
                    <tbody>{content.measurements.map((m) => (
                      <tr key={m.id} className="border-t border-border"><td className="px-4 py-1.5">{m.channel}</td><td className="px-4 py-1.5">{m.quantity.replace(/_/g, " ")}</td><td className="px-4 py-1.5 text-right font-mono">{Number(m.value.toPrecision(5))}</td><td className="px-4 py-1.5 text-muted-foreground">{m.unit}</td></tr>
                    ))}</tbody>
                  </table>
                </div>
              </Panel>
            )}
          </div>
          <div className="flex min-w-0 flex-col gap-5">
          <Panel title="Run">
            <Fields items={[
              ["Status", <StatusPill key="s" tone={STATUS_TONE[selected.status]}>{selected.status}</StatusPill>],
              ["Dataset", dataset?.filename],
              ["Mode", selected.mode],
              ["Started", formatDateTime(selected.created_at)],
              ["Finished", selected.completed_at ? formatDateTime(selected.completed_at) : null],
            ]} />
          </Panel>
          {content?.confidence && (
            <Panel title="Confidence">
              <p className="text-sm"><span className="font-mono text-base">{content.confidence.score.toFixed(2)}</span> out of 1</p>
              {content.confidence.reasons.length > 0 && <ul className="mt-1 list-disc pl-5 text-xs text-muted-foreground">{content.confidence.reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
            </Panel>
          )}
          {content?.findings && content.findings.length > 0 && (
            <Panel title="Findings">
              <ul className="flex flex-col gap-2 text-sm">{content.findings.map((f, i) => (
                <li key={i}><div className="flex items-center gap-2"><StatusPill tone={f.severity === "high" ? "error" : f.severity === "medium" ? "warn" : "neutral"}>{f.severity}</StatusPill></div><div className="mt-1">{f.text}</div><div className="text-xs text-muted-foreground">{f.basis}</div></li>
              ))}</ul>
            </Panel>
          )}
          </div>
        </div>
      )}
      {selected && content && content.execution !== "acquisition_only" && <AskBar key={selected.id} send={(q) => api.ask(selected.id, q)} />}
    </>
  );
}
