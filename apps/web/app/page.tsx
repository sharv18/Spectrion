"use client";
import Link from "next/link";
import { ArrowRight, FileSearch, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { HomeChat } from "@/components/home-chat";
import { EmptyState, Fields, Notice, PageHeader, Panel, Skeleton, StatusPill, type Tone } from "@/components/kit";
import { useAnalyses, useDatasets, useHealth, useReports } from "@/lib/queries";
import { formatBytes, formatDateTime } from "@/lib/format";

const STATUS_TONE: Record<string, Tone> = { queued: "neutral", running: "info", completed: "ok", failed: "error", escalated: "warn" };

export default function OverviewPage() {
  const health = useHealth();
  const datasets = useDatasets();
  const analyses = useAnalyses();
  const reports = useReports();
  const totalBytes = datasets.data?.reduce((s, d) => s + d.size_bytes, 0) ?? 0;
  const empty = !analyses.isPending && !analyses.data?.length;
  const allFindings = reports.data?.flatMap((r) => ((r.content.findings as { text: string; severity: string }[] | undefined) ?? []).map((f) => ({ ...f, at: r.created_at, rid: r.id }))) ?? [];
  const findings = [...new Map(allFindings.map((f) => [f.text, f])).values()].slice(0, 5); // each finding once

  return (
    <>
      <PageHeader
        title="Overview"
        description="Your recent analyses and the findings worth a second look."
        actions={empty ? undefined : <Button nativeButton={false} render={<Link href="/workbench" />}>New analysis</Button>}
      />
      {health.isError && <Notice tone="error">Spectrion cannot reach its server right now. Try again in a moment.</Notice>}

      <HomeChat />

      {empty ? (
        <p className="text-center text-sm text-muted-foreground">New here? <Link href="/how-it-works" className="text-primary hover:underline">See how it works</Link></p>
      ) : (
      <div className="grid gap-5 lg:grid-cols-[1fr_340px]">
        <div className="flex min-w-0 flex-col gap-5">
          <Panel title="Recent analyses" flush actions={<Link className="text-xs text-primary hover:underline" href="/analysis">Open Analysis</Link>}>
            {analyses.isPending ? (
              <div className="p-4"><Skeleton className="h-16" /></div>
            ) : analyses.data?.length ? (
              <table className="w-full text-sm">
                <thead className="text-left text-xs text-muted-foreground">
                  <tr><th className="px-4 py-2 font-medium">File</th><th className="px-4 py-2 font-medium">Status</th><th className="px-4 py-2 font-medium">Started</th></tr>
                </thead>
                <tbody>
                  {analyses.data.slice(0, 6).map((a) => (
                    <tr key={a.id} className="border-t border-border">
                      <td className="max-w-[360px] truncate px-4 py-2">{datasets.data?.find((d) => d.id === a.dataset_id)?.filename ?? "—"}</td>
                      <td className="px-4 py-2"><StatusPill tone={STATUS_TONE[a.status]}>{a.status}</StatusPill></td>
                      <td className="px-4 py-2 text-muted-foreground">{formatDateTime(a.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <div className="px-4">
                <EmptyState icon={FileSearch} title="No analyses yet" action={<Button variant="outline" nativeButton={false} render={<Link href="/workbench" />}>Configure an analysis <ArrowRight /></Button>}>
                  Upload a signal in Data Explorer, then run it from the DSP Workbench.
                </EmptyState>
              </div>
            )}
          </Panel>

          <Panel title="Important findings" description="Findings that passed claim verification.">
            {findings.length ? (
              <ul className="flex flex-col gap-2 text-sm">
                {findings.map((f, i) => (
                  <li key={i} className="flex items-start justify-between gap-3 border-t border-border pt-2 first:border-t-0 first:pt-0">
                    <span>{f.text}</span>
                    <StatusPill tone={f.severity === "high" ? "error" : f.severity === "medium" ? "warn" : "neutral"}>{f.severity}</StatusPill>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState icon={Sparkles} title="Nothing to review">
                Verified findings and anomalies appear here once an analysis completes.
              </EmptyState>
            )}
          </Panel>
        </div>

        <div className="flex min-w-0 flex-col gap-5">
          <Panel title="Library">
            <Fields items={[
              ["Datasets", datasets.data ? String(datasets.data.length) : null],
              ["Stored", datasets.data ? formatBytes(totalBytes) : null],
              ["Analyses", analyses.data ? String(analyses.data.length) : null],
              ["Reports", reports.data ? String(reports.data.length) : null],
              ["Latest upload", datasets.data?.[0] ? formatDateTime(datasets.data[0].created_at) : null],
            ]} />
          </Panel>
        </div>
      </div>
      )}
    </>
  );
}
