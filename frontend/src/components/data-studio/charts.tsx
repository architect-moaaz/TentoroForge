"use client";
// The ways of drawing an answer beyond bars, a line, a ring and a table (plan 2026-12-22-data-studio-beyond.md
// part A): a number against its target, a line or band per series, stacked bars, bars with a line, dots, a funnel,
// blocks, a waterfall and points on a map. Each is offered only when the engine says the answer fits it
// (`query.fits`). All plain SVG and elements, as AnswerChart is: the same picture everywhere it is shown.

import { useState } from "react";
import { latLng, show, toneOf, type Column, type ColourRule, type DrillAt } from "@/lib/data-studio";

export const SERIES = Array.from({ length: 8 }, (_, i) => `var(--ds-s${i + 1})`);
export const TONE = { good: "var(--ds-good)", warn: "var(--ds-warn)", bad: "var(--ds-bad)" } as const;
export const TONE_SOFT = { good: "var(--ds-good-soft)", warn: "var(--ds-warn-soft)", bad: "var(--ds-bad-soft)" } as const;

/** A point a person clicked: which column and which value (part B filters and drills by it). */
/** What a click picked: the group (`column`, `value`), and, when one click names more than that group, `at` — a
 *  matrix cell's row groups and its column, a map country's spellings, a histogram's band. `deeper`: the chart has a
 *  finer level of its own under it (a matrix row's next row grouping). */
export interface Picked { column: Column; value: unknown; row: unknown[]; at?: DrillAt[]; deeper?: boolean }
export type OnPick = ((p: Picked) => void) | undefined;

export const key = (v: unknown) => (v === null || v === undefined ? "" : String(v));
export const num = (v: unknown) => (typeof v === "number" ? v : Number(v) || 0);
export const cols = (columns: Column[], role: Column["role"]) => columns.map((c, i) => [c, i] as const).filter(([c]) => c.role === role);
const additive = (m: Column) => m.kind !== "percent" && !/^(Average|Middle|Smallest|Largest)/.test(m.label);

export function Legend({ names, colours }: { names: string[]; colours: string[] }) {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 pt-1 text-xs text-ds-ink-2">
      {names.map((n, k) => (
        <li key={n + k} className="inline-flex items-center gap-1.5">
          <span aria-hidden="true" className="h-2.5 w-2.5 rounded-sm" style={{ background: colours[k % colours.length] }} />{n}
        </li>
      ))}
    </ul>
  );
}

/** The series of a two-grouping answer: the second grouping's values, the largest first; past eight, the rest are
 *  one "Other" when the value adds up, else left out and said. */
function seriesOf(rows: unknown[][], si: number, mi: number, m: Column, max = 8) {
  const total = new Map<string, number>();
  for (const r of rows) total.set(key(r[si]), (total.get(key(r[si])) ?? 0) + num(r[mi]));
  const all = Array.from(total.keys()).sort((a, b) => (total.get(b) ?? 0) - (total.get(a) ?? 0));
  if (all.length <= max) return { names: all, other: false, left: 0 };
  return additive(m) ? { names: [...all.slice(0, max - 1), "Other"], other: true, left: 0 }
    : { names: all.slice(0, max), other: false, left: all.length - max };
}

// ── a number against its target ───────────────────────────────────────────

