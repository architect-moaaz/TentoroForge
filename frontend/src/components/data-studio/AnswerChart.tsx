"use client";
// An answer drawn the way the engine picked (`query.pick_chart`): one number,
// bars for a few categories, a line over time, else a table — plus the answer
// said in one sentence. Plain elements and one SVG — no chart library, so it
// draws the same here, on a board, on a link and in every export.

import { Fragment, useState } from "react";
import { ChevronRight } from "lucide-react";
import { comparison, sayAnswer, show, toneOf, type Analysis, type Answer, type ColourRule, type Column, type MapData, type MatrixData, type MatrixLine } from "@/lib/data-studio";
import { CustomVisual } from "@/components/data-studio/CustomVisual";
import { Combo, Funnel, Kpi, MapDots, Scatter, SeriesLine, Stacked, TONE, TONE_SOFT, Treemap, Waterfall, type Picked } from "@/components/data-studio/charts";
import { BoxPlot, Breakdown, Bullet, Calendar, Cards, Gantt, Gauge, Graph, Histogram, Regions, Ring, Sankey, Sunburst, Tree, WordCloud } from "@/components/data-studio/charts-more";

const MAX_BARS = 12;

/** The answer in words, its figures set as figures. */
export function Sentence({ answer, size = "lg" }: { answer: Pick<Answer, "chart" | "columns" | "rows" | "query">; size?: "lg" | "sm" }) {
  const parts = sayAnswer(answer);
  return (
    <p className={size === "lg"
      ? "text-[22px] font-semibold leading-snug tracking-[-0.012em] text-ds-ink sm:text-[26px]"
      : "text-sm font-medium leading-snug text-ds-ink"}>
      {parts.map((p, i) => (typeof p === "string" ? <span key={i}>{p}</span>
        : <span key={i} className="whitespace-nowrap tabular-nums text-ds-act">{p.n}</span>))}
    </p>
  );
}

