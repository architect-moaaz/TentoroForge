"use client";
// An answer drawn the way the engine picked (`query.pick_chart`): one number,
// bars for a few categories, a line over time, else a table — plus the answer
// said in one sentence. Plain elements and one SVG — no chart library, so it
// draws the same here, on a board, on a link and in every export.

import { useState } from "react";
import { sayAnswer, show, type Answer, type Column } from "@/lib/data-studio";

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

export function AnswerChart({ chart, columns, rows, compact = false }: { chart: string; columns: Column[]; rows: unknown[][]; compact?: boolean }) {
  const dims = columns.map((c, i) => [c, i] as const).filter(([c]) => c.role === "dimension");
  const measures = columns.map((c, i) => [c, i] as const).filter(([c]) => c.role === "measure");
  if (!rows.length) {
    return <p className="py-8 text-sm text-ds-ink-2">Nothing matches. Try a longer period, or fewer conditions.</p>;
  }
  if (chart === "number" && measures.length) {
    const [m, i] = measures[0];
    return (
      <div className={compact ? "py-1" : "py-3"}>
        <div className={`font-semibold leading-none tracking-[-0.03em] text-ds-ink tabular-nums ${compact ? "text-4xl" : "text-6xl"}`}>{show(rows[0][i], m.kind)}</div>
        <div className="mt-3 text-sm text-ds-ink-2">{m.label}</div>
      </div>
    );
  }
  if ((chart === "bar" || chart === "line") && dims.length && measures.length) {
    const [d, di] = dims[0];
    const [m, mi] = measures[0];
    if (chart === "bar") return <Bars d={d} di={di} m={m} mi={mi} rows={rows} compact={compact} />;
    return <Line d={d} di={di} m={m} mi={mi} rows={rows} compact={compact} />;
  }
  if (dims.length === 2 && measures.length === 1 && chart === "table") {
    return <Pivot columns={columns} rows={rows} di={[dims[0][1], dims[1][1]]} mi={measures[0][1]} />;
  }
  return <AnswerTable columns={columns} rows={rows} />;
}