export function Kpi({ columns, rows, rules, compact }: { columns: Column[]; rows: unknown[][]; rules?: ColourRule[]; compact: boolean }) {
  const r = rows[0];
  return (
    <div className="grid gap-5" style={{ gridTemplateColumns: `repeat(auto-fit, minmax(${compact ? 140 : 190}px, 1fr))` }}>
      {cols(columns, "measure").map(([m, i]) => {
        const ti = columns.findIndex((c) => c.role === "compare" && c.key === `${m.key}__target`);
        const v = num(r[i]);
        const target = ti >= 0 ? num(r[ti]) : null;
        const pct = target ? (v / target) * 100 : null;
        const tone = toneOf(rules, m.key, r[i]);
        return (
          <div key={m.key} className="min-w-0" data-testid="kpi">
            <div className="truncate text-xs font-medium text-ds-ink-2">{m.label}</div>
            <div className={`mt-1.5 font-semibold leading-none tracking-[-0.03em] tabular-nums ${compact ? "text-3xl" : "text-5xl"}`}
              style={{ color: tone ? TONE[tone] : "var(--ds-ink)" }}>{show(r[i], m.kind)}</div>
            {target !== null ? (
              <div className="mt-3 space-y-1.5">
                <div className="relative h-2 overflow-hidden rounded-full bg-ds-wash" role="meter" aria-valuemin={0} aria-valuemax={100}
                  aria-valuenow={Math.round(pct ?? 0)} aria-label={`${m.label} against its target`}>
                  <div className="ds-grow h-full rounded-full" style={{ width: `${Math.min(100, Math.max(0, pct ?? 0))}%`,
                    background: tone ? TONE[tone] : (pct ?? 0) >= 100 ? "var(--ds-good)" : "var(--ds-act)" }} />
                </div>
                <div className="flex justify-between gap-2 text-xs tabular-nums text-ds-ink-2">
                  <span className="font-medium text-ds-ink">{pct === null ? "No target" : `${Math.round(pct)}% of target`}</span>
                  <span>Target {show(target, m.kind)}</span>
                </div>
              </div>
            ) : <p className="mt-3 text-xs text-ds-ink-3">Set a target under Compare with to see how far along this is.</p>}
          </div>
        );
      })}
    </div>
  );
}

// ── a line (or a band) per series, over time ───────────────────────────────

export function SeriesLine({ columns, rows, area, compact, onPick }: { columns: Column[]; rows: unknown[][]; area: boolean; compact: boolean; onPick?: OnPick }) {
  const [[x, xi], [s, si]] = cols(columns, "dimension") as [readonly [Column, number], readonly [Column, number]];
  const [m, mi] = cols(columns, "measure")[0];
  const xs = Array.from(new Set(rows.map((r) => key(r[xi])))).sort();
  const { names, other, left } = seriesOf(rows, si, mi, m);
  const at = new Map<string, number>();
  for (const r of rows) {
    const sk = names.includes(key(r[si])) ? key(r[si]) : other ? "Other" : null;
    if (sk === null) continue;
    const k = `${key(r[xi])}\u0000${sk}`;
    at.set(k, (at.get(k) ?? 0) + num(r[mi]));
  }
  const val = (xk: string, sk: string) => at.get(`${xk}\u0000${sk}`) ?? 0;
  // a band stacks: each series sits on the ones before it
  const base = (xk: string, k: number) => (area ? names.slice(0, k).reduce((t, sk) => t + val(xk, sk), 0) : 0);
  const max = Math.max(1, ...xs.map((xk) => (area ? names.reduce((t, sk) => t + val(xk, sk), 0) : Math.max(...names.map((sk) => val(xk, sk)))))) * 1.1;
  const w = 640, h = compact ? 160 : 240, padX = 6, padY = 12;
  const step = xs.length > 1 ? (w - padX * 2) / (xs.length - 1) : 0;
  const px = (k: number) => padX + k * step;
  const py = (v: number) => h - padY - (v / max) * (h - padY * 2);
  return (
    <figure aria-label={`${m.label} by ${x.label.toLowerCase()} and ${s.label.toLowerCase()}`}>
      <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className={`${compact ? "h-40" : "h-60"} w-full overflow-visible`} role="img"
        aria-label={`${m.label} for each ${s.label.toLowerCase()}, from ${show(xs[0], x.kind)} to ${show(xs[xs.length - 1], x.kind)}`}>
        {[0.25, 0.5, 0.75].map((f) => <line key={f} x1={0} x2={w} y1={py(max * f)} y2={py(max * f)} className="stroke-ds-line" strokeWidth={1} vectorEffect="non-scaling-stroke" />)}
        {names.map((sk, k) => {
          const top = xs.map((xk, j) => `${px(j)},${py(base(xk, k) + val(xk, sk))}`);
          const bottom = xs.map((xk, j) => `${px(j)},${py(base(xk, k))}`).reverse();
          return (
            <g key={sk} style={{ color: SERIES[k % SERIES.length] }}>
              {area && <polygon points={[...top, ...bottom].join(" ")} fill="currentColor" fillOpacity={0.55} />}
              <polyline points={top.join(" ")} fill="none" stroke="currentColor" strokeWidth={area ? 1.5 : 2.25} strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
              {!area && xs.map((xk, j) => (
                <circle key={xk} cx={px(j)} cy={py(val(xk, sk))} r={2.5} fill="currentColor" vectorEffect="non-scaling-stroke"
                  className={onPick ? "cursor-pointer" : undefined} onClick={onPick && sk !== "Other" ? () => onPick({ column: s, value: sk, row: [] }) : undefined}>
                  <title>{`${show(sk || null, s.kind)}, ${show(xk, x.kind)}: ${show(val(xk, sk), m.kind)}`}</title>
                </circle>
              ))}
            </g>
          );
        })}
      </svg>
      <div className="mt-2 flex justify-between gap-2 text-xs text-ds-ink-3">
        <span>{show(xs[0], x.kind)}</span><span>{show(xs[xs.length - 1], x.kind)}</span>
      </div>
      <Legend names={names.map((n) => (n === "Other" && other ? "Other" : show(n || null, s.kind)))} colours={SERIES} />
      {left > 0 && <p className="pt-1 text-xs text-ds-ink-3">The {names.length} largest of {names.length + left} are shown.</p>}
    </figure>
  );
}