export function AnswerChart({ chart, columns, rows, compact = false, rules, onPick, analysis, trend = false, map, matrix, visual }: {
  chart: string; columns: Column[]; rows: unknown[][]; compact?: boolean; rules?: ColourRule[];
  /** Trend, forecast and unusual points of an answer over time; `trend` draws the trend line. */
  analysis?: Analysis; trend?: boolean;
  /** A bar, slice, block, dot or row was clicked (board click-to-filter, drill). */
  onPick?: (p: Picked) => void;
  /** Countries placed (a bubble map of one place grouping). */
  map?: MapData;
  /** Nested rows with subtotals, a column per value across, a grand total. */
  matrix?: MatrixData;
  /** A custom chart's ECharts option, cleaned and bound by the engine. */
  visual?: Record<string, unknown>;
}) {
  const dims = columns.map((c, i) => [c, i] as const).filter(([c]) => c.role === "dimension");
  const measures = columns.map((c, i) => [c, i] as const).filter(([c]) => c.role === "measure");
  if (!rows.length) {
    return <p className="py-8 text-sm text-ds-ink-2">Nothing matches. Try a longer period, or fewer conditions.</p>;
  }
  const one = dims.length === 1 && measures.length === 1;
  const p = { columns, rows, compact, onPick };
  if (chart === "matrix" && matrix) return <Matrix m={matrix} compact={compact} rules={rules} onPick={onPick} />;
  if (chart === "custom" && visual) return <CustomVisual option={visual} columns={columns} rows={rows} compact={compact} />;
  if (chart === "regions" && map?.points.length && measures.length) return <Regions map={map} m={measures[0][0]} d={dims[0]?.[0]} compact={compact} onPick={onPick} />;
  if (chart === "map" && map?.points.length && measures.length) return <BubbleMap map={map} m={measures[0][0]} compact={compact} />;
  if (chart === "map") return <MapDots {...p} />;
  if (chart === "kpi" && measures.length && !dims.length) return <Kpi columns={columns} rows={rows} rules={rules} compact={compact} />;
  if (chart === "gauge" && measures.length && !dims.length) return <Gauge {...p} rules={rules} />;
  if (chart === "ring" && measures.length && !dims.length) return <Ring {...p} rules={rules} />;
  if (chart === "cards" && measures.length && !dims.length) return <Cards {...p} rules={rules} />;
  if (chart === "bullet" && measures.length && dims.length <= 1 && columns.some((c) => c.key.endsWith("__target"))) return <Bullet {...p} rules={rules} />;
  if (chart === "histogram" && dims.length === 1 && dims[0][0].kind === "range") return <Histogram {...p} />;
  if (chart === "boxplot" && columns.some((c) => c.spread === "median")) return <BoxPlot {...p} />;
  if (chart === "gantt") return <Gantt {...p} />;
  if (dims.length >= 1 && measures.length === 1 && !dims.some(([c]) => c.kind === "range")) {
    if (chart === "sankey" && dims.length >= 2) return <Sankey {...p} />;
    if (chart === "sunburst") return <Sunburst {...p} />;
    if (chart === "tree") return <Tree {...p} />;
    if (chart === "breakdown") return <Breakdown {...p} />;
    if (chart === "graph" && dims.length === 2) return <Graph {...p} />;
    if (chart === "calendar" && dims[0][0].bucket === "day") return <Calendar {...p} />;
    if (chart === "wordcloud" && one) return <WordCloud {...p} />;
  }
  if ((chart === "line" || chart === "area") && dims.length === 2 && measures.length === 1) return <SeriesLine {...p} area={chart === "area"} />;
  if (chart === "stacked" && dims.length === 2 && measures.length === 1) return <Stacked {...p} />;
  if (chart === "heatmap" && dims.length === 2 && measures.length === 1) return <Pivot columns={columns} rows={rows} di={[dims[0][1], dims[1][1]]} mi={measures[0][1]} heat />;
  if (chart === "combo" && dims.length === 1 && measures.length >= 2) return <Combo {...p} />;
  if (chart === "scatter" && measures.length >= 2) return <Scatter {...p} />;
  if (chart === "funnel" && one) return <Funnel {...p} />;
  if (chart === "treemap" && one) return <Treemap {...p} />;
  if (chart === "waterfall" && one) return <Waterfall {...p} />;
  if (chart === "number" && measures.length) {
    const [m, i] = measures[0];
    const moved = comparison(columns, rows[0], m.key);
    return (
      <div className={compact ? "py-1" : "py-3"}>
        <div className={`font-semibold leading-none tracking-[-0.03em] text-ds-ink tabular-nums ${compact ? "text-4xl" : "text-6xl"}`}>{show(rows[0][i], m.kind)}</div>
        <div className="mt-3 text-sm text-ds-ink-2">{m.label}</div>
        {moved && (
          <div className="mt-2 flex flex-wrap items-baseline gap-x-2 text-sm text-ds-ink-2" data-testid="compare">
            <span className={`font-semibold tabular-nums ${moved.pct === null ? "text-ds-ink-2" : "text-ds-act"}`}>
              {moved.pct !== null && (moved.pct > 0 ? "▲ " : moved.pct < 0 ? "▼ " : "")}{moved.change}
            </span>
            <span>{moved.against}{moved.before !== null && moved.before !== undefined ? ` (${show(moved.before, moved.kind)})` : ""}</span>
          </div>
        )}
      </div>
    );
  }
  if ((chart === "bar" || chart === "line" || chart === "area" || chart === "donut") && dims.length && measures.length) {
    const [d, di] = dims[0];
    const [m, mi] = measures[0];
    const before = columns.findIndex((c) => c.role === "compare" && c.key === `${m.key}__prev`);
    if (chart === "donut") return rows.length <= 6 && rows.length >= 2
      ? <Donut d={d} di={di} m={m} mi={mi} rows={rows} compact={compact} />
      : <Bars d={d} di={di} m={m} mi={mi} rows={rows} compact={compact} />;      // too many parts for a ring: bars say it better
    if (chart === "bar") {
      const chg = columns.findIndex((c) => c.role === "compare" && c.key === `${m.key}__change`);
      const target = columns.findIndex((c) => c.role === "compare" && c.key === `${m.key}__target`);
      return <Bars d={d} di={di} m={m} mi={mi} rows={rows} compact={compact} before={before >= 0 ? before : undefined}
        change={chg >= 0 && before >= 0 ? chg : undefined} target={target >= 0 ? Number(rows[0][target]) : undefined} rules={rules} onPick={onPick} />;
    }
    return <Line d={d} di={di} m={m} mi={mi} rows={rows} compact={compact} before={before >= 0 ? before : undefined} area={chart === "area"} onPick={onPick}
      analysis={analysis} trendOn={trend} />;
  }
  if (dims.length === 2 && measures.length === 1 && chart === "table") {
    return <Pivot columns={columns} rows={rows} di={[dims[0][1], dims[1][1]]} mi={measures[0][1]} />;
  }
  return <AnswerTable columns={columns} rows={rows} rules={rules} onPick={onPick} />;
}

/** Countries as bubbles on a world grid. There is no map service and no map file: each country is a point at its middle,
 *  so this shows where and how much, not borders. The list under it is the same numbers in words. */
