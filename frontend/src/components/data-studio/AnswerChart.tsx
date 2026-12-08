"use client";
// An answer drawn the way the engine picked (`query.pick_chart`): one number,
// bars for a few categories, a line over time, else a table. Plain elements and
// one SVG line — no chart library, so it renders the same in every export later.

import { show, type Column } from "@/lib/data-studio";

export function AnswerChart({ chart, columns, rows }: { chart: string; columns: Column[]; rows: unknown[][] }) {
  const dims = columns.map((c, i) => [c, i] as const).filter(([c]) => c.role === "dimension");
  const measures = columns.map((c, i) => [c, i] as const).filter(([c]) => c.role === "measure");
  if (!rows.length) {
    return <p className="py-8 text-center text-sm text-slate-500">Nothing matches — try a longer period or fewer conditions.</p>;
  }
  if (chart === "number" && measures.length) {
    const [m, i] = measures[0];
    return (
      <div className="py-4">
        <div className="font-semibold tracking-tight text-slate-900 text-5xl tabular-nums dark:text-white">{show(rows[0][i], m.kind)}</div>
        <div className="mt-2 text-sm text-slate-500">{m.label}</div>
      </div>
    );
  }
  if ((chart === "bar" || chart === "line") && dims.length && measures.length) {
    const [d, di] = dims[0];
    const [m, mi] = measures[0];
    const vals = rows.map((r) => Number(r[mi]) || 0);
    const max = Math.max(1, ...vals);
    if (chart === "bar") {
      return (
        <figure className="space-y-2.5" aria-label={`${m.label} by ${d.label}`}>
          {rows.map((r, k) => (
            <div key={k} className="grid grid-cols-[minmax(0,180px)_minmax(0,1fr)_auto] items-center gap-3 text-sm">
              <span className="truncate text-slate-700 dark:text-slate-300" title={String(r[di] ?? "")}>{show(r[di], d.kind)}</span>
              <div className="h-5 rounded bg-slate-100 dark:bg-slate-800">
                <div className="h-5 rounded bg-blue-600" style={{ width: `${Math.max(1, (vals[k] / max) * 100)}%` }} />
              </div>
              <span className="tabular-nums font-medium text-slate-900 dark:text-white">{show(r[mi], m.kind)}</span>
            </div>
          ))}
          <figcaption className="pt-1 text-xs text-slate-500">{m.label} by {d.label.toLowerCase()}</figcaption>
        </figure>
      );
    }
    const w = 640, h = 220, pad = 8;
    const step = vals.length > 1 ? (w - pad * 2) / (vals.length - 1) : 0;
    const pts = vals.map((v, k) => `${pad + k * step},${h - pad - (v / max) * (h - pad * 2)}`).join(" ");
    return (
      <figure aria-label={`${m.label} over ${d.label}`}>
        <svg viewBox={`0 0 ${w} ${h}`} className="h-56 w-full" role="img" aria-label={`${m.label} over time`}>
          <polyline points={pts} fill="none" stroke="currentColor" strokeWidth={2.5} className="text-blue-600" />
          {vals.map((v, k) => (
            <circle key={k} cx={pad + k * step} cy={h - pad - (v / max) * (h - pad * 2)} r={3.5} className="fill-blue-600">
              <title>{`${show(rows[k][di], d.kind)}: ${show(rows[k][mi], m.kind)}`}</title>
            </circle>
          ))}
        </svg>
        <div className="mt-1 flex justify-between text-xs text-slate-500">
          <span>{show(rows[0][di], d.kind)}</span>
          <span>{show(rows[rows.length - 1][di], d.kind)}</span>
        </div>
        <figcaption className="pt-1 text-xs text-slate-500">{m.label} by {d.bucket ?? ""} of {d.label.toLowerCase()}</figcaption>
      </figure>
    );
  }
  return <AnswerTable columns={columns} rows={rows} />;
}

export function AnswerTable({ columns, rows }: { columns: Column[]; rows: unknown[][] }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
      <table className="w-full text-sm tabular-nums">
        <thead className="bg-slate-50 dark:bg-slate-900">
          <tr>
            {columns.map((c) => (
              <th key={c.key} className="whitespace-nowrap px-3 py-2 text-left text-xs font-semibold text-slate-500">{c.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, k) => (
            <tr key={k} className="border-t border-slate-100 dark:border-slate-800">
              {r.map((v, i) => (
                <td key={i} className="whitespace-nowrap px-3 py-2 text-slate-800 dark:text-slate-200">{show(v, columns[i]?.kind)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