// ── stacked bars ───────────────────────────────────────────────────────────

export function Stacked({ columns, rows, compact, onPick }: { columns: Column[]; rows: unknown[][]; compact: boolean; onPick?: OnPick }) {
  const [all, setAll] = useState(false);
  const [[d, di], [s, si]] = cols(columns, "dimension") as [readonly [Column, number], readonly [Column, number]];
  const [m, mi] = cols(columns, "measure")[0];
  const { names, other, left } = seriesOf(rows, si, mi, m);
  const bars = Array.from(new Set(rows.map((r) => key(r[di]))));
  const cell = new Map<string, number>();
  for (const r of rows) {
    const sk = names.includes(key(r[si])) ? key(r[si]) : other ? "Other" : null;
    if (sk !== null) cell.set(`${key(r[di])}\u0000${sk}`, (cell.get(`${key(r[di])}\u0000${sk}`) ?? 0) + Math.max(0, num(r[mi])));
  }
  const total = (b: string) => names.reduce((t, sk) => t + (cell.get(`${b}\u0000${sk}`) ?? 0), 0);
  bars.sort((a, b) => total(b) - total(a));
  const max = Math.max(1, ...bars.map(total));
  const shown = all ? bars : bars.slice(0, 12);
  return (
    <figure aria-label={`${m.label} by ${d.label.toLowerCase()}, split by ${s.label.toLowerCase()}`} className="space-y-2">
      <div className={compact ? "space-y-1.5" : "space-y-2"}>
        {shown.map((b) => (
          <div key={b} className={`grid items-center gap-3 text-sm ${compact ? "grid-cols-[minmax(0,110px)_minmax(0,1fr)_auto]" : "grid-cols-[minmax(0,180px)_minmax(0,1fr)_auto]"}`}>
            <button type="button" disabled={!onPick} onClick={() => onPick?.({ column: d, value: b || null, row: [] })}
              className="truncate text-left text-ds-ink-2 enabled:hover:text-ds-act" title={b}>{show(b || null, d.kind)}</button>
            <div className={`flex ${compact ? "h-4" : "h-6"} overflow-hidden rounded-md bg-ds-wash`}>
              {names.map((sk, k) => {
                const v = cell.get(`${b}\u0000${sk}`) ?? 0;
                return v > 0 ? (
                  <span key={sk} className="h-full first:rounded-l-md last:rounded-r-md" style={{ width: `${(v / max) * 100}%`, background: SERIES[k % SERIES.length] }}
                    title={`${show(sk === "Other" && other ? "Other" : sk || null, s.kind)}: ${show(v, m.kind)}`} />
                ) : null;
              })}
            </div>
            <span className="tabular-nums text-ds-ink-2">{show(total(b), m.kind)}</span>
          </div>
        ))}
      </div>
      <Legend names={names.map((n) => (n === "Other" && other ? "Other" : show(n || null, s.kind)))} colours={SERIES} />
      <figcaption className="flex flex-wrap gap-3 text-xs text-ds-ink-3">
        {left > 0 && <span>The {names.length} largest {s.label.toLowerCase()} of {names.length + left} are shown.</span>}
        {bars.length > 12 && <button type="button" onClick={() => setAll(!all)} className="font-medium text-ds-act hover:underline">{all ? "Show the top 12" : `Show all ${bars.length}`}</button>}
      </figcaption>
    </figure>
  );
}