function BubbleMap({ map, m, compact }: { map: MapData; m: Column; compact: boolean }) {
  const top = Math.max(...map.points.map((p) => p.value), 1);
  const x = (lng: number) => lng + 180;
  const y = (lat: number) => 90 - lat;
  const r = (v: number) => 2 + 9 * Math.sqrt(Math.max(v, 0) / top);
  const biggest = map.points.slice(0, 5).map((p) => p.code);
  return (
    <figure className="space-y-3">
      <svg role="img" aria-label={`${m.label} by country`} viewBox="0 0 360 180" className="w-full rounded-xl bg-ds-wash">
        {[-60, -30, 0, 30, 60].map((lat) => <line key={lat} x1={0} x2={360} y1={y(lat)} y2={y(lat)} className={lat === 0 ? "stroke-ds-line" : "stroke-ds-line/50"} strokeWidth={0.4} />)}
        {[-150, -120, -90, -60, -30, 0, 30, 60, 90, 120, 150].map((lng) => <line key={lng} y1={0} y2={180} x1={x(lng)} x2={x(lng)} className={lng === 0 ? "stroke-ds-line" : "stroke-ds-line/50"} strokeWidth={0.4} />)}
        {[...map.points].reverse().map((p) => (
          <g key={p.code}>
            <circle cx={x(p.lng)} cy={y(p.lat)} r={r(p.value)} className="fill-ds-act/35 stroke-ds-act" strokeWidth={0.6}><title>{`${p.name}: ${show(p.value, m.kind)}`}</title></circle>
            {biggest.includes(p.code) && !compact && <text x={x(p.lng)} y={y(p.lat) - r(p.value) - 1.5} textAnchor="middle" className="fill-ds-ink-2" style={{ fontSize: 5 }}>{p.name}</text>}
          </g>
        ))}
      </svg>
      {!compact && (
        <ul className="grid grid-cols-1 gap-x-6 gap-y-1 text-[13px] text-ds-ink-2 sm:grid-cols-2">
          {map.points.slice(0, 10).map((p) => <li key={p.code} className="flex justify-between gap-3"><span>{p.name}</span><span className="tabular-nums text-ds-ink">{show(p.value, m.kind)}</span></li>)}
        </ul>
      )}
      {map.unplaced.length > 0 && <figcaption className="text-[12px] text-ds-ink-3">Not shown on the map, because they are not countries I know: {map.unplaced.join(", ")}.</figcaption>}
    </figure>
  );
}

/** A matrix: row groupings nested (a group opens and closes), a column per value across with a total column, each
 *  group's subtotal on its own line and the grand total last. The totals are the data's own (GROUPING SETS), so an
 *  average's subtotal is the average of its records, never the sum of the averages shown. */
function Matrix({ m, compact, rules, onPick }: { m: MatrixData; compact: boolean; rules?: ColourRule[]; onPick?: (p: Picked) => void }) {
  const [shut, setShut] = useState<Set<string>>(new Set());
  const key = (at: unknown[]) => JSON.stringify(at);
  const hidden = (ln: MatrixLine) => ln.at.some((_, i) => i < ln.at.length - 1 && shut.has(key(ln.at.slice(0, i + 1))));
  const toggle = (at: unknown[]) => setShut((s) => { const n = new Set(s); const k = key(at); if (n.has(k)) n.delete(k); else n.add(k); return n; });
  const many = m.values.length > 1;
  const across = m.across;
  // a click picks the line's row groups, and the column the cell sits under (none for a total)
  const picked = (at: unknown[], head?: number): Picked | null => {
    const col = head !== undefined && across ? across : m.rows[at.length - 1];
    if (!col) return null;
    const groups = at.map((v, i) => ({ field: m.rows[i].key, value: v }));
    if (head !== undefined && across) groups.push({ field: across.key, value: m.heads[head] });
    return { column: col, value: head !== undefined && across ? m.heads[head] : at[at.length - 1], row: [], at: groups,
             deeper: head === undefined && at.length < m.rows.length };
  };
  const cell = (v: unknown, c: Column, strong = false, at?: unknown[], head?: number) => {
    const tone = toneOf(rules, c.key, v);
    const p = onPick && at ? picked(at, head) : null;
    return (
      <td className={`whitespace-nowrap px-3 ${compact ? "py-1" : "py-1.5"} text-right ${strong ? "font-semibold" : ""} ${tone ? TONE[tone] : "text-ds-ink"} ${p ? "cursor-pointer hover:bg-ds-act-soft" : ""}`}
        onClick={p ? () => onPick!(p) : undefined}>
        {v === null || v === undefined ? <span className="text-ds-ink-3">—</span> : show(v, c.kind)}
      </td>
    );
  };
  const cells = (line: { cells: (unknown[] | null)[]; all: unknown[] | null; at?: unknown[] }, strong: boolean) => (
    <>
      {across && line.cells.map((c, h) => m.values.map((v, j) => <Fragment key={`${h}.${j}`}>{cell(c?.[j], v, strong, line.at, h)}</Fragment>))}
      {m.values.map((v, j) => <Fragment key={`all.${j}`}>{cell(line.all?.[j], v, true, line.at)}</Fragment>)}
    </>
  );
  const th = "whitespace-nowrap px-3 py-2 text-xs font-semibold text-ds-ink-2";
  return (
    <figure className="space-y-2">
      <div className="max-h-[70vh] overflow-auto rounded-xl border border-ds-line">
        <table className="w-full text-sm tabular-nums">
          <thead className="sticky top-0 bg-ds-wash">
            <tr>
              <th scope="col" rowSpan={many && across ? 2 : 1} className={`${th} text-left`}>{m.rows.map((r) => r.label).join(" › ")}</th>
              {across && m.heads.map((h, i) => (
                <th key={i} scope="colgroup" colSpan={m.values.length} className={`${th} text-right`}>{show(h, across.kind)}</th>
              ))}
              {across ? <th scope="colgroup" colSpan={m.values.length} className={`${th} text-right text-ds-ink`}>Total</th>
                : m.values.map((v) => <th key={v.key} scope="col" className={`${th} text-right`}>{v.label}</th>)}
            </tr>
            {many && across && (
              <tr>
                {[...m.heads, "total"].map((_, h) => m.values.map((v) => (
                  <th key={`${h}.${v.key}`} scope="col" className={`${th} text-right font-medium`}>{v.label}</th>
                )))}
              </tr>
            )}
          </thead>
          <tbody className="divide-y divide-ds-line">
            {m.lines.filter((ln) => !hidden(ln)).map((ln) => {
              const open = !shut.has(key(ln.at));
              const name = show(ln.at[ln.at.length - 1], m.rows[ln.level - 1]?.kind ?? "text");
              return (
                <tr key={key(ln.at)} className={ln.total ? "bg-ds-wash/50" : "hover:bg-ds-wash/60"}>
                  <th scope="row" className={`whitespace-nowrap px-3 ${compact ? "py-1" : "py-1.5"} text-left ${ln.total ? "font-semibold text-ds-ink" : "font-normal text-ds-ink"}`}
                    style={{ paddingLeft: `${0.75 + (ln.level - 1) * 1.25}rem` }}>
                    {ln.total ? (
                      <button type="button" onClick={() => toggle(ln.at)} aria-expanded={open} className="inline-flex items-center gap-1 hover:text-ds-act">
                        <ChevronRight className={`h-3.5 w-3.5 transition-transform ${open ? "rotate-90" : ""}`} aria-hidden="true" />{name}
                      </button>
                    ) : onPick ? (
                      <button type="button" onClick={() => { const p = picked(ln.at); if (p) onPick(p); }} className="hover:text-ds-act hover:underline">{name}</button>
                    ) : name}
                  </th>
                  {cells(ln, ln.total)}
                </tr>
              );
            })}
            <tr className="border-t-2 border-ds-line bg-ds-wash">
              <th scope="row" className="px-3 py-2 text-left font-semibold text-ds-ink">Grand total</th>
              {cells(m.grand, true)}
            </tr>
          </tbody>
        </table>
      </div>
      {(m.cut || m.heads_cut) && <figcaption className="text-[13px] text-ds-ink-2">Only part of it is shown. Filter it, or group by fewer things.</figcaption>}
    </figure>
  );
}

