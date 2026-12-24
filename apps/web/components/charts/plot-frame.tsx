"use client";
import { useEffect, useRef, useState } from "react";
import type { Config, Data, Layout } from "plotly.js";
import { Skeleton } from "@/components/kit";

type PlotlyLib = typeof import("plotly.js");
let plotlyPromise: Promise<PlotlyLib> | null = null;
/** Plotly is ~1 MB: load it once, only when a chart is first shown. */
const loadPlotly = () =>
  (plotlyPromise ??= import("plotly.js-cartesian-dist-min").then((m) => ((m as unknown as { default?: PlotlyLib }).default ?? m) as PlotlyLib));

export const SERIES_COLORS = ["#2446c7", "#b45309", "#166b4a", "#7a3e9d", "#55646f", "#b42318", "#0e7490", "#a16207"];

const FONT = { family: "var(--font-plex-sans), system-ui, sans-serif", size: 12, color: "#14202b" };

/** Themed Plotly wrapper. Axis titles are required so every chart carries units. */
export function PlotFrame({ data, title, xTitle, yTitle, height = 300, layout, filename }: {
  data: Data[]; title: string; xTitle: string; yTitle: string; height?: number; layout?: Partial<Layout>; filename?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const el = ref.current;
    if (!el) return;
    loadPlotly().then((Plotly) => {
      if (cancelled) return;
      const base: Partial<Layout> = {
        title: { text: title, x: 0, xanchor: "left", font: { ...FONT, size: 13 } },
        font: FONT, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)", height,
        margin: { l: 64, r: 16, t: 36, b: data.length > 1 ? 76 : 48 },
        xaxis: { title: { text: xTitle }, gridcolor: "#dfe5ea", zerolinecolor: "#cbd3da", linecolor: "#bcc6ce", automargin: true },
        yaxis: { title: { text: yTitle }, gridcolor: "#dfe5ea", zerolinecolor: "#cbd3da", linecolor: "#bcc6ce", automargin: true },
        legend: { orientation: "h", y: -0.3, yanchor: "top" }, hovermode: "x unified", colorway: SERIES_COLORS,
      };
      const config: Partial<Config> = {
        responsive: true, displaylogo: false, scrollZoom: true,
        modeBarButtonsToRemove: ["select2d", "lasso2d", "autoScale2d"],
        toImageButtonOptions: { format: "png", filename: filename ?? title.toLowerCase().replace(/\W+/g, "-"), scale: 2 },
      };
      Plotly.react(el, data, { ...base, ...layout }, config).then(() => !cancelled && setReady(true));
    });
    return () => { cancelled = true; };
  }, [data, title, xTitle, yTitle, height, layout, filename]);

  useEffect(() => {
    const el = ref.current;
    return () => { if (el) loadPlotly().then((P) => P.purge(el)); };
  }, []);

  return (
    <div className="relative" style={{ minHeight: height }}>
      {!ready && <Skeleton className="absolute inset-0" />}
      <div ref={ref} role="img" aria-label={title} />
    </div>
  );
}
