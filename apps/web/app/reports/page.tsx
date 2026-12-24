"use client";
import { useState } from "react";
import { Download, FileText } from "lucide-react";
import { Button } from "@/components/ui/button";
import { EmptyState, Notice, PageHeader, Panel, StatusPill } from "@/components/kit";
import { api } from "@/lib/api";
import { useFeedback, useReports, useSendFeedback } from "@/lib/queries";
import { formatDateTime } from "@/lib/format";
import type { Report } from "@/lib/api";

const PROVENANCE = [
  ["measured", "Measured by DSP code"],
  ["algorithmic", "Algorithm finding"],
  ["llm", "Model explanation"],
  ["reference", "Retrieved reference"],
  ["assumption", "Assumption"],
] as const;

type Section = { title: string; body: string; provenance?: string };

function FeedbackBox({ analysisId }: { analysisId: string }) {
  const { data: past } = useFeedback(analysisId);
  const send = useSendFeedback(analysisId);
  const [rating, setRating] = useState(0);
  const [comment, setComment] = useState("");
  return (
    <article className="border-t border-border pt-3">
      <h3 className="text-sm font-semibold">Was this report useful?</h3>
      <form className="mt-2 flex flex-col gap-2" onSubmit={(e) => { e.preventDefault(); if (rating) send.mutate({ rating, comment: comment.trim() || undefined }, { onSuccess: () => { setRating(0); setComment(""); } }); }}>
        <div role="radiogroup" aria-label="Rating" className="flex gap-1">
          {[1, 2, 3, 4, 5].map((n) => (
            <button key={n} type="button" role="radio" aria-checked={rating === n} onClick={() => setRating(n)}
              className="size-8 rounded-sm border border-input text-sm hover:bg-muted aria-checked:border-primary aria-checked:bg-primary aria-checked:text-primary-foreground">{n}</button>
          ))}
          <span className="ml-2 self-center text-xs text-muted-foreground">1 = not useful, 5 = very useful</span>
        </div>
        <label htmlFor="fb" className="sr-only">Comment</label>
        <textarea id="fb" value={comment} maxLength={2000} rows={2} placeholder="What was wrong or missing? (optional)" onChange={(e) => setComment(e.target.value)}
          className="w-full rounded-sm border border-input bg-background px-2.5 py-1.5 text-sm outline-none focus-visible:border-ring" />
        {send.isError && <Notice tone="error">{send.error.message}</Notice>}
        <div><Button type="submit" size="sm" disabled={!rating || send.isPending}>{send.isPending ? "Saving…" : "Send feedback"}</Button></div>
      </form>
      {past && past.length > 0 && (
        <ul className="mt-3 flex flex-col gap-1 text-xs text-muted-foreground">
          {past.map((f) => <li key={f.id}>{formatDateTime(f.created_at)}: {f.rating} of 5{f.comment ? `, "${f.comment}"` : ""}</li>)}
        </ul>
      )}
    </article>
  );
}

function ReportView({ report }: { report: Report }) {
  const sections = ((report.content.sections as Section[] | undefined) ?? []).filter((s) => s.provenance !== "reference"); // listed once, under References
  const unavailable = (report.content.unavailable_ai as string[] | undefined) ?? [];
  const download = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: `spectrion-report-${report.id}.json` });
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <Panel title={`Report ${report.id}`} description={`${formatDateTime(report.created_at)} · ${report.generation === "llm" ? "Model-assisted" : "Template"}`}
      actions={<div className="flex gap-2">
        <Button variant="outline" size="sm" nativeButton={false} render={<a href={api.exportUrl(report.id)} download />}><Download /> Markdown</Button>
        <Button variant="outline" size="sm" onClick={download}><Download /> JSON</Button>
      </div>}>
      {unavailable.length > 0 && <div className="mb-3"><Notice tone="warn">{unavailable.map((m) => <div key={m}>{m}</div>)}</Notice></div>}
      {sections.length ? sections.map((s) => (
        <article key={s.title} className="border-t border-border py-3 first:border-t-0 first:pt-0">
          <div className="flex items-center gap-2"><h3 className="text-sm font-semibold">{s.title}</h3>{s.provenance && <StatusPill tone="info">{s.provenance}</StatusPill>}</div>
          <p className="mt-1 max-w-[70ch] whitespace-pre-line text-sm">{s.body}</p>
        </article>
      )) : <Notice tone="warn">This report has no structured sections.</Notice>}
      {Array.isArray(report.content.limitations) && (
        <article className="border-t border-border pt-3">
          <h3 className="text-sm font-semibold">Limitations</h3>
          <ul className="mt-1 list-disc pl-5 text-sm text-muted-foreground">{(report.content.limitations as string[]).map((l) => <li key={l}>{l}</li>)}</ul>
        </article>
      )}
      {Array.isArray(report.content.references) && report.content.references.length > 0 && (
        <article className="border-t border-border py-3">
          <h3 className="text-sm font-semibold">References</h3>
          <ul className="mt-1 flex flex-col gap-1 text-sm text-muted-foreground">
            {(report.content.references as { ref: string; title: string; source: string }[]).map((r) => <li key={r.ref}>[{r.ref}] {r.title}. {r.source}</li>)}
          </ul>
        </article>
      )}
      <FeedbackBox analysisId={report.analysis_id} />
    </Panel>
  );
}

export default function ReportsPage() {
  const { data, isPending, error } = useReports();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = data?.find((r) => r.id === (selectedId ?? data[0]?.id));

  return (
    <>
      <PageHeader title="Reports" description="Evidence-backed write-ups of completed analyses, with limitations and confidence stated." />
      {error && <Notice tone="error">{error.message}</Notice>}
      {isPending ? null : !data?.length ? (
        <Panel>
          <EmptyState icon={FileText} title="No reports yet">
            A report is created when an analysis finishes. Each statement is labelled by where it came from.
          </EmptyState>
          <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 border-t border-border pt-3 text-xs text-muted-foreground">
            {PROVENANCE.map(([k, v]) => <li key={k}><span className="font-medium text-foreground">{k}</span>: {v}</li>)}
          </ul>
        </Panel>
      ) : (
        <div className="grid gap-5 lg:grid-cols-[280px_minmax(0,1fr)]">
          <Panel title="All reports" flush>
            <ul>
              {data.map((r) => (
                <li key={r.id} className="border-t border-border first:border-t-0">
                  <button onClick={() => setSelectedId(r.id)} aria-current={selected?.id === r.id}
                    className="w-full px-4 py-2.5 text-left text-sm hover:bg-muted/60 aria-[current=true]:bg-primary/5">
                    <div className="font-medium">Report {r.id}</div>
                    <div className="text-xs text-muted-foreground">{formatDateTime(r.created_at)}</div>
                  </button>
                </li>
              ))}
            </ul>
          </Panel>
          {selected && <ReportView report={selected} />}
        </div>
      )}
    </>
  );
}
