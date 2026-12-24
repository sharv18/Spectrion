"use client";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Notice, Panel } from "@/components/kit";
import { useEvents, useReview } from "@/lib/queries";
import type { Analysis } from "@/lib/api";

const STEP: Record<string, string> = {
  signal_intake: "Reading the file", signal_profiler: "Profiling the signal", acquisition_quality_separator: "Checking data quality",
  time_domain_specialist: "Measuring the waveform", frequency_domain_specialist: "Finding frequencies", statistical_specialist: "Running statistics",
  evidence_triangulator: "Comparing the results", scientific_claim_checker: "Verifying findings", anomaly_assessment: "Looking for anomalies",
  llm_report: "Writing the report", template_report: "Writing the report",
};

/** What a running analysis is doing, or the decision it is waiting for. */
export function RunStatus({ run }: { run: Analysis }) {
  const running = run.status === "running" || run.status === "queued";
  const events = useEvents(run.id, running);
  const review = useReview();
  const [note, setNote] = useState("");
  const evs = events.data ?? [];
  const current = [...evs].reverse().find((e) => e.type === "node_started" && STEP[e.node]);
  const reasons = ([...evs].reverse().find((e) => e.node === "confidence_check" && e.type === "route_decision")?.payload?.reasons as string[] | undefined) ?? [];

  if (running) {
    return (
      <div role="status" className="appear flex items-center gap-3 rounded-md border border-primary/40 bg-primary/5 px-4 py-3 text-sm">
        <svg viewBox="0 0 64 20" className="h-5 w-16 shrink-0" aria-hidden><path className="trace-loop" pathLength={1} d="M0 10h14l5-8 8 16 7-12 5 4h25" fill="none" stroke="var(--color-primary)" strokeWidth="2" /></svg>
        <span>{current ? STEP[current.node] : "Starting the analysis"}…</span>
      </div>
    );
  }
  if (run.status === "failed") return <Notice tone="error">This analysis could not be completed. Try running it again from the DSP Workbench.</Notice>;
  if (run.status !== "escalated") return null;
  return (
    <Panel title="Your review is needed">
      <div className="flex flex-col gap-3 text-sm">
        <p>The report is on hold because:</p>
        <ul className="list-disc pl-5 text-muted-foreground">{(reasons.length ? reasons : ["confidence is below the review threshold"]).map((r) => <li key={r}>{r}</li>)}</ul>
        <label htmlFor="note" className="font-medium">Note (optional)</label>
        <input id="note" value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} className="rounded-sm border border-input bg-background px-2.5 py-1.5 outline-none focus-visible:border-ring" />
        {review.isError && <Notice tone="error">{review.error.message}</Notice>}
        <div className="flex gap-2">
          <Button disabled={review.isPending} onClick={() => review.mutate({ id: run.id, decision: "accept", note })}>Accept results</Button>
          <Button variant="outline" disabled={review.isPending} onClick={() => review.mutate({ id: run.id, decision: "reject", note })}>Reject results</Button>
        </div>
      </div>
    </Panel>
  );
}