/** Two groupings and one value as a cross-table: the first down, the second across, totals at the ends. As a heat
 *  map the cells are coloured strongly enough to read the pattern before the figures. */
function Pivot({ columns, rows, di, mi, heat = false }: { columns: Column[]; rows: unknown[][]; di: [number, number]; mi: number; heat?: boolean }) {
  const [a, b] = [columns[di[0]], columns[di[1]]];
  const m = columns[mi];
  const key = (v: unknown) => (v === null || v === undefined ? "" : String(v));
  const downs = Array.from(new Set(rows.map((r) => key(r[di[0]]))));
  const acrosses = Array.from(new Set(rows.map((r) => key(r[di[1]])))).slice(0, 24);
  const cell = new Map(rows.map((r) => [`${key(r[di[0]])}\u0000${key(r[di[1]])}`, Number(r[mi]) || 0]));
  const adds = m.kind !== "percent" && !/^(Average|Middle|Smallest|Largest)/.test(m.label);
  const sum = (xs: number[]) => xs.reduce((x, y) => x + y, 0);
  const max = Math.max(1, ...Array.from(cell.values()));
  // one way of writing figures in the whole table: two places when any value has them
  const places = m.kind === "money" || Array.from(cell.values()).some((v) => !Number.isInteger(v));
  const fig = (v: number) => (places && m.kind !== "percent"
    ? v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : show(v, m.kind));
  return (
    <figure className="space-y-2">
      <div className="overflow-x-auto rounded-xl border border-ds-line">
        <table className="w-full text-sm tabular-nums">
          <thead className="bg-ds-wash">
            <tr>
              <th scope="col" className="whitespace-nowrap px-3 py-2.5 text-left text-xs font-semibold text-ds-ink-2">{a.label} \ {b.label}</th>
              {acrosses.map((x) => <th key={x} scope="col" className="whitespace-nowrap px-3 py-2.5 text-right text-xs font-semibold text-ds-ink-2">{show(x || null, b.kind)}</th>)}
              {adds && <th scope="col" className="whitespace-nowrap px-3 py-2.5 text-right text-xs font-semibold text-ds-ink">Total</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-ds-line">
            {downs.map((y) => {
              const vals = acrosses.map((x) => cell.get(`${y}\u0000${x}`));
              return (
                <tr key={y} className="hover:bg-ds-wash/60">
                  <th scope="row" className="whitespace-nowrap px-3 py-2 text-left font-medium text-ds-ink">{show(y || null, a.kind)}</th>
                  {vals.map((v, i) => (
                    <td key={i} className={`whitespace-nowrap px-3 py-2 text-right ${heat && v && v / max > 0.55 ? "text-white" : "text-ds-ink"}`}
                      style={v ? { backgroundColor: `color-mix(in oklab, var(--ds-act) ${Math.round((v / max) * (heat ? 92 : 22))}%, transparent)` } : undefined}>
                      {v === undefined ? <span className="text-ds-ink-3">—</span> : fig(v)}
                    </td>
                  ))}
                  {adds && <td className="whitespace-nowrap px-3 py-2 text-right font-semibold text-ds-ink">{fig(sum(vals.map((v) => v ?? 0)))}</td>}
                </tr>
              );
            })}
          </tbody>
          {adds && (
            <tfoot className="border-t-2 border-ds-line bg-ds-wash/60">
              <tr>
                <th scope="row" className="px-3 py-2 text-left font-semibold text-ds-ink">Total</th>
                {acrosses.map((x) => <td key={x} className="px-3 py-2 text-right font-semibold text-ds-ink">{fig(sum(downs.map((y) => cell.get(`${y}\u0000${x}`) ?? 0)))}</td>)}
                <td className="px-3 py-2 text-right font-semibold text-ds-ink">{fig(sum(Array.from(cell.values())))}</td>
              </tr>
            </tfoot>
          )}
        </table>
      </div>
      <figcaption className="text-xs text-ds-ink-3">{m.label} by {a.label.toLowerCase()} and {b.label.toLowerCase()}</figcaption>
    </figure>
  );
}

function Bars({ d, di, m, mi, rows, compact, before, change, target, rules, onPick }: {
  d: Column; di: number; m: Column; mi: number; rows: unknown[][]; compact: boolean; before?: number; change?: number;
  target?: number; rules?: ColourRule[]; onPick?: (p: Picked) => void;
}) {
  const [all, setAll] = useState(false);
  const vals = rows.map((r) => Number(r[mi]) || 0);
  const earlier = before === undefined ? [] : rows.map((r) => (typeof r[before] === "number" ? (r[before] as number) : null));
  const hasTarget = target !== undefined && Number.isFinite(target);
  const max = Math.max(1, ...vals, ...earlier.map((v) => v ?? 0), hasTarget ? target! : 0);
  // the leaders are lit; when every bar is level, all of them are
  const best = Math.max(...vals);
  const level = vals.every((v) => v === best);
  const shown = all ? rows : rows.slice(0, MAX_BARS);
  return (
    <figure aria-label={`${m.label} by ${d.label}`} className="space-y-2">
      <div className={compact ? "space-y-1.5" : "space-y-2"}>
        {shown.map((r, k) => {
          const lead = vals[k] === best && !level;
          const was = earlier[k];
          const pct = change !== undefined && typeof r[change] === "number" ? (r[change] as number) : null;
          return (
            <div key={k} className={`grid items-center gap-3 text-sm ${before === undefined
              ? (compact ? "grid-cols-[minmax(0,110px)_minmax(0,1fr)_auto]" : "grid-cols-[minmax(0,180px)_minmax(0,1fr)_auto]")
              : (compact ? "grid-cols-[minmax(0,110px)_minmax(0,1fr)_auto_auto]" : "grid-cols-[minmax(0,180px)_minmax(0,1fr)_auto_auto]")}`}>
              {onPick ? (
                <button type="button" onClick={() => onPick({ column: d, value: r[di], row: r })} title={String(r[di] ?? "")}
                  className={`truncate text-left hover:text-ds-act hover:underline ${lead ? "font-medium text-ds-ink" : "text-ds-ink-2"}`}>{show(r[di], d.kind)}</button>
              ) : <span className={`truncate ${lead ? "font-medium text-ds-ink" : "text-ds-ink-2"}`} title={String(r[di] ?? "")}>{show(r[di], d.kind)}</span>}
              <div className={`relative ${compact ? "h-4" : "h-6"} overflow-hidden rounded-md bg-ds-wash ${onPick ? "cursor-pointer" : ""}`}
                onClick={onPick ? () => onPick({ column: d, value: r[di], row: r }) : undefined}>
                <div className={`ds-grow h-full rounded-md ${lead || level ? "bg-ds-act" : "bg-ds-rest"}`}
                  style={{ width: `${Math.max(1.5, (vals[k] / max) * 100)}%`, animationDelay: `${Math.min(k, 10) * 35}ms`,
                    ...(toneOf(rules, m.key, r[mi]) ? { background: TONE[toneOf(rules, m.key, r[mi])!] } : {}) }} />
                {hasTarget && <span aria-hidden="true" data-testid="target-mark" className="absolute inset-y-0 border-l-2 border-dashed border-ds-ink"
                  style={{ left: `${Math.min(100, (target! / max) * 100)}%` }} />}
                {was !== null && was !== undefined && (
                  <span aria-hidden="true" data-testid="earlier-mark" title={`Before: ${show(was, m.kind)}`}
                    className="absolute inset-y-0 w-0.5 bg-ds-ink" style={{ left: `calc(${Math.min(100, (was / max) * 100)}% - 1px)` }} />
                )}
              </div>
              <span className={`tabular-nums ${lead ? "font-semibold text-ds-ink" : "text-ds-ink-2"}`}>{show(r[mi], m.kind)}</span>
              {before !== undefined && (
                <span className="min-w-[7.5rem] text-right text-xs tabular-nums text-ds-ink-2" data-testid="compare-row">
                  {pct === null ? "no earlier figure" : <><span className="font-medium text-ds-ink">{pct > 0 ? "▲ +" : pct < 0 ? "▼ " : ""}{pct.toLocaleString(undefined, { maximumFractionDigits: 1 })}%</span> was {show(was, m.kind)}</>}
                </span>
              )}
            </div>
          );
        })}
      </div>
      <figcaption className="flex flex-wrap items-center gap-3 pt-1 text-xs text-ds-ink-3">
        <span>{m.label} by {d.label.toLowerCase()}</span>
        {before !== undefined && <span className="inline-flex items-center gap-1.5"><span aria-hidden="true" className="inline-block h-3 w-0.5 bg-ds-ink" />the earlier period</span>}
        {hasTarget && <span className="inline-flex items-center gap-1.5"><span aria-hidden="true" className="inline-block h-3 border-l-2 border-dashed border-ds-ink" />target {show(target, m.kind)}, met by {vals.filter((v) => v >= target!).length} of {vals.length}</span>}
        {rows.length > MAX_BARS && (
          <button type="button" onClick={() => setAll(!all)} className="font-medium text-ds-act hover:underline">
            {all ? "Show the top 12" : `Show all ${rows.length}`}
          </button>
        )}
      </figcaption>
    </figure>
  );
}

const DONUT = ["var(--ds-act)", "var(--ds-rest)", "var(--ds-ink-3)", "var(--ds-warn)", "var(--ds-good)", "var(--ds-line)"];

/** Parts of a whole: up to six slices of one ring, each named with its figure. */
function Donut({ d, di, m, mi, rows, compact }: { d: Column; di: number; m: Column; mi: number; rows: unknown[][]; compact: boolean }) {
  const vals = rows.map((r) => Math.max(0, Number(r[mi]) || 0));
  const total = vals.reduce((a, b) => a + b, 0);
  if (!total) return <AnswerTable columns={[d, m]} rows={rows.map((r) => [r[di], r[mi]])} />;
  const R = 15.9155;           // a circle whose circumference is 100, so a slice's length is its percentage
  let at = 0;
  return (
    <figure aria-label={`${m.label} by ${d.label}`} className={`flex flex-wrap items-center ${compact ? "gap-4" : "gap-8"}`}>
      <svg viewBox="0 0 42 42" role="img" aria-label={rows.map((r, k) => `${show(r[di], d.kind)} ${Math.round((vals[k] / total) * 100)}%`).join(", ")}
        className={compact ? "h-28 w-28" : "h-44 w-44"}>
        <circle cx="21" cy="21" r={R} fill="none" stroke="var(--ds-wash)" strokeWidth="6" />
        {vals.map((v, k) => {
          const len = (v / total) * 100;
          const el = (
            <circle key={k} cx="21" cy="21" r={R} fill="none" stroke={DONUT[k % DONUT.length]} strokeWidth="6"
              strokeDasharray={`${Math.max(0, len - (vals.length > 1 ? 0.6 : 0))} ${100 - len + (vals.length > 1 ? 0.6 : 0)}`} strokeDashoffset={25 - at}>
              <title>{`${show(rows[k][di], d.kind)}: ${show(rows[k][mi], m.kind)}`}</title>
            </circle>
          );
          at += len;
          return el;
        })}
      </svg>
      <ul className="min-w-0 flex-1 space-y-1.5 text-sm">
        {rows.map((r, k) => (
          <li key={k} className="flex items-center gap-2.5">
            <span aria-hidden="true" className="h-3 w-3 shrink-0 rounded-sm" style={{ backgroundColor: DONUT[k % DONUT.length] }} />
            <span className="min-w-0 flex-1 truncate text-ds-ink-2">{show(r[di], d.kind)}</span>
            <span className="tabular-nums text-ds-ink">{show(r[mi], m.kind)}</span>
            <span className="w-10 text-right tabular-nums text-ds-ink-3">{Math.round((vals[k] / total) * 100)}%</span>
          </li>
        ))}
      </ul>
    </figure>
  );
}

function Line({ d, di, m, mi, rows, compact, before, area = false, onPick, analysis, trendOn = false }: {
  d: Column; di: number; m: Column; mi: number; rows: unknown[][]; compact: boolean; before?: number; area?: boolean; onPick?: (p: Picked) => void;
  analysis?: Analysis; trendOn?: boolean;
}) {
  const vals = rows.map((r) => Number(r[mi]) || 0);
  const earlier = before === undefined ? [] : rows.map((r) => (typeof r[before] === "number" ? (r[before] as number) : null));
  // the forecast goes on past the last point, as a lighter line inside its band (plan …-beyond.md part D)
  const ahead = analysis?.forecast ?? [];
  const n = vals.length + ahead.length;
  const w = 640, h = compact ? 160 : 240, padX = 6, padY = 14;
  const max = Math.max(1, ...vals, ...earlier.map((v) => v ?? 0), ...ahead.map((f) => f.hi)) * 1.15;   // headroom, so a flat run reads as a line
  const step = n > 1 ? (w - padX * 2) / (n - 1) : 0;
  const x = (k: number) => padX + k * step;
  const y = (v: number) => h - padY - (Math.max(0, v) / max) * (h - padY * 2);
  const pts = vals.map((v, k) => `${x(k)},${y(v)}`).join(" ");
  const earlierPts = earlier.map((v, k) => (v === null ? null : `${x(k)},${y(v)}`)).filter(Boolean).join(" ");
  const shape = `${x(0)},${h - padY} ${pts} ${x(vals.length - 1)},${h - padY}`;
  const last = vals.length - 1;
  const mid = Math.floor(last / 2);
  const label = (k: number) => String(rows[k][di] ?? "");
  const odd = new Map((analysis?.unusual ?? []).map((u) => [u.at, u]));
  // the trend, drawn over the finished periods it was worked out from
  const t = trendOn && analysis?.trend ? analysis.trend : null;
  const ti = t ? rows.map((_, k) => analysis!.periods.indexOf(label(k))).filter((i) => i >= 0) : [];
  const tAt = (pi: number) => (t ? t.start + (t.end - t.start) * (pi / Math.max(1, analysis!.periods.length - 1)) : 0);
  const rowOf = (pi: number) => rows.findIndex((_, k) => label(k) === analysis!.periods[pi]);
  const trendPts = t && ti.length > 1 ? [ti[0], ti[ti.length - 1]].map((pi) => `${x(rowOf(pi))},${y(tAt(pi))}`).join(" ") : "";
  const fx = (j: number) => x(vals.length + j);
  const band = ahead.length ? [`${x(last)},${y(vals[last])}`, ...ahead.map((f, j) => `${fx(j)},${y(f.hi)}`),
    ...ahead.map((f, j) => `${fx(j)},${y(f.lo)}`).reverse()].join(" ") : "";
  return (
    <figure aria-label={`${m.label} over ${d.label}`}>
      <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className={`${compact ? "h-40" : "h-60"} w-full overflow-visible`} role="img"
        aria-label={`${m.label} from ${show(rows[0][di], d.kind)} to ${show(rows[last][di], d.kind)}`}>
        {[0.25, 0.5, 0.75].map((f) => (
          <line key={f} x1={0} x2={w} y1={y(max * f)} y2={y(max * f)} className="stroke-ds-line" strokeWidth={1} vectorEffect="non-scaling-stroke" />
        ))}
        <polygon points={shape} className={area ? "fill-ds-act/40" : "fill-ds-act/10"} />
        {band && <polygon points={band} className="fill-ds-act/10" data-testid="forecast-band" />}
        {ahead.length > 0 && <polyline points={[`${x(last)},${y(vals[last])}`, ...ahead.map((f, j) => `${fx(j)},${y(f.value)}`)].join(" ")} fill="none"
          className="stroke-ds-act" strokeWidth={2} strokeDasharray="2 4" strokeLinecap="round" vectorEffect="non-scaling-stroke" />}
        {earlierPts && <polyline points={earlierPts} fill="none" className="stroke-ds-ink-3" strokeWidth={2} strokeDasharray="5 4" strokeLinejoin="round" vectorEffect="non-scaling-stroke" data-testid="earlier-line" />}
        {trendPts && <polyline points={trendPts} fill="none" stroke="var(--ds-s3)" strokeWidth={2} strokeDasharray="8 5" vectorEffect="non-scaling-stroke" data-testid="trend-line" />}
        <polyline points={pts} fill="none" className="stroke-ds-act" strokeWidth={2.5} strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
        {vals.map((v, k) => {
          const u = odd.get(label(k));
          return (
            <g key={k}>
              {u && <circle cx={x(k)} cy={y(v)} r={8} fill="none" stroke={u.high ? "var(--ds-warn)" : "var(--ds-bad)"} strokeWidth={2} vectorEffect="non-scaling-stroke" data-testid="unusual-mark" />}
              <circle cx={x(k)} cy={y(v)} r={k === last ? 4.5 : 2.5} className={`${k === last ? "fill-ds-act" : "fill-ds-paper stroke-ds-act"} ${onPick ? "cursor-pointer" : ""}`}
                strokeWidth={1.5} vectorEffect="non-scaling-stroke" onClick={onPick ? () => onPick({ column: d, value: rows[k][di], row: rows[k] }) : undefined}>
                <title>{`${show(rows[k][di], d.kind)}: ${show(rows[k][mi], m.kind)}${u ? ` (unusually ${u.high ? "high" : "low"}; usually about ${show(Math.round(u.usual * 100) / 100, m.kind)})` : ""}`}</title>
              </circle>
            </g>
          );
        })}
        {ahead.map((f, j) => (
          <circle key={`f${j}`} cx={fx(j)} cy={y(f.value)} r={2.5} className="fill-ds-paper stroke-ds-act" strokeWidth={1.5} vectorEffect="non-scaling-stroke">
            <title>{`${f.at}, forecast: ${show(Math.round(f.value * 100) / 100, m.kind)} (likely ${show(Math.round(f.lo * 100) / 100, m.kind)} to ${show(Math.round(f.hi * 100) / 100, m.kind)})`}</title>
          </circle>
        ))}
      </svg>
      <div className="mt-2 flex justify-between gap-2 text-xs text-ds-ink-3">
        <span>{show(rows[0][di], d.kind)}</span>
        {last > 1 && !ahead.length && <span>{show(rows[mid][di], d.kind)}</span>}
        <span className="font-medium text-ds-ink">{show(rows[last][di], d.kind)}: {show(rows[last][mi], m.kind)}</span>
        {ahead.length > 0 && <span>{ahead[ahead.length - 1].at} (forecast)</span>}
      </div>
      <figcaption className="flex flex-wrap items-center gap-x-4 pt-1 text-xs text-ds-ink-3">
        <span>{m.label} by {d.bucket ?? ""} of {d.label.toLowerCase()}</span>
        {earlierPts && <span className="inline-flex items-center gap-1.5"><span aria-hidden="true" className="inline-block w-5 border-t-2 border-dashed border-ds-ink-3" />the earlier period</span>}
        {trendPts && <span className="inline-flex items-center gap-1.5"><span aria-hidden="true" className="inline-block w-5 border-t-2 border-dashed" style={{ borderColor: "var(--ds-s3)" }} />trend</span>}
        {ahead.length > 0 && <span className="inline-flex items-center gap-1.5"><span aria-hidden="true" className="inline-block h-2.5 w-5 rounded-sm bg-ds-act/15" />forecast, with where it likely falls</span>}
        {odd.size > 0 && <span className="inline-flex items-center gap-1.5"><span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-full border-2 border-ds-warn" />unusual</span>}
      </figcaption>
    </figure>
  );
}

/** What the numbers do, in words the rows back (backend analysis.analyse): a trend, unusual points, a forecast. */
export function Insights({ analysis, compact = false }: { analysis?: Analysis; compact?: boolean }) {
  if (!analysis || (!analysis.said.length && !analysis.notes.length)) return null;
  const said = compact ? analysis.said.slice(0, 2) : analysis.said;
  return (
    <ul className={`space-y-1 ${compact ? "text-xs" : "text-[13px]"} text-ds-ink-2`} data-testid="insights">
      {said.map((s) => <li key={s} className="flex gap-1.5"><span aria-hidden="true" className="text-ds-act">●</span>{s}</li>)}
      {!compact && analysis.notes.map((s) => <li key={s} className="text-ds-ink-3">{s}</li>)}
    </ul>
  );
}

export function AnswerTable({ columns, rows, rules, onPick }: { columns: Column[]; rows: unknown[][]; rules?: ColourRule[]; onPick?: (p: Picked) => void }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-ds-line">
      <table className="w-full text-sm tabular-nums">
        <thead className="bg-ds-wash">
          <tr>
            {columns.map((c) => (
              <th key={c.key} scope="col" className="whitespace-nowrap px-3 py-2.5 text-left text-xs font-semibold text-ds-ink-2">{c.label}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-ds-line">
          {rows.map((r, k) => (
            <tr key={k} className="hover:bg-ds-wash/60">
              {r.map((v, i) => {
                const tone = columns[i]?.role === "measure" ? toneOf(rules, columns[i].key, v) : null;
                const pickable = onPick && columns[i] && (columns[i].role === "dimension" || columns[i].role === "column") && v !== null && v !== undefined && v !== "";
                return (
                  <td key={i} className="whitespace-nowrap px-3 py-2 text-ds-ink"
                    style={tone ? { background: TONE_SOFT[tone], color: TONE[tone], fontWeight: 600 } : undefined}>
                    {pickable ? <button type="button" onClick={() => onPick!({ column: columns[i], value: v, row: r })} className="hover:text-ds-act hover:underline">{show(v, columns[i]?.kind)}</button>
                      : show(v, columns[i]?.kind)}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
