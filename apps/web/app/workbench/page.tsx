"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { Check, Circle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Fields, Notice, PageHeader, Panel } from "@/components/kit";
import { useCreateAnalysis, useDatasets, useHealth } from "@/lib/queries";
import { cn } from "@/lib/utils";
import { DEFAULT_OBJECTIVE } from "@/lib/api";

const fieldCls = "w-full rounded-sm border border-input bg-background px-2.5 py-1.5 text-sm outline-none focus-visible:border-ring";

export default function WorkbenchPage() {
  const router = useRouter();
  const { data: allDatasets } = useDatasets();
  // The same file uploaded again appears once (newest first).
  const datasets = allDatasets && [...new Map([...allDatasets].reverse().map((d) => [`${d.filename}:${d.size_bytes}`, d])).values()].reverse();
  const { data: health } = useHealth();
  const create = useCreateAnalysis();
  const [datasetId, setDatasetId] = useState("");
  const [mode, setMode] = useState<"auto" | "controlled">("auto");
  const [touched, setTouched] = useState(false);
  const [deselected, setDeselected] = useState<Set<string>>(new Set());

  const dataset = datasets?.find((d) => d.id === datasetId);
  const engineReady = !!health?.features.dsp_engine && !!health?.features.workflow;
  const checks: [string, boolean][] = [
    ["Dataset selected", !!dataset],
    ["Analysis engine available", engineReady],
  ];
  const canRun = checks.every(([, ok]) => ok) && !create.isPending;

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setTouched(true);
    if (!canRun) return;
    const operations = mode === "controlled" ? (dataset?.operations ?? []).filter((o) => o.available && !deselected.has(o.id)).map((o) => o.id) : undefined;
    create.mutate({ dataset_id: datasetId, objective: DEFAULT_OBJECTIVE, mode, options: operations ? { operations } : {} }, { onSuccess: () => router.push("/analysis") });
  };

  return (
    <>
      <PageHeader title="DSP Workbench" description="Choose a signal and start an analysis." />
      <form onSubmit={submit} className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div className="flex flex-col gap-5">
          <Panel title="Signal">
            <label htmlFor="dataset" className="mb-1.5 block text-sm font-medium">Dataset</label>
            <select id="dataset" className={fieldCls} value={datasetId} onChange={(e) => { setDatasetId(e.target.value); setDeselected(new Set()); }}>
              <option value="">{datasets?.length === 0 ? "No datasets uploaded" : "Select a dataset"}</option>
              {datasets?.filter((d) => d.status === "validated").map((d) => <option key={d.id} value={d.id}>{d.filename}</option>)}
            </select>
            {touched && !dataset && <p className="mt-1.5 text-xs text-destructive">Select a dataset.</p>}
            {dataset && (
              <div className="mt-4">
                <Fields items={[
                  ["Format", dataset.format.toUpperCase()],
                  ["Sampling rate", dataset.metadata?.sample_rate_hz != null ? `${dataset.metadata.sample_rate_hz} Hz` : null],
                  ["Samples", dataset.metadata?.n_samples?.toLocaleString()],
                  ["Channels", dataset.metadata?.n_channels?.toString()],
                ]} />
              </div>
            )}
          </Panel>

          <Panel title="Processing mode">
            <div role="radiogroup" aria-label="Processing mode" className="grid gap-2 sm:grid-cols-2">
              {([
                ["auto", "Automatic", "The workflow chooses operations that fit the signal."],
                ["controlled", "Controlled", "You choose the operations; unsupported ones are hidden."],
              ] as const).map(([value, title, text]) => (
                <label key={value} className={cn("flex cursor-pointer flex-col gap-0.5 rounded-sm border border-input p-3 has-[:checked]:border-primary has-[:checked]:bg-primary/5")}>
                  <input type="radio" name="mode" className="sr-only" checked={mode === value} onChange={() => setMode(value)} />
                  <span className="text-sm font-medium">{title}</span>
                  <span className="text-xs text-muted-foreground">{text}</span>
                </label>
              ))}
            </div>
            {mode === "controlled" && (
              <div className="mt-4">
                {!dataset?.operations ? (
                  <p className="text-sm text-muted-foreground">Select a valid dataset to see the operations its signal supports.</p>
                ) : (
                  <>
                    <h3 className="mb-2 text-sm font-semibold">Operations</h3>
                    <ul className="grid gap-1.5 sm:grid-cols-2">
                      {dataset.operations.filter((o) => o.available).map((o) => (
                        <li key={o.id}>
                          <label className="flex cursor-pointer items-center gap-2 text-sm">
                            <input type="checkbox" checked={!deselected.has(o.id)}
                              onChange={() => setDeselected((prev) => { const n = new Set(prev); if (n.has(o.id)) n.delete(o.id); else n.add(o.id); return n; })} />
                            {o.label}
                          </label>
                        </li>
                      ))}
                    </ul>
                    {dataset.operations.some((o) => !o.available) && (
                      <details className="mt-3 text-xs text-muted-foreground">
                        <summary className="cursor-pointer">{dataset.operations.filter((o) => !o.available).length} operations are unavailable for this signal</summary>
                        <ul className="mt-1.5 flex flex-col gap-1">
                          {dataset.operations.filter((o) => !o.available).map((o) => <li key={o.id}><span className="font-medium text-foreground">{o.label}</span>: {o.reason}</li>)}
                        </ul>
                      </details>
                    )}
                  </>
                )}
              </div>
            )}
          </Panel>
        </div>

        <div className="flex flex-col gap-5 lg:sticky lg:top-6 lg:self-start">
          <Panel title="Ready to run?">
            <ul className="flex flex-col gap-2 text-sm">
              {checks.map(([label, ok]) => (
                <li key={label} className="flex items-center gap-2">
                  {ok ? <Check className="size-4 text-ok" aria-label="Done" /> : <Circle className="size-4 text-muted-foreground" aria-label="Pending" />}
                  <span className={ok ? "" : "text-muted-foreground"}>{label}</span>
                </li>
              ))}
            </ul>
            {!engineReady && health && <div className="mt-3"><Notice tone="warn">Analysis is not available right now. Try again in a moment.</Notice></div>}
            {create.isError && <div className="mt-3"><Notice tone="error">{create.error.message}</Notice></div>}
            <Button type="submit" className="mt-4 w-full" size="lg" disabled={create.isPending}>
              {create.isPending ? "Starting…" : "Run analysis"}
            </Button>
          </Panel>
        </div>
      </form>
    </>
  );
}