/** Two groupings and one value as a cross-table: the first down, the second across, totals at the ends. */
function Pivot({ columns, rows, di, mi }: { columns: Column[]; rows: unknown[][]; di: [number, number]; mi: number }) {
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
                    <td key={i} className="whitespace-nowrap px-3 py-2 text-right text-ds-ink"
                      style={v ? { backgroundColor: `color-mix(in oklab, var(--ds-act) ${Math.round((v / max) * 22)}%, transparent)` } : undefined}>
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

function Bars({ d, di, m, mi, rows, compact }: { d: Column; di: number; m: Column; mi: number; rows: unknown[][]; compact: boolean }) {
  const [all, setAll] = useState(false);
  const vals = rows.map((r) => Number(r[mi]) || 0);
  const max = Math.max(1, ...vals);
  // the leaders are lit; when every bar is level, all of them are
  const best = Math.max(...vals);
  const level = vals.every((v) => v === best);
  const shown = all ? rows : rows.slice(0, MAX_BARS);
  return (
    <figure aria-label={`${m.label} by ${d.label}`} className="space-y-2">
      <div className={compact ? "space-y-1.5" : "space-y-2"}>
        {shown.map((r, k) => {
          const lead = vals[k] === best && !level;
          return (
            <div key={k} className={`grid items-center gap-3 text-sm ${compact ? "grid-cols-[minmax(0,110px)_minmax(0,1fr)_auto]" : "grid-cols-[minmax(0,180px)_minmax(0,1fr)_auto]"}`}>
              <span className={`truncate ${lead ? "font-medium text-ds-ink" : "text-ds-ink-2"}`} title={String(r[di] ?? "")}>{show(r[di], d.kind)}</span>
              <div className={`${compact ? "h-4" : "h-6"} overflow-hidden rounded-md bg-ds-wash`}>
                <div className={`ds-grow h-full rounded-md ${lead || level ? "bg-ds-act" : "bg-ds-rest"}`}
                  style={{ width: `${Math.max(1.5, (vals[k] / max) * 100)}%`, animationDelay: `${Math.min(k, 10) * 35}ms` }} />
              </div>
              <span className={`tabular-nums ${lead ? "font-semibold text-ds-ink" : "text-ds-ink-2"}`}>{show(r[mi], m.kind)}</span>
            </div>
          );
        })}
      </div>
      <figcaption className="flex flex-wrap items-center gap-3 pt-1 text-xs text-ds-ink-3">
        <span>{m.label} by {d.label.toLowerCase()}</span>
        {rows.length > MAX_BARS && (
          <button type="button" onClick={() => setAll(!all)} className="font-medium text-ds-act hover:underline">
            {all ? "Show the top 12" : `Show all ${rows.length}`}
          </button>
        )}
      </figcaption>
    </figure>
  );
}

function Line({ d, di, m, mi, rows, compact }: { d: Column; di: number; m: Column; mi: number; rows: unknown[][]; compact: boolean }) {
  const vals = rows.map((r) => Number(r[mi]) || 0);
  const w = 640, h = compact ? 160 : 240, padX = 6, padY = 14;
  const max = Math.max(1, ...vals) * 1.15;   // headroom, so a flat run reads as a line, not a wall
  const step = vals.length > 1 ? (w - padX * 2) / (vals.length - 1) : 0;
  const x = (k: number) => padX + k * step;
  const y = (v: number) => h - padY - (v / max) * (h - padY * 2);
  const pts = vals.map((v, k) => `${x(k)},${y(v)}`).join(" ");
  const area = `${x(0)},${h - padY} ${pts} ${x(vals.length - 1)},${h - padY}`;
  const last = vals.length - 1;
  const mid = Math.floor(last / 2);
  return (
    <figure aria-label={`${m.label} over ${d.label}`}>
      <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className={`${compact ? "h-40" : "h-60"} w-full overflow-visible`} role="img"
        aria-label={`${m.label} from ${show(rows[0][di], d.kind)} to ${show(rows[last][di], d.kind)}`}>
        {[0.25, 0.5, 0.75].map((f) => (
          <line key={f} x1={0} x2={w} y1={y(max * f)} y2={y(max * f)} className="stroke-ds-line" strokeWidth={1} vectorEffect="non-scaling-stroke" />
        ))}
        <polygon points={area} className="fill-ds-act/10" />
        <polyline points={pts} fill="none" className="stroke-ds-act" strokeWidth={2.5} strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
        {vals.map((v, k) => (
          <circle key={k} cx={x(k)} cy={y(v)} r={k === last ? 4.5 : 2.5} className={k === last ? "fill-ds-act" : "fill-ds-paper stroke-ds-act"} strokeWidth={1.5} vectorEffect="non-scaling-stroke">
            <title>{`${show(rows[k][di], d.kind)}: ${show(rows[k][mi], m.kind)}`}</title>
          </circle>
        ))}
      </svg>
      <div className="mt-2 flex justify-between gap-2 text-xs text-ds-ink-3">
        <span>{show(rows[0][di], d.kind)}</span>
        {last > 1 && <span>{show(rows[mid][di], d.kind)}</span>}
        <span className="font-medium text-ds-ink">{show(rows[last][di], d.kind)}: {show(rows[last][mi], m.kind)}</span>
      </div>
      <figcaption className="pt-1 text-xs text-ds-ink-3">{m.label} by {d.bucket ?? ""} of {d.label.toLowerCase()}</figcaption>
    </figure>
  );
}

export function AnswerTable({ columns, rows }: { columns: Column[]; rows: unknown[][] }) {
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
              {r.map((v, i) => (
                <td key={i} className="whitespace-nowrap px-3 py-2 text-ds-ink">{show(v, columns[i]?.kind)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