// ── bars with a line: two values, each on its own scale ────────────────────

export function Combo({ columns, rows, compact, onPick }: { columns: Column[]; rows: unknown[][]; compact: boolean; onPick?: OnPick }) {
  const [d, di] = cols(columns, "dimension")[0];
  const [[a, ai], [b, bi]] = cols(columns, "measure") as [readonly [Column, number], readonly [Column, number]];
  const shown = rows.slice(0, 36);
  const w = 640, h = compact ? 170 : 250, pad = 14, band = (w - pad * 2) / Math.max(1, shown.length);
  const maxA = Math.max(1, ...shown.map((r) => num(r[ai]))) * 1.1, maxB = Math.max(1, ...shown.map((r) => num(r[bi]))) * 1.1;
  const ya = (v: number) => h - pad - (v / maxA) * (h - pad * 2), yb = (v: number) => h - pad - (v / maxB) * (h - pad * 2);
  const cx = (k: number) => pad + band * k + band / 2;
  const every = Math.ceil(shown.length / 6);
  return (
    <figure aria-label={`${a.label} as bars and ${b.label} as a line, by ${d.label.toLowerCase()}`}>
      <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className={`${compact ? "h-44" : "h-64"} w-full`} role="img">
        {shown.map((r, k) => (
          <rect key={k} x={cx(k) - band * 0.35} width={band * 0.7} y={ya(num(r[ai]))} height={Math.max(0, h - pad - ya(num(r[ai])))} rx={2}
            fill="var(--ds-s1)" fillOpacity={0.85} className={onPick ? "cursor-pointer" : undefined}
            onClick={onPick ? () => onPick({ column: d, value: r[di], row: r }) : undefined}>
            <title>{`${show(r[di], d.kind)}: ${a.label} ${show(r[ai], a.kind)}, ${b.label} ${show(r[bi], b.kind)}`}</title>
          </rect>
        ))}
        <polyline points={shown.map((r, k) => `${cx(k)},${yb(num(r[bi]))}`).join(" ")} fill="none" stroke="var(--ds-s3)" strokeWidth={2.5}
          strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
        {shown.map((r, k) => <circle key={k} cx={cx(k)} cy={yb(num(r[bi]))} r={3} fill="var(--ds-s3)" vectorEffect="non-scaling-stroke" />)}
      </svg>
      <div className="mt-1 flex justify-between gap-2 text-xs text-ds-ink-3">
        {shown.map((r, k) => (k % every === 0 ? <span key={k} className="truncate">{show(r[di], d.kind)}</span> : null))}
      </div>
      <Legend names={[`${a.label} (bars, up to ${show(maxA / 1.1, a.kind)})`, `${b.label} (line, up to ${show(maxB / 1.1, b.kind)})`]} colours={["var(--ds-s1)", "var(--ds-s3)"]} />
      {rows.length > shown.length && <p className="pt-1 text-xs text-ds-ink-3">The first {shown.length} of {rows.length} are shown.</p>}
    </figure>
  );
}

// ── dots: one value against another ────────────────────────────────────────

