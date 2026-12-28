"use client";
// Data Studio — a board's what-if values and switches (docs/plans/2026-12-23-data-studio-power-bi-gaps.md part F).
// A what-if value is a number the viewer slides, named in a report's formula as [Name] ("[Amount] * (1 - [Discount] / 100)").
// A switch changes which field the tiles group by, or which number they show, for every tile that reads its kind of
// record. Neither shows more rows than the viewer may see: they change how the same rows are added up.

import { useMemo, useState } from "react";
import { Plus, SlidersHorizontal, Trash2 } from "lucide-react";
import type { BoardLook, BoardParam, BoardSwitch, Overview } from "@/lib/data-studio";
import { btn, Dialog, field, pick } from "@/components/data-studio/kit";

export function WhatIfBar({ params, switches, values, picks, onValue, onPick }: {
  params: BoardParam[]; switches: BoardSwitch[]; values: Record<string, number>; picks: Record<string, number>;
  onValue: (id: string, v: number) => void; onPick: (id: string, n: number) => void;
}) {
  if (!params.length && !switches.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-2 rounded-xl border border-ds-line bg-ds-paper px-4 py-2.5" role="group" aria-label="What if">
      <SlidersHorizontal className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />
      {params.map((p) => {
        const v = values[p.id] ?? p.value;
        return (
          <label key={p.id} className="flex items-center gap-2 text-sm text-ds-ink-2">
            <span className="font-medium text-ds-ink">{p.name}</span>
            <input type="range" min={p.min} max={p.max} step={p.step} value={v} onChange={(e) => onValue(p.id, Number(e.target.value))}
              className="w-36 accent-[var(--ds-act)]" aria-label={p.name} />
            <input type="number" min={p.min} max={p.max} step={p.step} value={v} aria-label={`${p.name}, exactly`}
              onChange={(e) => { const n = Number(e.target.value); if (Number.isFinite(n)) onValue(p.id, Math.max(p.min, Math.min(p.max, n))); }}
              className="h-8 w-20 rounded-md border border-ds-line bg-ds-paper px-2 text-right tabular-nums text-ds-ink" />
          </label>
        );
      })}
      {switches.map((s) => (
        <label key={s.id} className="flex items-center gap-2 text-sm">
          <span className="font-medium text-ds-ink">{s.name}</span>
          <select value={picks[s.id] ?? s.value} onChange={(e) => onPick(s.id, Number(e.target.value))} className={`${pick} h-8 w-auto py-0`}>
            {s.options.map((o, i) => <option key={i} value={i}>{o.label}</option>)}
          </select>
        </label>
      ))}
    </div>
  );
}

const AGG: [string, string][] = [["sum", "Total"], ["avg", "Average"], ["count", "Count"], ["distinct", "Count different"], ["max", "Largest"], ["min", "Smallest"]];
const uid = (p: string, taken: string[]) => { for (let i = 1; ; i++) if (!taken.includes(`${p}${i}`)) return `${p}${i}`; };

