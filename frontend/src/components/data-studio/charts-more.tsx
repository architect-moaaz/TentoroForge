"use client";
// The ways Data Studio was missing (plan 2026-12-27, part 7): a dial, a progress ring, a bullet against its target and
// number cards; how one value is spread over its records (a histogram, a box plot); groupings as flows, rings within
// rings, a tree, a breakdown to click through and a network; days on a calendar, spans on a timeline, countries filled
// in and words sized by their value. Each is offered only where the engine says the answer fits it (`query.fits`).
// Plain SVG and elements, as the others are: the same picture on a screen, a board, a link and a frame in an app.

import { useEffect, useMemo, useState } from "react";
import { comparison, show, toneOf, type Column, type ColourRule, type MapData } from "@/lib/data-studio";
import { Legend, SERIES, TONE, cols, key, num, type OnPick } from "@/components/data-studio/charts";

type P = { columns: Column[]; rows: unknown[][]; compact: boolean; onPick?: OnPick };

/** The round figure just above a value (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6 or 8 of a power of ten), for the end of a scale. */
export function niceTop(v: number): number {
  if (!(v > 0)) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  return p * ([1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((f) => f * p >= v - 1e-9) ?? 10);
}
/** A band's edge: whole numbers without pennies, so the axis stays short. */
const edge = (v: number, kind: Column["kind"] | undefined) => (Number.isInteger(v) ? v.toLocaleString() : show(v, kind));
const targetOf = (columns: Column[], row: unknown[], m: Column) => {
  const ti = columns.findIndex((c) => c.role === "compare" && c.key === `${m.key}__target`);
  return ti >= 0 ? num(row[ti]) : null;
};
const polar = (cx: number, cy: number, r: number, a: number) => [cx + r * Math.cos(a), cy + r * Math.sin(a)] as const;
/** A ring's slice from angle a0 to a1 (radians, clockwise from twelve o'clock) between two radii. */
function sector(cx: number, cy: number, r0: number, r1: number, a0: number, a1: number): string {
  const sweep = Math.min(a1 - a0, Math.PI * 2 - 1e-6);
  const s = a0 - Math.PI / 2, e = s + sweep, big = sweep > Math.PI ? 1 : 0;
  const [x0, y0] = polar(cx, cy, r1, s), [x1, y1] = polar(cx, cy, r1, e);
  const [x2, y2] = polar(cx, cy, r0, e), [x3, y3] = polar(cx, cy, r0, s);
  return `M${x0},${y0}A${r1},${r1} 0 ${big} 1 ${x1},${y1}L${x2},${y2}A${r0},${r0} 0 ${big} 0 ${x3},${y3}Z`;
}

// ── a dial ─────────────────────────────────────────────────────────────────

export function Gauge({ columns, rows, rules, compact }: P & { rules?: ColourRule[] }) {
  const [m, mi] = cols(columns, "measure")[0];
  const v = num(rows[0][mi]);
  const target = targetOf(columns, rows[0], m);
  const top = m.kind === "percent" ? Math.max(100, v) : niceTop(Math.max(v, target ?? 0) * (target ? 1.1 : 1.25));
  const f = Math.max(0, Math.min(1, v / top));
  const tone = toneOf(rules, m.key, rows[0][mi]);
  const colour = tone ? TONE[tone] : target !== null && v >= target ? "var(--ds-good)" : "var(--ds-act)";
  const arc = (a: number, b: number) => {
    const [x0, y0] = polar(100, 100, 80, Math.PI + a * Math.PI), [x1, y1] = polar(100, 100, 80, Math.PI + b * Math.PI);
    return `M${x0},${y0}A80,80 0 0 1 ${x1},${y1}`;
  };
  const tf = target !== null ? Math.max(0, Math.min(1, target / top)) : null;
  return (
    <figure className="mx-auto max-w-sm" aria-label={`${m.label}: ${show(v, m.kind)} on a dial to ${show(top, m.kind)}`} data-testid="gauge">
      <svg viewBox="0 0 200 118" className={`${compact ? "h-32" : "h-44"} w-full`} role="img">
        <path d={arc(0, 1)} fill="none" stroke="var(--ds-wash)" strokeWidth={16} strokeLinecap="round" />
        {f > 0 && <path d={arc(0, f)} fill="none" stroke={colour} strokeWidth={16} strokeLinecap="round" className="ds-grow" />}
        {tf !== null && (() => {
          const [a, b] = polar(100, 100, 66, Math.PI + tf * Math.PI), [c, d] = polar(100, 100, 94, Math.PI + tf * Math.PI);
          return <line x1={a} y1={b} x2={c} y2={d} stroke="var(--ds-ink)" strokeWidth={2.5}><title>{`Target ${show(target, m.kind)}`}</title></line>;
        })()}
        <text x={100} y={92} textAnchor="middle" className="fill-ds-ink font-semibold tabular-nums" style={{ fontSize: 26 }}>{show(v, m.kind)}</text>
        <text x={20} y={114} textAnchor="middle" className="fill-ds-ink-3" style={{ fontSize: 9 }}>0</text>
        <text x={180} y={114} textAnchor="middle" className="fill-ds-ink-3" style={{ fontSize: 9 }}>{show(top, m.kind)}</text>
      </svg>
      <figcaption className="text-center text-sm text-ds-ink-2">
        {m.label}{target !== null ? ` · target ${show(target, m.kind)} (${Math.round((v / (target || 1)) * 100)}%)` : ""}
      </figcaption>
    </figure>
  );
}

// ── a progress ring ────────────────────────────────────────────────────────

export function Ring({ columns, rows, rules, compact }: P & { rules?: ColourRule[] }) {
  const [m, mi] = cols(columns, "measure")[0];
  const v = num(rows[0][mi]);
  const target = targetOf(columns, rows[0], m);
  const pct = target ? (v / target) * 100 : v;
  const tone = toneOf(rules, m.key, rows[0][mi]);
  const colour = tone ? TONE[tone] : pct >= 100 ? "var(--ds-good)" : "var(--ds-act)";
  const c = 2 * Math.PI * 42;
  return (
    <figure className="flex items-center gap-5" aria-label={`${m.label}: ${Math.round(pct)}% ${target ? "of its target" : ""}`} data-testid="ring">
      <svg viewBox="0 0 100 100" className={compact ? "h-28 w-28" : "h-40 w-40"} role="img">
        <circle cx={50} cy={50} r={42} fill="none" stroke="var(--ds-wash)" strokeWidth={10} />
        <circle cx={50} cy={50} r={42} fill="none" stroke={colour} strokeWidth={10} strokeLinecap="round" transform="rotate(-90 50 50)"
          strokeDasharray={`${(Math.max(0, Math.min(100, pct)) / 100) * c} ${c}`} />
        <text x={50} y={55} textAnchor="middle" className="fill-ds-ink font-semibold tabular-nums" style={{ fontSize: 18 }}>{`${Math.round(pct)}%`}</text>
      </svg>
      <figcaption className="min-w-0 space-y-1">
        <div className="text-sm font-medium text-ds-ink">{m.label}</div>
        <div className="text-2xl font-semibold tabular-nums text-ds-ink">{show(v, m.kind)}</div>
        {target !== null && <div className="text-xs text-ds-ink-2">of a target of {show(target, m.kind)}{pct > 100 ? ` — ${Math.round(pct - 100)}% past it` : ""}</div>}
      </figcaption>
    </figure>
  );
}

// ── a bullet: each value against the target, with bands for how far along ─

export function Bullet({ columns, rows, rules, compact, onPick }: P & { rules?: ColourRule[] }) {
  const [m, mi] = cols(columns, "measure")[0];
  const d = cols(columns, "dimension")[0];
  const target = targetOf(columns, rows[0], m) ?? 0;
  const shown = rows.slice(0, 30);
  const top = niceTop(Math.max(target, ...shown.map((r) => num(r[mi]))) * 1.05);
  const at = (v: number) => `${Math.max(0, Math.min(100, (v / top) * 100))}%`;
  return (
    <figure aria-label={`${m.label} against a target of ${show(target, m.kind)}`} className={compact ? "space-y-2" : "space-y-3"}>
      {shown.map((r, k) => {
        const v = num(r[mi]);
        const tone = toneOf(rules, m.key, r[mi]);
        return (
          <div key={k} className={`grid items-center gap-3 text-sm ${compact ? "grid-cols-[minmax(0,110px)_minmax(0,1fr)_auto]" : "grid-cols-[minmax(0,180px)_minmax(0,1fr)_auto]"}`}>
            <button type="button" disabled={!onPick || !d} onClick={() => d && onPick?.({ column: d[0], value: r[d[1]], row: r })}
              className="truncate text-left text-ds-ink-2 enabled:hover:text-ds-act">{d ? show(r[d[1]], d[0].kind) : m.label}</button>
            <div className={`relative ${compact ? "h-4" : "h-6"} overflow-hidden rounded`} title={`${show(v, m.kind)} of ${show(target, m.kind)}`}>
              {/* bands: far off, getting there, at the target and past it */}
              <div className="absolute inset-y-0 left-0 bg-ds-line/70" style={{ width: at(target * 0.6) }} />
              <div className="absolute inset-y-0 bg-ds-line/40" style={{ left: at(target * 0.6), width: `calc(${at(target * 0.9)} - ${at(target * 0.6)})` }} />
              <div className="absolute inset-y-0 bg-ds-wash" style={{ left: at(target * 0.9), right: 0 }} />
              <div className="ds-grow absolute left-0 top-1/3 h-1/3 rounded-sm" style={{ width: at(v), background: tone ? TONE[tone] : v >= target ? "var(--ds-good)" : "var(--ds-ink)" }} />
              <div className="absolute inset-y-0.5 w-0.5 bg-ds-ink" style={{ left: at(target) }} />
            </div>
            <span className="w-24 text-right tabular-nums text-ds-ink-2"><span className="font-medium text-ds-ink">{show(v, m.kind)}</span> · {target ? Math.round((v / target) * 100) : 0}%</span>
          </div>
        );
      })}
      <figcaption className="text-xs text-ds-ink-3">The line is the target, {show(target, m.kind)}; the shading is 60% and 90% of it.
        {rows.length > shown.length ? ` The first ${shown.length} of ${rows.length} are shown.` : ""}</figcaption>
    </figure>
  );
}

// ── number cards ───────────────────────────────────────────────────────────

export function Cards({ columns, rows, rules, compact }: P & { rules?: ColourRule[] }) {
  const r = rows[0];
  return (
    <div className="grid gap-3" style={{ gridTemplateColumns: `repeat(auto-fit, minmax(${compact ? 140 : 190}px, 1fr))` }}>
      {cols(columns, "measure").map(([m, i]) => {
        const moved = comparison(columns, r, m.key);
        const tone = toneOf(rules, m.key, r[i]);
        return (
          <div key={m.key} className="min-w-0 rounded-xl border border-ds-line bg-ds-paper p-4" data-testid="card">
            <div className="truncate text-xs font-medium text-ds-ink-2">{m.label}</div>
            <div className={`mt-2 truncate font-semibold leading-tight tracking-[-0.02em] tabular-nums ${String(show(r[i], m.kind)).length > 9 ? (compact ? "text-base" : "text-2xl") : compact ? "text-xl" : "text-3xl"}`}
              style={{ color: tone ? TONE[tone] : "var(--ds-ink)" }} title={show(r[i], m.kind)}>{show(r[i], m.kind)}</div>
            {moved && (
              <div className="mt-2 text-xs text-ds-ink-2">
                <span className={`font-semibold tabular-nums ${moved.pct === null ? "" : moved.pct >= 0 ? "text-ds-good" : "text-ds-bad"}`}>
                  {moved.pct !== null && (moved.pct > 0 ? "▲ " : moved.pct < 0 ? "▼ " : "")}{moved.change}</span> {moved.against}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

// ── a histogram: how many records fall in each band of one value ───────────

export function Histogram({ columns, rows, compact, onPick }: P) {
  const [d, di] = cols(columns, "dimension")[0];
  const [m, mi] = cols(columns, "measure")[0];
  const edges = d.edges ?? [];
  const counts = rows.map((r) => num(r[mi]));
  const top = Math.max(1, ...counts);
  const all = counts.reduce((a, b) => a + b, 0);
  const w = 640, h = compact ? 160 : 240, pad = 4, band = (w - pad * 2) / Math.max(1, rows.length);
  const every = Math.ceil(rows.length / 6);
  return (
    <figure aria-label={`How ${d.label.toLowerCase()} is spread over ${all.toLocaleString()} records`} data-testid="histogram">
      <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className={`${compact ? "h-40" : "h-60"} w-full`} role="img">
        {rows.map((r, k) => {
          const bh = (counts[k] / top) * (h - pad * 2);
          return (
            <rect key={k} x={pad + band * k + 0.5} width={Math.max(1, band - 1)} y={h - pad - bh} height={bh} fill="var(--ds-s1)" fillOpacity={0.85}
              className={onPick && edges[k] ? "cursor-pointer hover:opacity-80" : undefined}
              onClick={onPick && edges[k] ? () => onPick({ column: d, value: r[di], row: r, at: [{ field: d.key, range: [edges[k][0], edges[k][1]] }] }) : undefined}>
              <title>{`${edges[k] ? `${edge(edges[k][0], d.of)} to ${edge(edges[k][1], d.of)}` : String(r[di])}: ${counts[k].toLocaleString()} (${all ? Math.round((counts[k] / all) * 100) : 0}%)`}</title>
            </rect>
          );
        })}
      </svg>
      {/* each label stands under the edge it names */}
      <div className="relative mt-1 h-4 text-xs tabular-nums text-ds-ink-3" style={{ marginLeft: `${(pad / w) * 100}%`, marginRight: `${(pad / w) * 100}%` }}>
        {edges.length ? [...edges.map((e) => e[0]), edges[edges.length - 1][1]].map((v, k, all_) => (k % every === 0 || k === all_.length - 1 ? (
          <span key={k} className="absolute -translate-x-1/2 whitespace-nowrap first:translate-x-0 last:-translate-x-full" style={{ left: `${(k / edges.length) * 100}%` }}>{edge(v, d.of)}</span>
        ) : null)) : rows.map((r, k) => <span key={k} className="absolute -translate-x-1/2" style={{ left: `${((k + 0.5) / rows.length) * 100}%` }}>{String(r[di])}</span>)}
      </div>
      <figcaption className="pt-1 text-xs text-ds-ink-3">{m.label} in each band of {d.label.toLowerCase()}; {all.toLocaleString()} in all.</figcaption>
    </figure>
  );
}

// ── a box plot: each group's smallest, quarters, middle and largest ────────

export function BoxPlot({ columns, rows, compact, onPick }: P) {
  const part = (p: NonNullable<Column["spread"]>) => columns.findIndex((c) => c.spread === p);
  const [lo, q1, md, q3, hi, n] = (["min", "q1", "median", "q3", "max", "n"] as const).map(part);
  const d = cols(columns, "dimension")[0];
  const kind = columns[md].kind;
  const shown = rows.slice(0, 30);
  const min = Math.min(...shown.map((r) => num(r[lo]))), max = Math.max(...shown.map((r) => num(r[hi])));
  const x = (v: number) => (max > min ? ((v - min) / (max - min)) * 100 : 50);
  return (
    <figure aria-label={`How ${columns[md].label.replace(/^Middle /, "")} is spread${d ? ` by ${d[0].label.toLowerCase()}` : ""}`} className={compact ? "space-y-1.5" : "space-y-2.5"} data-testid="boxplot">
      {shown.map((r, k) => (
        <div key={k} className={`grid items-center gap-3 text-sm ${compact ? "grid-cols-[minmax(0,110px)_minmax(0,1fr)_auto]" : "grid-cols-[minmax(0,180px)_minmax(0,1fr)_auto]"}`}>
          <button type="button" disabled={!onPick || !d} onClick={() => d && onPick?.({ column: d[0], value: r[d[1]], row: r })}
            className="truncate text-left text-ds-ink-2 enabled:hover:text-ds-act">{d ? show(r[d[1]], d[0].kind) : "All"}</button>
          <svg viewBox="0 0 100 10" preserveAspectRatio="none" className={`${compact ? "h-5" : "h-7"} w-full overflow-visible`} role="img">
            <title>{`Smallest ${show(r[lo], kind)}, lower quarter ${show(r[q1], kind)}, middle ${show(r[md], kind)}, upper quarter ${show(r[q3], kind)}, largest ${show(r[hi], kind)}; ${num(r[n]).toLocaleString()} records`}</title>
            <line x1={x(num(r[lo]))} x2={x(num(r[hi]))} y1={5} y2={5} stroke="var(--ds-ink-3)" strokeWidth={1} vectorEffect="non-scaling-stroke" />
            <line x1={x(num(r[lo]))} x2={x(num(r[lo]))} y1={2.5} y2={7.5} stroke="var(--ds-ink-3)" vectorEffect="non-scaling-stroke" />
            <line x1={x(num(r[hi]))} x2={x(num(r[hi]))} y1={2.5} y2={7.5} stroke="var(--ds-ink-3)" vectorEffect="non-scaling-stroke" />
            <rect x={x(num(r[q1]))} width={Math.max(0.4, x(num(r[q3])) - x(num(r[q1])))} y={1} height={8} rx={0.8} fill="var(--ds-s1)" fillOpacity={0.35}
              stroke="var(--ds-s1)" vectorEffect="non-scaling-stroke" />
            <line x1={x(num(r[md]))} x2={x(num(r[md]))} y1={1} y2={9} stroke="var(--ds-ink)" strokeWidth={2} vectorEffect="non-scaling-stroke" />
          </svg>
          <span className="w-28 text-right text-xs tabular-nums text-ds-ink-2"><span className="font-medium text-ds-ink">{show(r[md], kind)}</span> · {num(r[n]).toLocaleString()}</span>
        </div>
      ))}
      <figcaption className="flex justify-between gap-2 pt-1 text-xs tabular-nums text-ds-ink-3">
        <span>{show(min, kind)}</span>
        <span>The box holds the middle half; the dark line is the middle; the whiskers reach the smallest and the largest.</span>
        <span>{show(max, kind)}</span>
      </figcaption>
    </figure>
  );
}

// ── groupings, nested: what a level is made of ─────────────────────────────

type Node = { id: string; name: string; at: number; value: unknown; total: number; children: Node[]; column: Column };
const MAX_CHILDREN = 12;

/** The rows as a tree: a level per grouping, each node the total of the rows under it, the largest first. */
export function nest(columns: Column[], rows: unknown[][]): Node {
  const dims = cols(columns, "dimension");
  const [, mi] = cols(columns, "measure")[0];
  const root: Node = { id: "", name: "All", at: -1, value: null, total: 0, children: [], column: dims[0][0] };
  for (const r of rows) {
    const v = Math.max(0, num(r[mi]));
    root.total += v;
    let at = root;
    dims.forEach(([c, ci], level) => {
      const id = `${at.id}\u0000${key(r[ci])}`;
      let next = at.children.find((n) => n.id === id);
      if (!next) { next = { id, name: show(r[ci], c.kind), at: level, value: r[ci], total: 0, children: [], column: c }; at.children.push(next); }
      next.total += v;
      at = next;
    });
  }
  const sort = (n: Node) => { n.children.sort((a, b) => b.total - a.total); n.children.forEach(sort); };
  sort(root);
  return root;
}

export function Sunburst({ columns, rows, compact, onPick }: P) {
  const root = useMemo(() => nest(columns, rows), [columns, rows]);
  const [m] = cols(columns, "measure")[0];
  const levels = cols(columns, "dimension").length;
  const R = 100, r0 = 28, ring = (R - r0) / levels;
  const arcs: { n: Node; a0: number; a1: number; k: number }[] = [];
  // a first-level slice takes its own colour; everything outside it, the same colour paler
  const walk = (n: Node, a0: number, a1: number, k: number) => {
    let a = a0;
    n.children.forEach((c, i) => {
      const span = n.total ? ((a1 - a0) * c.total) / n.total : 0;
      const hue = n.at < 0 ? i : k;
      if (span > 0.002) arcs.push({ n: c, a0: a, a1: a + span, k: hue });
      walk(c, a, a + span, hue);
      a += span;
    });
  };
  walk(root, 0, Math.PI * 2, 0);
  return (
    <figure aria-label={`${m.label} by ${cols(columns, "dimension").map(([c]) => c.label.toLowerCase()).join(", then ")}`} data-testid="sunburst">
      <svg viewBox="-104 -104 208 208" className={`mx-auto ${compact ? "h-52" : "h-80"}`} role="img">
        {arcs.map(({ n, a0, a1, k }) => (
          <path key={n.id} d={sector(0, 0, r0 + n.at * ring, r0 + (n.at + 1) * ring - 0.8, a0, a1)}
            fill={SERIES[k % SERIES.length]} fillOpacity={1 - n.at * 0.25} stroke="var(--ds-paper)" strokeWidth={0.8}
            className={onPick ? "cursor-pointer hover:opacity-80" : undefined}
            onClick={onPick ? () => onPick({ column: n.column, value: n.value, row: [] }) : undefined}>
            <title>{`${n.name}: ${show(n.total, m.kind)} (${root.total ? Math.round((n.total / root.total) * 100) : 0}%)`}</title>
          </path>
        ))}
        <text y={-2} textAnchor="middle" className="fill-ds-ink font-semibold tabular-nums" style={{ fontSize: 13 }}>{show(root.total, m.kind)}</text>
        <text y={11} textAnchor="middle" className="fill-ds-ink-3" style={{ fontSize: 7 }}>in all</text>
      </svg>
      <Legend names={root.children.slice(0, 8).map((n) => n.name)} colours={SERIES} />
      <figcaption className="pt-1 text-xs text-ds-ink-3">The inner ring is {cols(columns, "dimension")[0][0].label.toLowerCase()}; each ring outside splits the one inside it.</figcaption>
    </figure>
  );
}

export function Tree({ columns, rows, compact, onPick }: P) {
  const root = useMemo(() => nest(columns, rows), [columns, rows]);
  const [m] = cols(columns, "measure")[0];
  const many = rows.length > 30;
  const [open, setOpen] = useState<Set<string>>(() => new Set(["", ...(many ? [] : root.children.map((c) => c.id))]));
  const [more, setMore] = useState<Set<string>>(new Set());
  // lay the open part out: leaves one under another, a parent beside the middle of its children
  type Placed = { n: Node; x: number; y: number; parent?: Placed; rest?: number; moreY?: number };
  const placed: Placed[] = [];
  let row = 0;
  const place = (n: Node, depth: number, parent?: Placed): Placed => {
    const kids = open.has(n.id) ? (more.has(n.id) ? n.children : n.children.slice(0, MAX_CHILDREN)) : [];
    const me: Placed = { n, x: depth, y: 0, parent, rest: open.has(n.id) && !more.has(n.id) ? Math.max(0, n.children.length - MAX_CHILDREN) : 0 };
    placed.push(me);
    if (!kids.length) { me.y = row++; return me; }
    const ys = kids.map((k) => place(k, depth + 1, me).y);
    me.y = (ys[0] + ys[ys.length - 1]) / 2;
    if (me.rest) me.moreY = row++;
    return me;
  };
  place(root, 0);
  const depth = cols(columns, "dimension").length + 1;
  const colW = 640 / depth, rowH = compact ? 18 : 24, H = Math.max(1, row) * rowH + 8;
  const px = (p: Placed) => 12 + p.x * colW, py = (p: Placed) => 4 + p.y * rowH + rowH / 2;
  const rad = (n: Node) => 3 + 7 * Math.sqrt(root.total ? n.total / root.total : 0);
  const toggle = (id: string) => setOpen((s) => { const t = new Set(s); if (t.has(id)) t.delete(id); else t.add(id); return t; });
  return (
    <figure aria-label={`${m.label} as a tree`} data-testid="tree">
      <div className="overflow-x-auto">
        <svg viewBox={`0 0 ${640 + 160} ${H}`} className="w-full min-w-[560px]" style={{ height: Math.min(H, compact ? 260 : 520) }} role="img">
          {placed.filter((p) => p.parent).map((p) => {
            const a = p.parent!, x0 = px(a), y0 = py(a), x1 = px(p), y1 = py(p), mx = (x0 + x1) / 2;
            return <path key={`l${p.n.id}`} d={`M${x0},${y0}C${mx},${y0} ${mx},${y1} ${x1},${y1}`} fill="none" stroke="var(--ds-line)" strokeWidth={1.2} />;
          })}
          {placed.map((p) => (
            <g key={p.n.id} transform={`translate(${px(p)},${py(p)})`}>
              <circle r={rad(p.n)} fill={p.n.children.length ? (open.has(p.n.id) ? "var(--ds-paper)" : "var(--ds-act)") : "var(--ds-s1)"}
                stroke="var(--ds-act)" strokeWidth={1.5} className={p.n.children.length || onPick ? "cursor-pointer" : undefined}
                onClick={() => (p.n.children.length ? toggle(p.n.id) : p.n.at >= 0 && onPick?.({ column: p.n.column, value: p.n.value, row: [] }))}>
                <title>{p.n.children.length ? (open.has(p.n.id) ? "Fold away" : "Open") : p.n.name}</title>
              </circle>
              <text x={rad(p.n) + 5} y={4} className="fill-ds-ink" style={{ fontSize: compact ? 10 : 12 }}>
                {p.n.name}<tspan className="fill-ds-ink-3"> · {show(p.n.total, m.kind)}</tspan>
              </text>
              {!!p.rest && (
                <text x={colW + 8} y={((p.moreY ?? p.y) - p.y) * rowH + 4} className="cursor-pointer fill-ds-act" style={{ fontSize: 11 }}
                  onClick={() => setMore((s) => new Set(s).add(p.n.id))}>{`+ ${p.rest} more`}</text>
              )}
            </g>
          ))}
        </svg>
      </div>
      <figcaption className="pt-1 text-xs text-ds-ink-3">Click a hollow dot to open it, a filled one to fold it away. Each dot is sized by its share of {show(root.total, m.kind)}.</figcaption>
    </figure>
  );
}

export function Breakdown({ columns, rows, compact }: P) {
  const root = useMemo(() => nest(columns, rows), [columns, rows]);
  const [m] = cols(columns, "measure")[0];
  const dims = cols(columns, "dimension");
  // the path picked so far; to begin with, the largest at every level (where most of it is)
  const [path, setPath] = useState<string[] | null>(null);
  const [all, setAll] = useState<Set<number>>(new Set());
  const chosen: Node[] = [];
  let at = root;
  for (let level = 0; level < dims.length; level++) {
    const id = path ? path[level] : at.children[0]?.id;
    const next = at.children.find((c) => c.id === id);
    if (!next) break;
    chosen.push(next);
    at = next;
  }
  const levels = [root, ...chosen];
  // a click follows that branch here; it doesn't filter the board, so a person can look around freely
  const pick = (level: number, n: Node) => setPath([...chosen.slice(0, level).map((c) => c.id), n.id]);
  return (
    <figure aria-label={`${m.label}, broken down by ${dims.map(([c]) => c.label.toLowerCase()).join(", then ")}`} data-testid="breakdown">
      <div className="flex gap-3 overflow-x-auto pb-1">
        <div className="w-36 shrink-0">
          <div className="mb-1.5 text-xs font-medium text-ds-ink-3">{m.label}</div>
          <div className="rounded-lg border border-ds-act bg-ds-act/10 px-3 py-2">
            <div className="text-xs text-ds-ink-2">All</div>
            <div className="text-lg font-semibold tabular-nums text-ds-ink">{show(root.total, m.kind)}</div>
          </div>
        </div>
        {levels.map((parent, level) => (level >= dims.length || !parent.children.length ? null : (
          <div key={parent.id || "root"} className="w-48 shrink-0">
            <div className="mb-1.5 truncate text-xs font-medium text-ds-ink-3">{dims[level][0].label}{parent.at >= 0 ? ` in ${parent.name}` : ""}</div>
            <div className={compact ? "space-y-1" : "space-y-1.5"}>
              {(all.has(level) ? parent.children : parent.children.slice(0, 8)).map((n) => {
                const on = chosen[level]?.id === n.id;
                const top = parent.children[0]?.total || 1;
                return (
                  <button key={n.id} type="button" onClick={() => pick(level, n)} aria-pressed={on}
                    className={`block w-full rounded-md border px-2 py-1 text-left text-xs ${on ? "border-ds-act bg-ds-act/10" : "border-transparent hover:bg-ds-wash"}`}>
                    <span className="flex justify-between gap-2"><span className="truncate text-ds-ink">{n.name}</span>
                      <span className="tabular-nums text-ds-ink-2">{show(n.total, m.kind)}</span></span>
                    <span className="mt-1 block h-1.5 rounded-full bg-ds-wash"><span className="block h-full rounded-full"
                      style={{ width: `${(n.total / top) * 100}%`, background: on ? "var(--ds-act)" : "var(--ds-s1)" }} /></span>
                  </button>
                );
              })}
              {parent.children.length > 8 && !all.has(level) && (
                <button type="button" onClick={() => setAll((s) => new Set(s).add(level))} className="text-xs font-medium text-ds-act hover:underline">
                  Show all {parent.children.length}</button>
              )}
            </div>
          </div>
        )))}
      </div>
      <figcaption className="pt-1 text-xs text-ds-ink-3">It opens on the largest at each step; click any other to follow it instead.</figcaption>
    </figure>
  );
}

export function Sankey({ columns, rows, compact, onPick }: P) {
  const dims = cols(columns, "dimension");
  const [m, mi] = cols(columns, "measure")[0];
  const W = 640, H = compact ? 220 : 340, nodeW = 10, gap = 6, MAX = 10;
  const model = useMemo(() => {
    // the largest values of each level; the rest of a level are one "Other"
    const keep = dims.map(([, ci]) => {
      const t = new Map<string, number>();
      for (const r of rows) t.set(key(r[ci]), (t.get(key(r[ci])) ?? 0) + Math.max(0, num(r[mi])));
      const order = [...t.keys()].sort((a, b) => (t.get(b) ?? 0) - (t.get(a) ?? 0));
      return new Set(order.slice(0, order.length > MAX ? MAX - 1 : MAX));
    });
    const name = (level: number, r: unknown[]) => (keep[level].has(key(r[dims[level][1]])) ? key(r[dims[level][1]]) : "\u0001Other");
    const totals = dims.map(() => new Map<string, number>());
    const links = new Map<string, { level: number; from: string; to: string; v: number }>();
    for (const r of rows) {
      const v = Math.max(0, num(r[mi]));
      dims.forEach((_, level) => totals[level].set(name(level, r), (totals[level].get(name(level, r)) ?? 0) + v));
      for (let level = 0; level < dims.length - 1; level++) {
        const k = `${level}\u0000${name(level, r)}\u0000${name(level + 1, r)}`;
        const l = links.get(k) ?? { level, from: name(level, r), to: name(level + 1, r), v: 0 };
        l.v += v;
        links.set(k, l);
      }
    }
    const all = Math.max(1, ...totals.map((t) => [...t.values()].reduce((a, b) => a + b, 0)));
    const most = Math.max(...totals.map((t) => t.size));
    const scale = (H - gap * (most - 1)) / all;
    const pos = totals.map((t, level) => {
      const out = new Map<string, { y: number; h: number; inY: number; outY: number }>();
      let y = 0;
      for (const [n, v] of [...t.entries()].sort((a, b) => (a[0] === "\u0001Other" ? 1 : b[0] === "\u0001Other" ? -1 : b[1] - a[1]))) {
        const h = Math.max(1, v * scale);
        out.set(n, { y, h, inY: y, outY: y });
        y += h + gap;
      }
      return { level, out, x: dims.length > 1 ? (level * (W - nodeW)) / (dims.length - 1) : 0 };
    });
    const bands = [...links.values()].sort((a, b) => b.v - a.v).map((l) => {
      const a = pos[l.level].out.get(l.from)!, b = pos[l.level + 1].out.get(l.to)!, w = Math.max(0.5, l.v * scale);
      const y0 = a.outY + w / 2, y1 = b.inY + w / 2;
      a.outY += w; b.inY += w;
      return { ...l, w, y0, y1, x0: pos[l.level].x + nodeW, x1: pos[l.level + 1].x };
    });
    return { pos, bands, totals };
  }, [columns, rows, mi, H]);
  const label = (level: number, n: string) => (n === "\u0001Other" ? "Other" : show(n === "" ? null : n, dims[level][0].kind));
  const firsts = [...model.pos[0].out.keys()];
  return (
    <figure aria-label={`${m.label} flowing from ${dims.map(([c]) => c.label.toLowerCase()).join(" to ")}`} data-testid="sankey">
      <svg viewBox={`-4 -4 ${W + 8} ${H + 8}`} className={`${compact ? "h-56" : "h-[22rem]"} w-full overflow-visible`} role="img">
        {model.bands.map((b, k) => (
          <path key={k} d={`M${b.x0},${b.y0}C${(b.x0 + b.x1) / 2},${b.y0} ${(b.x0 + b.x1) / 2},${b.y1} ${b.x1},${b.y1}`}
            fill="none" strokeWidth={b.w} stroke={SERIES[(b.level === 0 ? firsts.indexOf(b.from) : 7) % SERIES.length]} strokeOpacity={0.35}>
            <title>{`${label(b.level, b.from)} → ${label(b.level + 1, b.to)}: ${show(b.v, m.kind)}`}</title>
          </path>
        ))}
        {model.pos.map((p) => [...p.out.entries()].map(([n, at], k) => (
          <g key={`${p.level}${n}`}>
            <rect x={p.x} y={at.y} width={nodeW} height={at.h} rx={2} fill={p.level === 0 ? SERIES[k % SERIES.length] : "var(--ds-ink-2)"}
              className={onPick && n !== "\u0001Other" ? "cursor-pointer" : undefined}
              onClick={onPick && n !== "\u0001Other" ? () => onPick({ column: dims[p.level][0], value: n === "" ? null : n, row: [] }) : undefined}>
              <title>{`${label(p.level, n)}: ${show(model.totals[p.level].get(n), m.kind)}`}</title>
            </rect>
            {at.h >= 9 && (
              <text x={p.level === model.pos.length - 1 ? p.x - 5 : p.x + nodeW + 5} y={at.y + at.h / 2 + 4}
                textAnchor={p.level === model.pos.length - 1 ? "end" : "start"} className="fill-ds-ink" style={{ fontSize: compact ? 10 : 12 }}>{label(p.level, n)}</text>
            )}
          </g>
        )))}
      </svg>
      <figcaption className="flex justify-between gap-2 pt-1 text-xs text-ds-ink-3">{dims.map(([c]) => <span key={c.key}>{c.label}</span>)}</figcaption>
    </figure>
  );
}

// ── a network: each value a dot, each row a line between its two ──────────

export function Graph({ columns, rows, compact, onPick }: P) {
  const [[a, ai], [b, bi]] = cols(columns, "dimension") as [readonly [Column, number], readonly [Column, number]];
  const [m, mi] = cols(columns, "measure")[0];
  const W = 640, H = compact ? 260 : 400;
  const net = useMemo(() => {
    const weight = new Map<string, number>(), side = new Map<string, number>();
    const edges: { s: string; t: string; v: number }[] = [];
    for (const r of rows) {
      const s = key(r[ai]), t = key(r[bi]), v = Math.max(0, num(r[mi]));
      if (!s || !t) continue;
      edges.push({ s, t, v });
      weight.set(s, (weight.get(s) ?? 0) + v); weight.set(t, (weight.get(t) ?? 0) + v);
      side.set(s, (side.get(s) ?? 0) | 1); side.set(t, (side.get(t) ?? 0) | 2);
    }
    const names = [...weight.keys()].sort((x, y) => (weight.get(y) ?? 0) - (weight.get(x) ?? 0)).slice(0, 60);
    const at = new Map(names.map((n, k) => [n, k]));
    const kept = edges.filter((e) => at.has(e.s) && at.has(e.t));
    // a force layout from the same start every time: dots push apart, lines pull together, all drift to the middle
    const xs = names.map((_, k) => W / 2 + (W / 3) * Math.cos((2 * Math.PI * k) / names.length));
    const ys = names.map((_, k) => H / 2 + (H / 3) * Math.sin((2 * Math.PI * k) / names.length));
    const kk = Math.sqrt((W * H) / Math.max(1, names.length)) * 0.6;
    for (let it = 0, heat = W / 10; it < 300; it++, heat *= 0.985) {
      const dx = names.map(() => 0), dy = names.map(() => 0);
      for (let i = 0; i < names.length; i++) for (let j = i + 1; j < names.length; j++) {
        const ex = xs[i] - xs[j], ey = ys[i] - ys[j], d = Math.max(1, Math.hypot(ex, ey)), f = (kk * kk) / d;
        dx[i] += (ex / d) * f; dy[i] += (ey / d) * f; dx[j] -= (ex / d) * f; dy[j] -= (ey / d) * f;
      }
      for (const e of kept) {
        const i = at.get(e.s)!, j = at.get(e.t)!;
        const ex = xs[i] - xs[j], ey = ys[i] - ys[j], d = Math.max(1, Math.hypot(ex, ey)), f = (d * d) / kk;
        dx[i] -= (ex / d) * f; dy[i] -= (ey / d) * f; dx[j] += (ex / d) * f; dy[j] += (ey / d) * f;
      }
      for (let i = 0; i < names.length; i++) {
        dx[i] += (W / 2 - xs[i]) * 0.05; dy[i] += (H / 2 - ys[i]) * 0.05;
        const d = Math.max(1, Math.hypot(dx[i], dy[i])), step = Math.min(d, heat);
        xs[i] = Math.max(16, Math.min(W - 16, xs[i] + (dx[i] / d) * step));
        ys[i] = Math.max(30, Math.min(H - 16, ys[i] + (dy[i] / d) * step));      // room above for its name
      }
    }
    const top = Math.max(1, ...names.map((n) => weight.get(n) ?? 0)), topE = Math.max(1, ...kept.map((e) => e.v));
    return { names, xs, ys, at, kept, weight, side, top, topE, left: weight.size - names.length };
  }, [rows, ai, bi, mi, W, H]);
  const colour = (n: string) => ["", "var(--ds-s1)", "var(--ds-s3)", "var(--ds-s2)"][net.side.get(n) ?? 1];
  return (
    <figure aria-label={`${m.label} between ${a.label.toLowerCase()} and ${b.label.toLowerCase()}`} data-testid="graph">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full rounded-lg bg-ds-wash/40" role="img">
        {net.kept.map((e, k) => {
          const i = net.at.get(e.s)!, j = net.at.get(e.t)!;
          return <line key={k} x1={net.xs[i]} y1={net.ys[i]} x2={net.xs[j]} y2={net.ys[j]} stroke="var(--ds-ink-3)" strokeOpacity={0.45}
            strokeWidth={0.8 + (e.v / net.topE) * 5}><title>{`${e.s} — ${e.t}: ${show(e.v, m.kind)}`}</title></line>;
        })}
        {net.names.map((n, k) => {
          const r = 4 + 12 * Math.sqrt((net.weight.get(n) ?? 0) / net.top);
          const col = (net.side.get(n) ?? 1) & 1 ? a : b;
          return (
            <g key={n}>
              <circle cx={net.xs[k]} cy={net.ys[k]} r={r} fill={colour(n)} stroke="var(--ds-paper)" strokeWidth={1.5}
                className={onPick ? "cursor-pointer" : undefined} onClick={onPick ? () => onPick({ column: col, value: n, row: [] }) : undefined}>
                <title>{`${show(n, col.kind)}: ${show(net.weight.get(n), m.kind)}`}</title>
              </circle>
              {k < (compact ? 8 : 16) && <text x={net.xs[k]} y={net.ys[k] - r - 3} textAnchor="middle" className="fill-ds-ink" style={{ fontSize: 11 }}>{show(n, col.kind)}</text>}
            </g>
          );
        })}
      </svg>
      <Legend names={[a.label, b.label, "Both"]} colours={["var(--ds-s1)", "var(--ds-s3)", "var(--ds-s2)"]} />
      {net.left > 0 && <p className="pt-1 text-xs text-ds-ink-3">The {net.names.length} busiest of {net.names.length + net.left} are shown.</p>}
    </figure>
  );
}

// ── a calendar: a square a day, coloured by its value ──────────────────────

export function Calendar({ columns, rows, compact, onPick }: P) {
  const [d, di] = cols(columns, "dimension")[0];
  const [m, mi] = cols(columns, "measure")[0];
  const byDay = new Map(rows.map((r) => [String(r[di]).slice(0, 10), num(r[mi])]));
  const days = [...byDay.keys()].filter((k) => /^\d{4}-\d{2}-\d{2}$/.test(k)).sort();
  if (!days.length) return <p className="py-6 text-sm text-ds-ink-2">There are no days here to put on a calendar.</p>;
  const top = Math.max(1, ...byDay.values());
  const cell = compact ? 9 : 12;
  const utc = (s: string) => new Date(`${s}T00:00:00Z`);
  const years = [...new Set(days.map((k) => k.slice(0, 4)))].slice(-3);
  const shade = (v: number | undefined) => (v === undefined ? "var(--ds-wash)" : v <= 0 ? "var(--ds-line)" : `color-mix(in oklch, var(--ds-act) ${Math.round(18 + 82 * (v / top))}%, var(--ds-paper))`);
  return (
    <figure aria-label={`${m.label} on each day`} className="space-y-3" data-testid="calendar">
      {years.map((y) => {
        const first = utc(`${y}-01-01`), offset = first.getUTCDay();
        const n = (Date.UTC(Number(y) + 1, 0, 1) - first.getTime()) / 86400000;
        const weeks = Math.ceil((n + offset) / 7);
        return (
          <div key={y} className="overflow-x-auto">
            <div className="mb-1 text-xs font-medium text-ds-ink-2">{y}</div>
            <svg viewBox={`0 0 ${weeks * (cell + 2) + 2} ${7 * (cell + 2) + 14}`} style={{ width: weeks * (cell + 2) + 2, maxWidth: "none" }} role="img">
              {Array.from({ length: 12 }, (_, mo) => {
                const at = (Date.UTC(Number(y), mo, 1) - first.getTime()) / 86400000;
                return <text key={mo} x={Math.floor((at + offset) / 7) * (cell + 2) + 1} y={9} className="fill-ds-ink-3" style={{ fontSize: 8 }}>
                  {new Date(Date.UTC(2000, mo, 1)).toLocaleString(undefined, { month: "short", timeZone: "UTC" })}</text>;
              })}
              {Array.from({ length: n }, (_, i) => {
                const day = new Date(first.getTime() + i * 86400000).toISOString().slice(0, 10);
                const v = byDay.get(day);
                return (
                  <rect key={day} x={Math.floor((i + offset) / 7) * (cell + 2) + 1} y={14 + ((i + offset) % 7) * (cell + 2)} width={cell} height={cell} rx={2}
                    fill={shade(v)} className={onPick && v !== undefined ? "cursor-pointer" : undefined}
                    onClick={onPick && v !== undefined ? () => onPick({ column: d, value: day, row: [] }) : undefined}>
                    <title>{`${day}: ${v === undefined ? "nothing" : show(v, m.kind)}`}</title>
                  </rect>
                );
              })}
            </svg>
          </div>
        );
      })}
      <figcaption className="flex items-center gap-2 text-xs text-ds-ink-3">
        <span>Less</span>{[0.05, 0.3, 0.55, 0.8, 1].map((f) => <span key={f} className="h-2.5 w-2.5 rounded-sm" style={{ background: shade(f * top) }} />)}<span>More, up to {show(top, m.kind)}</span>
        {new Set(days.map((k) => k.slice(0, 4))).size > years.length && <span>· the last {years.length} years are shown</span>}
      </figcaption>
    </figure>
  );
}

// ── a timeline: a bar from each start to its end ───────────────────────────

export function Gantt({ columns, rows, compact, onPick }: P) {
  const [all, setAll] = useState(false);
  const listed = columns.some((c) => c.role === "column");
  const dated = columns.map((c, i) => [c, i] as const).filter(([c]) => (c.kind === "date" || c.kind === "time") && c.role !== "dimension"
    && (listed ? c.role === "column" : c.role === "measure"));
  const name = listed ? columns.findIndex((c) => c.role === "column" && c.kind !== "date" && c.kind !== "time") : columns.findIndex((c) => c.role === "dimension");
  if (dated.length < 2) return <p className="py-6 text-sm text-ds-ink-2">A timeline needs a start date and an end date.</p>;
  const [[sc, si], [ec, ei]] = dated;
  const t = (v: unknown) => (v ? Date.parse(String(v)) : NaN);
  const spans = rows.map((r) => ({ r, a: t(r[si]), b: t(r[ei]) })).filter((s) => Number.isFinite(s.a));
  if (!spans.length) return <p className="py-6 text-sm text-ds-ink-2">None of these has a start date.</p>;
  spans.sort((x, y) => x.a - y.a);
  const lo = Math.min(...spans.map((s) => s.a)), hi = Math.max(...spans.map((s) => (Number.isFinite(s.b) ? Math.max(s.a, s.b) : s.a)));
  const span = Math.max(86400000, hi - lo);
  const x = (v: number) => ((v - lo) / span) * 100;
  const shown = all ? spans : spans.slice(0, 40);
  const now = Date.now();
  const label = (r: unknown[]) => (name >= 0 ? show(r[name], columns[name].kind) : "");
  return (
    <figure aria-label={`From ${sc.label.toLowerCase()} to ${ec.label.toLowerCase()}`} className="space-y-1" data-testid="gantt">
      {shown.map(({ r, a, b }, k) => {
        const end = Number.isFinite(b) && b >= a ? b : a;
        return (
          <div key={k} className={`grid items-center gap-3 text-sm ${compact ? "grid-cols-[minmax(0,110px)_minmax(0,1fr)]" : "grid-cols-[minmax(0,180px)_minmax(0,1fr)]"}`}>
            <button type="button" disabled={!onPick || name < 0 || listed} onClick={() => onPick?.({ column: columns[name], value: r[name], row: r })}
              className="truncate text-left text-ds-ink-2 enabled:hover:text-ds-act">{label(r) || "—"}</button>
            <div className={`relative ${compact ? "h-4" : "h-5"} rounded bg-ds-wash/60`}>
              {now >= lo && now <= lo + span && <div className="absolute inset-y-0 w-px bg-ds-bad/60" style={{ left: `${x(now)}%` }} />}
              <div className="absolute inset-y-0.5 rounded" style={{ left: `${x(a)}%`, width: `max(4px, ${x(end) - x(a)}%)`, background: SERIES[k % 4] }}
                title={`${label(r)}: ${show(r[si], sc.kind)} to ${Number.isFinite(b) ? show(r[ei], ec.kind) : "not ended"}`} />
            </div>
          </div>
        );
      })}
      <div className={`grid gap-3 pt-1 text-xs tabular-nums text-ds-ink-3 ${compact ? "grid-cols-[minmax(0,110px)_minmax(0,1fr)]" : "grid-cols-[minmax(0,180px)_minmax(0,1fr)]"}`}>
        <span />
        <div className="relative h-4">
          {(compact ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1]).map((f) => (
            <span key={f} className={`absolute whitespace-nowrap ${f === 0 ? "" : f === 1 ? "-translate-x-full" : "-translate-x-1/2"}`} style={{ left: `${f * 100}%` }}>
              {new Date(lo + f * span).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "2-digit" })}</span>
          ))}
        </div>
      </div>
      <figcaption className="flex flex-wrap gap-3 text-xs text-ds-ink-3">
        <span>Each bar runs from {sc.label.toLowerCase()} to {ec.label.toLowerCase()}{now >= lo && now <= lo + span ? "; the red line is today" : ""}.</span>
        {spans.length > 40 && <button type="button" onClick={() => setAll(!all)} className="font-medium text-ds-act hover:underline">{all ? "Show the first 40" : `Show all ${spans.length}`}</button>}
      </figcaption>
    </figure>
  );
}

// ── countries filled in ────────────────────────────────────────────────────

let world: Promise<Record<string, string>> | null = null;
/** The country outlines (scripts/studio_world_regions.py, from Natural Earth), read once. */
function outlines(): Promise<Record<string, string>> {
  world ??= fetch("/studio-assets/world-regions.json").then((r) => (r.ok ? r.json() : { regions: {} })).then((j) => j.regions ?? {})
    .catch(() => { world = null; return {}; });
  return world;
}

export function Regions({ map, m, d, compact, onPick }: { map: MapData; m: Column; d?: Column; compact: boolean; onPick?: OnPick }) {
  const [shapes, setShapes] = useState<Record<string, string> | null>(null);
  useEffect(() => { let on = true; outlines().then((s) => on && setShapes(s)); return () => { on = false; }; }, []);
  const by = new Map(map.points.map((p) => [p.code, p]));
  const vals = map.points.map((p) => p.value);
  const lo = Math.min(0, ...vals), top = Math.max(1, ...vals);
  const fill = (v: number) => `color-mix(in oklch, var(--ds-act) ${Math.round(15 + 85 * ((v - lo) / (top - lo || 1)))}%, var(--ds-paper))`;
  return (
    <figure className="space-y-2" data-testid="regions">
      <svg role="img" aria-label={`${m.label} by country`} viewBox="0 6 360 142" className={`w-full rounded-xl bg-ds-paper ${compact ? "max-h-56" : ""}`}>
        {shapes === null && <text x={180} y={78} textAnchor="middle" className="fill-ds-ink-3" style={{ fontSize: 6 }}>Drawing the map…</text>}
        {shapes && Object.entries(shapes).map(([code, shape]) => {
          const p = by.get(code);
          return (
            <path key={code} d={shape} fill={p ? fill(p.value) : "var(--ds-line)"} stroke="var(--ds-paper)" strokeWidth={0.25} fillRule="evenodd"
              className={onPick && p && d ? "cursor-pointer hover:opacity-80" : undefined}
              onClick={onPick && p && d ? () => {
                const vs = p.values?.length ? p.values : [p.name];
                onPick({ column: d, value: vs[0], row: [], at: [{ field: d.key, values: vs }] });
              } : undefined}>
              {!code.startsWith("~") && <title>{p ? `${p.name}: ${show(p.value, m.kind)}` : code}</title>}
            </path>
          );
        })}
      </svg>
      <figcaption className="flex flex-wrap items-center gap-2 text-xs text-ds-ink-3">
        <span>{show(lo, m.kind)}</span>
        <span className="h-2 w-28 rounded-full" style={{ background: `linear-gradient(90deg, ${fill(lo)}, ${fill(top)})` }} />
        <span>{show(top, m.kind)}</span>
        <span>· {map.points.length} {map.points.length === 1 ? "country" : "countries"}{map.unplaced.length ? `; not placed: ${map.unplaced.slice(0, 5).join(", ")}${map.unplaced.length > 5 ? "…" : ""}` : ""}</span>
        <span className="ml-auto">Outlines: Natural Earth</span>
      </figcaption>
    </figure>
  );
}

// ── a word cloud: each word sized by its value ─────────────────────────────

export function WordCloud({ columns, rows, compact, onPick }: P) {
  const [d, di] = cols(columns, "dimension")[0];
  const [m, mi] = cols(columns, "measure")[0];
  const W = 640, H = compact ? 220 : 320;
  const laid = useMemo(() => {
    const words = rows.map((r) => ({ r, text: show(r[di], d.kind), v: Math.max(0, num(r[mi])) })).filter((w) => w.v > 0 && w.text !== "—")
      .sort((a, b) => b.v - a.v).slice(0, 80);
    const top = Math.max(1, ...words.map((w) => w.v));
    const [small, big] = compact ? [10, 34] : [12, 50];
    const boxes: { x: number; y: number; w: number; h: number }[] = [];
    const out: { r: unknown[]; text: string; v: number; x: number; y: number; size: number; k: number }[] = [];
    words.forEach((w, k) => {
      const size = small + (big - small) * Math.sqrt(w.v / top);
      const bw = w.text.length * size * 0.56 + 4, bh = size * 1.05;
      // along a spiral out from the middle, the first place it overlaps nothing
      for (let t = 0; t < 1400; t++) {
        const a = t * 0.18, rr = 2.2 * a;
        const cx = W / 2 + rr * Math.cos(a) * 1.6, cy = H / 2 + rr * Math.sin(a);
        const box = { x: cx - bw / 2, y: cy - bh / 2, w: bw, h: bh };
        if (box.x < 0 || box.y < 0 || box.x + bw > W || box.y + bh > H) continue;
        if (boxes.some((o) => box.x < o.x + o.w && box.x + box.w > o.x && box.y < o.y + o.h && box.y + box.h > o.y)) continue;
        boxes.push(box);
        out.push({ ...w, x: cx, y: cy, size, k });
        break;
      }
    });
    return { out, left: words.length - out.length + Math.max(0, rows.length - 80) };
  }, [rows, di, mi, d.kind, compact, H]);
  return (
    <figure aria-label={`${m.label} by ${d.label.toLowerCase()}, as words`} data-testid="wordcloud">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img">
        {laid.out.map((w) => (
          <text key={w.k} x={w.x} y={w.y} textAnchor="middle" dominantBaseline="central" fill={SERIES[w.k % SERIES.length]}
            className={`font-semibold ${onPick ? "cursor-pointer hover:opacity-75" : ""}`} style={{ fontSize: w.size }}
            onClick={onPick ? () => onPick({ column: d, value: w.r[di], row: w.r }) : undefined}>
            {w.text}<title>{`${w.text}: ${show(w.v, m.kind)}`}</title>
          </text>
        ))}
      </svg>
      <figcaption className="pt-1 text-xs text-ds-ink-3">Each word is sized by {m.label.toLowerCase()}.{laid.left > 0 ? ` ${laid.left} smaller ones didn't fit.` : ""}</figcaption>
    </figure>
  );
}