export function Scatter({ columns, rows, compact, onPick }: { columns: Column[]; rows: unknown[][]; compact: boolean; onPick?: OnPick }) {
  const dims = cols(columns, "dimension");
  const ms = cols(columns, "measure");
  const [[a, ai], [b, bi]] = ms as unknown as [readonly [Column, number], readonly [Column, number]];
  const size = ms[2];
  const [d, di] = dims[0] ?? [null, -1];
  const xs = rows.map((r) => num(r[ai])), ys = rows.map((r) => num(r[bi]));
  const lo = (v: number[]) => Math.min(0, ...v), hi = (v: number[]) => Math.max(1, ...v) * 1.08;
  const [x0, x1, y0, y1] = [lo(xs), hi(xs), lo(ys), hi(ys)];
  const smax = size ? Math.max(1, ...rows.map((r) => num(r[size[1]]))) : 1;
  const w = 640, h = compact ? 200 : 300, pad = 16;
  const px = (v: number) => pad + ((v - x0) / (x1 - x0 || 1)) * (w - pad * 2);
  const py = (v: number) => h - pad - ((v - y0) / (y1 - y0 || 1)) * (h - pad * 2);
  return (
    <figure aria-label={`${b.label} against ${a.label}`}>
      <svg viewBox={`0 0 ${w} ${h}`} className={`${compact ? "h-48" : "h-72"} w-full`} role="img">
        <line x1={pad} x2={w - pad} y1={h - pad} y2={h - pad} className="stroke-ds-line" />
        <line x1={pad} x2={pad} y1={pad} y2={h - pad} className="stroke-ds-line" />
        {rows.map((r, k) => (
          <circle key={k} cx={px(xs[k])} cy={py(ys[k])} r={size ? 3 + Math.sqrt(num(r[size[1]]) / smax) * 11 : 4.5}
            fill="var(--ds-act)" fillOpacity={0.55} stroke="var(--ds-act)" className={onPick && d ? "cursor-pointer" : undefined}
            onClick={onPick && d ? () => onPick({ column: d, value: r[di], row: r }) : undefined}>
            <title>{`${d ? `${show(r[di], d.kind)}: ` : ""}${a.label} ${show(r[ai], a.kind)}, ${b.label} ${show(r[bi], b.kind)}${size ? `, ${size[0].label} ${show(r[size[1]], size[0].kind)}` : ""}`}</title>
          </circle>
        ))}
      </svg>
      <div className="flex justify-between text-xs text-ds-ink-3"><span>{a.label} →</span><span>up to {show(x1 / 1.08, a.kind)}</span></div>
      <p className="text-xs text-ds-ink-3">↑ {b.label}, up to {show(y1 / 1.08, b.kind)}{size ? ` · dot size: ${size[0].label}` : ""}</p>
    </figure>
  );
}

// ── a funnel: each step against the one before ─────────────────────────────

export function Funnel({ columns, rows, compact, onPick }: { columns: Column[]; rows: unknown[][]; compact: boolean; onPick?: OnPick }) {
  const [d, di] = cols(columns, "dimension")[0];
  const [m, mi] = cols(columns, "measure")[0];
  const steps = [...rows].sort((x, y) => num(y[mi]) - num(x[mi]));
  const first = Math.max(1, num(steps[0]?.[mi]));
  return (
    <figure aria-label={`${m.label} by ${d.label.toLowerCase()}, as a funnel`} className={compact ? "space-y-1" : "space-y-1.5"}>
      {steps.map((r, k) => {
        const v = num(r[mi]);
        const before = k ? num(steps[k - 1][mi]) : null;
        return (
          <button key={k} type="button" disabled={!onPick} onClick={() => onPick?.({ column: d, value: r[di], row: r })}
            className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-3 text-left text-sm enabled:hover:opacity-90">
            <div className="flex justify-center">
              <div className={`ds-grow flex ${compact ? "h-7" : "h-9"} min-w-[2.5rem] items-center justify-center rounded-md px-2 text-xs font-medium text-white`}
                style={{ width: `${Math.max(6, (v / first) * 100)}%`, background: SERIES[0], opacity: 1 - k * (0.5 / Math.max(1, steps.length)) }}>
                <span className="truncate">{show(r[di], d.kind)}</span>
              </div>
            </div>
            <span className="w-40 text-right text-xs tabular-nums text-ds-ink-2">
              <span className="font-semibold text-ds-ink">{show(v, m.kind)}</span>
              {before !== null && before > 0 && <> · {Math.round((v / before) * 100)}% of the step before</>}
            </span>
          </button>
        );
      })}
      <figcaption className="pt-1 text-xs text-ds-ink-3">Largest first; {Math.round((num(steps[steps.length - 1]?.[mi]) / first) * 100)}% of the first step reach the last.</figcaption>
    </figure>
  );
}

