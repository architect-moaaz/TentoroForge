"use client";

// A custom chart (plan 2026-12-23 part I): an ECharts option its author wrote as JSON, cleaned and bound by the
// engine (backend visuals.py) and drawn over the answer's rows. JSON holds no code, the engine drops anything that
// would fetch from another host, and tooltips are drawn as text on the canvas, never as HTML.
import { useEffect, useRef, useState } from "react";
import type { Column } from "@/lib/data-studio";
import { SERIES } from "@/components/data-studio/charts";

/** A CSS colour (the Studio's are oklch) as rgb, which every part of ECharts can lighten and darken. */
function rgb(css: string): string {
  if (typeof document === "undefined") return css;
  const c = document.createElement("canvas"); c.width = c.height = 1;
  const x = c.getContext("2d"); if (!x) return css;
  x.fillStyle = "#000"; x.fillStyle = css; x.fillRect(0, 0, 1, 1);
  const [r, g, b] = x.getImageData(0, 0, 1, 1).data;
  return `rgb(${r}, ${g}, ${b})`;
}

function palette(el: HTMLElement): string[] {
  const st = getComputedStyle(el);
  return SERIES.map((v) => rgb(st.getPropertyValue(v.slice(4, -1)).trim() || "#4f46e5"));
}

export function CustomVisual({ option, columns, rows, compact = false }: {
  option: Record<string, unknown>; columns: Column[]; rows: unknown[][]; compact?: boolean;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    let chart: { setOption: (o: unknown, n?: boolean) => void; resize: () => void; dispose: () => void } | null = null;
    let gone = false;
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => chart?.resize());
    import("echarts").then((echarts) => {
      if (gone) return;
      try {
        chart = echarts.init(el, undefined, { renderer: "canvas" });
        const tip = option.tooltip && typeof option.tooltip === "object" ? { ...(option.tooltip as object), renderMode: "richText" } : undefined;
        chart.setOption({
          color: palette(el), textStyle: { fontFamily: "Inter, ui-sans-serif, system-ui, sans-serif" },
          ...option, ...(tip ? { tooltip: tip } : {}),
          dataset: { dimensions: columns.map((c) => c.key), source: rows },
        }, true);
        ro.observe(el);
        setProblem(null);
      } catch (e) { setProblem((e as Error).message || "This chart's settings could not be drawn."); }
    });
    return () => { gone = true; ro.disconnect(); chart?.dispose(); };
  }, [option, columns, rows]);
  return (
    <div>
      <div ref={box} role="img" aria-label={String((option.title as { text?: string } | undefined)?.text ?? "A custom chart")}
        style={{ height: compact ? 220 : 340 }} className="w-full" />
      {problem && <p className="mt-2 text-sm text-ds-bad">{problem}</p>}
    </div>
  );
}

/** A starting point bound to this answer's first grouping and first value. */
export function starter(columns: Column[]): string {
  const d = columns.find((c) => c.role === "dimension" || c.role === "column");
  const m = columns.find((c) => c.role === "measure") ?? columns.find((c) => c.kind === "money" || c.kind === "number");
  return JSON.stringify({
    tooltip: { trigger: "axis" }, xAxis: { type: "category" }, yAxis: {},
    series: [{ type: "bar", encode: { x: d?.label ?? "", y: m?.label ?? "" }, itemStyle: { borderRadius: [6, 6, 0, 0] } }],
  }, null, 2);
}
