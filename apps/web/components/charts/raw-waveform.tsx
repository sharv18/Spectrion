"use client";
import { useMemo } from "react";
import { Notice, Skeleton } from "@/components/kit";
import { PlotFrame, SERIES_COLORS } from "@/components/charts/plot-frame";
import { usePreview } from "@/lib/queries";
import type { Dataset } from "@/lib/api";

export function RawPreview({ d }: { d: Dataset }) {
  const ok = d.status === "validated";
  const { data, isPending, error } = usePreview(d.id, ok);
  const traces = useMemo(() => !data ? [] : data.channels.flatMap((c, i) => {
    const color = SERIES_COLORS[i % SERIES_COLORS.length];
    const base = { x: data.x, type: "scattergl" as const, mode: "lines" as const, line: { width: 1, color }, legendgroup: c.name };
    return data.decimated
      ? [{ ...base, y: c.y_max, name: c.name }, { ...base, y: c.y_min, name: c.name, showlegend: false }]
      : [{ ...base, y: c.y_max, name: c.name }];
  }), [data]);
  if (!ok) return <p className="rounded-sm border border-dashed border-input px-3 py-4 text-sm text-muted-foreground">No preview: this file did not pass validation.</p>;
  if (isPending) return <Skeleton className="h-[260px]" />;
  if (error) return <Notice tone="error">{error.message}</Notice>;
  return (
    <div>
      <PlotFrame data={traces} title="Raw waveform" xTitle={data.x_label} yTitle="Amplitude (signal units)" height={260} filename={`${d.name}-waveform`} />
      {data.decimated && <p className="text-xs text-muted-foreground">Showing the min and max of each bucket for {data.n_samples.toLocaleString()} samples, so spikes are kept.</p>}
    </div>
  );
}