// ── blocks: the parts of a whole, each sized by its share ──────────────────

type Rect = { k: number; x: number; y: number; w: number; h: number };
/** Squarified blocks (Bruls, Huizing, van Wijk): each row of blocks is kept as near square as it can be. */
export function squarify(areas: { k: number; a: number }[], x: number, y: number, w: number, h: number, out: Rect[] = []): Rect[] {
  if (!areas.length || w <= 0 || h <= 0) return out;
  if (areas.length === 1) { out.push({ k: areas[0].k, x, y, w, h }); return out; }
  const side = Math.min(w, h);
  const worst = (row: { a: number }[]) => {
    const sum = row.reduce((t, v) => t + v.a, 0), big = Math.max(...row.map((v) => v.a)), small = Math.min(...row.map((v) => v.a));
    return Math.max((side * side * big) / (sum * sum), (sum * sum) / (side * side * small));
  };
  let i = 1;
  while (i < areas.length && worst(areas.slice(0, i + 1)) <= worst(areas.slice(0, i))) i++;
  const row = areas.slice(0, i), sum = row.reduce((t, v) => t + v.a, 0);
  if (w >= h) {
    const cw = sum / h; let yy = y;
    for (const v of row) { out.push({ k: v.k, x, y: yy, w: cw, h: v.a / cw }); yy += v.a / cw; }
    return squarify(areas.slice(i), x + cw, y, w - cw, h, out);
  }
  const rh = sum / w; let xx = x;
  for (const v of row) { out.push({ k: v.k, x: xx, y, w: v.a / rh, h: rh }); xx += v.a / rh; }
  return squarify(areas.slice(i), x, y + rh, w, h - rh, out);
}

export function Treemap({ columns, rows, compact, onPick }: { columns: Column[]; rows: unknown[][]; compact: boolean; onPick?: OnPick }) {
  const [d, di] = cols(columns, "dimension")[0];
  const [m, mi] = cols(columns, "measure")[0];
  const parts = rows.map((r, k) => ({ k, v: num(r[mi]) })).filter((p) => p.v > 0).sort((a, b) => b.v - a.v).slice(0, 40);
  const total = parts.reduce((t, p) => t + p.v, 0);
  const W = 160, H = 100;
  const rects = total ? squarify(parts.map((p) => ({ k: p.k, a: (p.v / total) * W * H })), 0, 0, W, H) : [];
  const dropped = rows.length - parts.length;
  return (
    <figure aria-label={`${m.label} by ${d.label.toLowerCase()}, as blocks`}>
      <div className={`relative w-full overflow-hidden rounded-lg ${compact ? "h-44" : "h-72"}`}>
        {rects.map((b, j) => {
          const r = rows[b.k];
          const big = b.w > 22 && b.h > 14;
          return (
            <button key={b.k} type="button" disabled={!onPick} onClick={() => onPick?.({ column: d, value: r[di], row: r })}
              title={`${show(r[di], d.kind)}: ${show(r[mi], m.kind)} (${Math.round((num(r[mi]) / total) * 100)}%)`}
              className="absolute overflow-hidden border-2 border-ds-paper p-1.5 text-left text-white enabled:hover:brightness-110"
              style={{ left: `${(b.x / W) * 100}%`, top: `${(b.y / H) * 100}%`, width: `${(b.w / W) * 100}%`, height: `${(b.h / H) * 100}%`,
                background: SERIES[j % SERIES.length] }}>
              {big && <><span className="block truncate text-xs font-semibold">{show(r[di], d.kind)}</span>
                <span className="block truncate text-[11px] tabular-nums opacity-90">{show(r[mi], m.kind)}</span></>}
            </button>
          );
        })}
      </div>
      <figcaption className="pt-1.5 text-xs text-ds-ink-3">
        {m.label} by {d.label.toLowerCase()}; each block is sized by its share.{dropped > 0 ? ` ${dropped} with nothing (or less than nothing) are left out.` : ""}
      </figcaption>
    </figure>
  );
}