export function WhatIfEditor({ look, overview, onLook, onClose }: {
  look: BoardLook; overview: Overview | undefined; onLook: (l: BoardLook) => void; onClose: () => void;
}) {
  const [params, setParams] = useState<BoardParam[]>(look.params ?? []);
  const [switches, setSwitches] = useState<BoardSwitch[]>(look.switches ?? []);
  const records = useMemo(() => (overview?.apps ?? []).flatMap((a) => a.records.map((r) => ({ ...r, app: a.name }))), [overview]);
  const setP = (i: number, patch: Partial<BoardParam>) => setParams((ps) => ps.map((p, k) => (k === i ? { ...p, ...patch } : p)));
  const setS = (i: number, patch: Partial<BoardSwitch>) => setSwitches((ss) => ss.map((s, k) => (k === i ? { ...s, ...patch } : s)));
  const num = (v: string, d: number) => (Number.isFinite(Number(v)) && v !== "" ? Number(v) : d);
  return (
    <Dialog title="What if" onClose={onClose} width="max-w-3xl"
      footer={<>
        <button type="button" className={btn("secondary")} onClick={onClose}>Cancel</button>
        <button type="button" className={btn("primary")} onClick={() => { onLook({ ...look, params, switches }); onClose(); }}>Done</button>
      </>}>
      <div className="space-y-6">
        <section className="space-y-2">
          <h3 className="text-sm font-semibold text-ds-ink">Values a viewer slides</h3>
          <p className="text-[13px] text-ds-ink-2">Name one in a report’s calculation in square brackets, like <code>[Amount] * (1 - [Discount] / 100)</code>.</p>
          {params.map((p, i) => (
            <div key={p.id} className="grid grid-cols-[1.4fr_repeat(4,1fr)_auto] items-end gap-2">
              <label className="space-y-1"><span className="text-[12px] text-ds-ink-2">Name</span>
                <input className={field} value={p.name} maxLength={40} onChange={(e) => setP(i, { name: e.target.value })} /></label>
              {(["min", "max", "step", "value"] as const).map((k) => (
                <label key={k} className="space-y-1"><span className="text-[12px] text-ds-ink-2">{k === "value" ? "Starts at" : k === "min" ? "From" : k === "max" ? "To" : "Step"}</span>
                  <input className={field} type="number" value={p[k]} onChange={(e) => setP(i, { [k]: num(e.target.value, p[k]) })} /></label>
              ))}
              <button type="button" aria-label={`Remove ${p.name}`} className="mb-2 p-1 text-ds-ink-3 hover:text-ds-bad" onClick={() => setParams((ps) => ps.filter((_, k) => k !== i))}><Trash2 className="h-4 w-4" /></button>
            </div>
          ))}
          {params.length < 6 && (
            <button type="button" className="inline-flex items-center gap-1 text-[13px] font-medium text-ds-act hover:underline"
              onClick={() => setParams((ps) => [...ps, { id: uid("p", ps.map((x) => x.id)), name: "Discount", min: 0, max: 50, step: 1, value: 0 }])}>
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />Add a value
            </button>
          )}
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-semibold text-ds-ink">Switches</h3>
          <p className="text-[13px] text-ds-ink-2">A viewer picks what every tile reading that kind of record groups by, or which number it shows.</p>
          {switches.map((s, i) => {
            const rec = records.find((r) => r.key === s.record);
            const usable = (rec?.fields ?? []).filter((f) => !f.sensitive && f.kind !== "id" && f.kind !== "file");
            return (
              <div key={s.id} className="space-y-2 rounded-xl border border-ds-line p-3">
                <div className="grid grid-cols-[1fr_1.4fr_1fr_auto] items-end gap-2">
                  <label className="space-y-1"><span className="text-[12px] text-ds-ink-2">Name</span>
                    <input className={field} value={s.name} maxLength={60} onChange={(e) => setS(i, { name: e.target.value })} /></label>
                  <label className="space-y-1"><span className="text-[12px] text-ds-ink-2">For tiles reading</span>
                    <select className={pick} value={s.record ?? ""} onChange={(e) => setS(i, { record: e.target.value, options: [] })}>
                      <option value="">Pick a kind of record</option>
                      {records.map((r) => <option key={r.key} value={r.key}>{r.name} ({r.app})</option>)}
                    </select></label>
                  <label className="space-y-1"><span className="text-[12px] text-ds-ink-2">It changes</span>
                    <select className={pick} value={s.slot ?? "grouping"} onChange={(e) => setS(i, { slot: e.target.value as BoardSwitch["slot"], options: [] })}>
                      <option value="grouping">what tiles group by</option><option value="value">the number tiles show</option>
                    </select></label>
                  <button type="button" aria-label={`Remove ${s.name}`} className="mb-2 p-1 text-ds-ink-3 hover:text-ds-bad" onClick={() => setSwitches((ss) => ss.filter((_, k) => k !== i))}><Trash2 className="h-4 w-4" /></button>
                </div>
                {rec && s.options.map((o, j) => (
                  <div key={j} className="grid grid-cols-[1fr_1.4fr_1fr_auto] items-end gap-2">
                    <input aria-label="Option shown as" className={field} value={o.label} onChange={(e) => setS(i, { options: s.options.map((x, k) => (k === j ? { ...x, label: e.target.value } : x)) })} />
                    <select aria-label="Field" className={pick} value={o.field ?? ""} onChange={(e) => {
                      const f = usable.find((x) => x.name === e.target.value);
                      setS(i, { options: s.options.map((x, k) => (k === j ? { ...x, field: e.target.value || null, label: x.label || f?.label || "Records" } : x)) });
                    }}>
                      {s.slot === "value" && <option value="">Records (a count)</option>}
                      {usable.filter((f) => s.slot !== "grouping" || !["money", "number"].includes(f.kind)).map((f) => <option key={f.name} value={f.name}>{f.label}</option>)}
                    </select>
                    {s.slot === "value" ? (
                      <select aria-label="Added up as" className={pick} value={o.aggregation ?? (o.field ? "sum" : "count")}
                        onChange={(e) => setS(i, { options: s.options.map((x, k) => (k === j ? { ...x, aggregation: e.target.value } : x)) })}>
                        {AGG.map(([v, w]) => <option key={v} value={v}>{w}</option>)}
                      </select>
                    ) : <span />}
                    <button type="button" aria-label="Remove this option" className="mb-2 p-1 text-ds-ink-3 hover:text-ds-bad" onClick={() => setS(i, { options: s.options.filter((_, k) => k !== j) })}><Trash2 className="h-4 w-4" /></button>
                  </div>
                ))}
                {rec && s.options.length < 8 && (
                  <button type="button" className="inline-flex items-center gap-1 text-[13px] font-medium text-ds-act hover:underline"
                    onClick={() => { const f = usable[s.options.length] ?? usable[0]; setS(i, { options: [...s.options, { label: f?.label ?? "Records", field: f?.name ?? null }] }); }}>
                    <Plus className="h-3.5 w-3.5" aria-hidden="true" />Add an option
                  </button>
                )}
                {rec && s.options.length < 2 && <p className="text-[12px] text-ds-ink-3">A switch needs at least two options.</p>}
              </div>
            );
          })}
          {switches.length < 4 && (
            <button type="button" className="inline-flex items-center gap-1 text-[13px] font-medium text-ds-act hover:underline"
              onClick={() => setSwitches((ss) => [...ss, { id: uid("s", ss.map((x) => x.id)), name: "Split by", slot: "grouping", record: records[0]?.key, options: [], value: 0 }])}>
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />Add a switch
            </button>
          )}
        </section>
      </div>
    </Dialog>
  );
}