// ── a waterfall: how each part moves the running total ─────────────────────

export function Waterfall({ columns, rows, compact, onPick }: { columns: Column[]; rows: unknown[][]; compact: boolean; onPick?: OnPick }) {
  const [d, di] = cols(columns, "dimension")[0];
  const [m, mi] = cols(columns, "measure")[0];
  const shown = rows.slice(0, 30);
  let run = 0;
  const steps = shown.map((r) => { const from = run; run += num(r[mi]); return { r, from, to: run }; });
  const lo = Math.min(0, ...steps.map((s) => Math.min(s.from, s.to))), hi = Math.max(1, ...steps.map((s) => Math.max(s.from, s.to)));
  const w = 640, h = compact ? 170 : 250, pad = 12, n = steps.length + 1, band = (w - pad * 2) / n;
  const y = (v: number) => h - pad - ((v - lo) / (hi - lo || 1)) * (h - pad * 2);
  const every = Math.ceil(n / 7);
  return (
    <figure aria-label={`${m.label} by ${d.label.toLowerCase()}, as a waterfall to the total`}>
      <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className={`${compact ? "h-44" : "h-64"} w-full`} role="img">
        <line x1={0} x2={w} y1={y(0)} y2={y(0)} className="stroke-ds-line" vectorEffect="non-scaling-stroke" />
        {steps.map((s, k) => (
          <rect key={k} x={pad + band * k + band * 0.15} width={band * 0.7} y={y(Math.max(s.from, s.to))} height={Math.max(1, Math.abs(y(s.from) - y(s.to)))} rx={2}
            fill={s.to >= s.from ? "var(--ds-act)" : "var(--ds-bad)"} className={onPick ? "cursor-pointer" : undefined}
            onClick={onPick ? () => onPick({ column: d, value: s.r[di], row: s.r }) : undefined}>
            <title>{`${show(s.r[di], d.kind)}: ${num(s.r[mi]) >= 0 ? "+" : ""}${show(s.r[mi], m.kind)}, running total ${show(s.to, m.kind)}`}</title>
          </rect>
        ))}
        <rect x={pad + band * steps.length + band * 0.15} width={band * 0.7} y={y(Math.max(0, run))} height={Math.max(1, Math.abs(y(0) - y(run)))} rx={2} fill="var(--ds-ink)">
          <title>{`Total: ${show(run, m.kind)}`}</title>
        </rect>
      </svg>
      <div className="mt-1 flex justify-between gap-2 text-xs text-ds-ink-3">
        {[...steps.map((s) => show(s.r[di], d.kind)), "Total"].map((t, k) => (k % every === 0 || k === n - 1 ? <span key={k} className="truncate">{t}</span> : null))}
      </div>
      <figcaption className="pt-1 text-xs text-ds-ink-3">Each bar is how much {d.label.toLowerCase()} adds (blue) or takes away (red); the last is the total, {show(run, m.kind)}.
        {rows.length > shown.length ? ` The first ${shown.length} of ${rows.length} are shown.` : ""}</figcaption>
    </figure>
  );
}

// ── points on a map ────────────────────────────────────────────────────────

const TILE = 256;
const mx = (lng: number, z: number) => ((lng + 180) / 360) * TILE * 2 ** z;
const my = (lat: number, z: number) => {
  const s = Math.sin((Math.max(-85, Math.min(85, lat)) * Math.PI) / 180);
  return (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * TILE * 2 ** z;
};

export function MapDots({ columns, rows, compact, onPick }: { columns: Column[]; rows: unknown[][]; compact: boolean; onPick?: OnPick }) {
  const ll = latLng(columns);
  if (!ll) return <p className="py-6 text-sm text-ds-ink-2">There is no latitude and longitude here to put on a map.</p>;
  const [la, lo] = ll;
  const pts = rows.map((r, k) => ({ k, lat: Number(r[la]), lng: Number(r[lo]) }))
    .filter((p) => Number.isFinite(p.lat) && Number.isFinite(p.lng) && Math.abs(p.lat) <= 90 && Math.abs(p.lng) <= 180 && !(p.lat === 0 && p.lng === 0));
  const name = columns.findIndex((c, i) => i !== la && i !== lo && (c.role === "dimension" || (c.role === "column" && (c.kind === "text" || c.kind === "choice" || c.kind === "link"))));
  const size = columns.findIndex((c, i) => i !== la && i !== lo && c.role === "measure");
  const W = 640, H = compact ? 300 : 400;
  if (!pts.length) return <p className="py-6 text-sm text-ds-ink-2">None of these rows has a place to put on the map.</p>;
  // the closest zoom that fits every point, with a margin
  let z = 1;
  for (let t = 16; t >= 1; t--) {
    const xs = pts.map((p) => mx(p.lng, t)), ys = pts.map((p) => my(p.lat, t));
    if (Math.max(...xs) - Math.min(...xs) <= W * 0.8 && Math.max(...ys) - Math.min(...ys) <= H * 0.8) { z = t; break; }
  }
  const xs = pts.map((p) => mx(p.lng, z)), ys = pts.map((p) => my(p.lat, z));
  const ox = (Math.max(...xs) + Math.min(...xs)) / 2 - W / 2, oy = (Math.max(...ys) + Math.min(...ys)) / 2 - H / 2;
  const n = 2 ** z, tiles: { x: number; y: number; tx: number; ty: number }[] = [];
  for (let ty = Math.floor(oy / TILE); ty <= Math.floor((oy + H) / TILE); ty++) {
    if (ty < 0 || ty >= n) continue;
    for (let tx = Math.floor(ox / TILE); tx <= Math.floor((ox + W) / TILE); tx++) tiles.push({ x: tx * TILE - ox, y: ty * TILE - oy, tx: ((tx % n) + n) % n, ty });
  }
  const smax = size >= 0 ? Math.max(1, ...pts.map((p) => num(rows[p.k][size]))) : 1;
  return (
    <figure aria-label={`${pts.length} places on a map`}>
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full overflow-hidden rounded-lg bg-ds-wash" role="img">
        {tiles.map((t) => <image key={`${t.x},${t.y}`} href={`https://tile.openstreetmap.org/${z}/${t.tx}/${t.ty}.png`} x={t.x} y={t.y} width={TILE} height={TILE} />)}
        {pts.map((p, j) => {
          const r = rows[p.k];
          return (
            <circle key={p.k} cx={xs[j] - ox} cy={ys[j] - oy} r={size >= 0 ? 4 + Math.sqrt(num(r[size]) / smax) * 12 : 6}
              fill="var(--ds-act)" fillOpacity={0.7} stroke="white" strokeWidth={1.5}
              className={onPick && name >= 0 ? "cursor-pointer" : undefined}
              onClick={onPick && name >= 0 ? () => onPick({ column: columns[name], value: r[name], row: r }) : undefined}>
              <title>{[name >= 0 ? show(r[name], columns[name].kind) : null, size >= 0 ? `${columns[size].label}: ${show(r[size], columns[size].kind)}` : null].filter(Boolean).join(" · ") || `${p.lat}, ${p.lng}`}</title>
            </circle>
          );
        })}
      </svg>
      <figcaption className="flex flex-wrap justify-between gap-2 pt-1.5 text-xs text-ds-ink-3">
        <span>{pts.length.toLocaleString()} {pts.length === 1 ? "place" : "places"}{rows.length > pts.length ? `; ${rows.length - pts.length} without a place are left out` : ""}{size >= 0 ? ` · dot size: ${columns[size].label}` : ""}</span>
        <span>Map © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer" className="underline">OpenStreetMap</a> contributors</span>
      </figcaption>
    </figure>
  );
}
