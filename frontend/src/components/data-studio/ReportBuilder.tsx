"use client";
// The sentence builder (spec §3.4): "Show [total payout] by [carrier] for [last month] where [status is Approved]".
// Every blank is a picker in the app's own words; fields can be dragged onto a
// blank; words change the report in view. It edits the same report object Ask writes.

import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Loader2, Plus, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { freshness, studio2, WINDOWS, type Answer, type Overview, type StudioField, type StudioRecord } from "@/lib/data-studio";
import { AnswerChart } from "@/components/data-studio/AnswerChart";

export type Query = {
  from: { record: string };
  measures: { key: string; aggregation: string; field?: string | null }[];
  dimensions?: { field: string; bucket?: string | null }[];
  where?: { field: string; op: string; value?: unknown }[];
  period?: { field: string; window?: string | null } | null;
  show?: string; limit?: number;
};

const AGG_WORDS: Record<string, string> = { count: "Number of records", sum: "Total", avg: "Average", min: "Smallest", max: "Largest", distinct: "Different" };
const OPS = [{ id: "is", w: "is" }, { id: "is_not", w: "is not" }, { id: "gt", w: "is over" }, { id: "lt", w: "is under" },
  { id: "contains", w: "contains" }, { id: "empty", w: "is empty" }, { id: "not_empty", w: "is filled in" }];
const blank = "rounded-lg border border-dashed border-blue-400 bg-blue-50 px-2 py-1 text-lg font-semibold text-blue-900 dark:border-blue-700 dark:bg-blue-950 dark:text-blue-100";

export function firstQuery(r: StudioRecord): Query {
  return { from: { record: r.key }, measures: [{ key: "m1", aggregation: "count" }], dimensions: [], where: [], period: null };
}

export function ReportBuilder({ orgId, overview, query, onQuery }: {
  orgId: string; overview: Overview; query: Query; onQuery: (q: Query) => void;
}) {
  const records = useMemo(() => overview.apps.flatMap((a) => a.records.map((r) => ({ ...r, app: a.name }))), [overview]);
  const record = records.find((r) => r.key === query.from.record);
  const fields = (record?.fields ?? []).filter((f) => !f.sensitive && f.kind !== "id" && f.kind !== "file");
  const numeric = fields.filter((f) => f.kind === "money" || f.kind === "number");
  const dates = fields.filter((f) => f.kind === "date" || f.kind === "time");
  const groupable = fields.filter((f) => f.kind !== "money" && f.kind !== "number");
  const m = query.measures[0] ?? { key: "m1", aggregation: "count" };
  const d = query.dimensions?.[0];
  const set = (patch: Partial<Query>) => onQuery({ ...query, ...patch });
  const [words, setWords] = useState("");
  const [dragOver, setDragOver] = useState<string | null>(null);

  const { data: answer, error, isFetching } = useQuery({
    queryKey: ["studio-q", orgId, JSON.stringify(query)],
    queryFn: () => studio2.query(orgId, query as unknown as Record<string, unknown>),
    enabled: !!record,
  });
  const change = useMutation({
    mutationFn: () => studio2.change(orgId, words, query as unknown as Record<string, unknown>),
    onSuccess: (r) => { if (r.kind === "answer") { onQuery(r.query as unknown as Query); setWords(""); } },
  });

  const measureValue = m.aggregation === "count" ? "count" : `${m.aggregation}:${m.field}`;
  const pickMeasure = (v: string) => {
    const [aggregation, field] = v.split(":");
    set({ measures: [{ key: "m1", aggregation, field: field || null }] });
  };
  const drop = (blankId: string, name: string) => {
    const f = fields.find((x) => x.name === name);
    if (!f) return;
    if (blankId === "show") set({ measures: [{ key: "m1", aggregation: f.kind === "money" || f.kind === "number" ? "sum" : "distinct", field: f.name }] });
    if (blankId === "by" && f.kind !== "money" && f.kind !== "number") set({ dimensions: [{ field: f.name, bucket: f.kind === "date" || f.kind === "time" ? "month" : null }] });
    if (blankId === "where") set({ where: [...(query.where ?? []), { field: f.name, op: f.choices.length ? "is" : "not_empty", value: f.choices[0] }] });
    setDragOver(null);
  };
  const zone = (id: string) => ({
    onDragOver: (e: React.DragEvent) => { e.preventDefault(); setDragOver(id); },
    onDragLeave: () => setDragOver(null),
    onDrop: (e: React.DragEvent) => { e.preventDefault(); drop(id, e.dataTransfer.getData("text/field")); },
    className: dragOver === id ? "rounded-xl ring-2 ring-blue-500" : "",
  });

  return (
    <div className="flex flex-col gap-6 lg:flex-row">
      <div className="min-w-0 flex-1 space-y-5">
        <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <label className="flex flex-wrap items-center gap-2 text-sm text-slate-600 dark:text-slate-300">Look at
            <select value={query.from.record} onChange={(e) => { const r = records.find((x) => x.key === e.target.value); if (r) onQuery(firstQuery(r)); }}
              className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-950">
              {overview.apps.map((a) => (
                <optgroup key={a.short_id} label={a.name}>{a.records.map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}</optgroup>
              ))}
            </select>
          </label>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-3 text-lg text-slate-800 dark:text-slate-100">
            <span {...zone("show")}><span className="mr-2">Show</span>
              <select aria-label="What to show" value={measureValue} onChange={(e) => pickMeasure(e.target.value)} className={blank}>
                <option value="count">{AGG_WORDS.count}</option>
                {numeric.flatMap((f) => ["sum", "avg", "min", "max"].map((a) => <option key={`${a}:${f.name}`} value={`${a}:${f.name}`}>{AGG_WORDS[a]} {f.label.toLowerCase()}</option>))}
                {groupable.filter((f) => f.kind !== "date" && f.kind !== "time").map((f) => <option key={`distinct:${f.name}`} value={`distinct:${f.name}`}>Different {f.label.toLowerCase()}</option>)}
              </select>
            </span>
            <span {...zone("by")} className={`${zone("by").className} flex items-center gap-2`}>by
              <select aria-label="Group by" value={d?.field ?? ""} onChange={(e) => {
                const f = fields.find((x) => x.name === e.target.value);
                set({ dimensions: f ? [{ field: f.name, bucket: f.kind === "date" || f.kind === "time" ? "month" : null }] : [] });
              }} className={blank}>
                <option value="">nothing</option>
                {groupable.map((f) => <option key={f.name} value={f.name}>{f.label.toLowerCase()}</option>)}
              </select>
              {d && dates.some((x) => x.name === d.field) && (
                <select aria-label="Group dates by" value={d.bucket ?? "month"} onChange={(e) => set({ dimensions: [{ field: d.field, bucket: e.target.value }] })} className={blank}>
                  {["day", "week", "month", "quarter", "year"].map((b) => <option key={b} value={b}>{b}</option>)}
                </select>
              )}
            </span>
            {dates.length > 0 && (
              <span className="flex items-center gap-2">for
                <select aria-label="Period" value={query.period?.window ?? "all"} onChange={(e) => set({
                  period: e.target.value === "all" ? null : { field: query.period?.field ?? dates[0].name, window: e.target.value } })} className={blank}>
                  {WINDOWS.map((w) => <option key={w.id} value={w.id}>{w.label.toLowerCase()}</option>)}
                </select>
                {query.period && dates.length > 1 && (
                  <select aria-label="By which date" value={query.period.field} onChange={(e) => set({ period: { ...query.period!, field: e.target.value } })}
                    className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-950">
                    {dates.map((f) => <option key={f.name} value={f.name}>by {f.label.toLowerCase()}</option>)}
                  </select>
                )}
              </span>
            )}
          </div>
          <div {...zone("where")} className={`${zone("where").className} flex flex-wrap items-center gap-2`}>
            <span className="text-lg text-slate-800 dark:text-slate-100">where</span>
            {(query.where ?? []).map((c, i) => <Condition key={i} cond={c} fields={fields}
              onChange={(n) => set({ where: (query.where ?? []).map((x, k) => (k === i ? n : x)) })}
              onRemove={() => set({ where: (query.where ?? []).filter((_, k) => k !== i) })} />)}
            <button type="button" onClick={() => fields[0] && set({ where: [...(query.where ?? []), { field: fields[0].name, op: "is", value: fields[0].choices[0] ?? "" }] })}
              className="inline-flex items-center gap-1 rounded-md border border-dashed border-slate-300 px-2 py-1 text-sm text-slate-600 dark:border-slate-600 dark:text-slate-300">
              <Plus className="h-3.5 w-3.5" />Add a condition
            </button>
          </div>
          <form className="flex flex-wrap gap-2 rounded-lg bg-slate-50 p-2 dark:bg-slate-950" onSubmit={(e) => { e.preventDefault(); if (words.trim()) change.mutate(); }}>
            <label htmlFor="change-words" className="self-center pl-1 text-sm text-slate-500">Or say it:</label>
            <input id="change-words" value={words} onChange={(e) => setWords(e.target.value)} placeholder="e.g. make it weekly and only open ones"
              className="min-w-0 flex-1 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900" />
            <button type="submit" disabled={change.isPending || !words.trim()} className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50 dark:bg-white dark:text-slate-900">
              {change.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}Change it
            </button>
          </form>
          {change.data && change.data.kind !== "answer" && (
            <p className="text-sm text-amber-800 dark:text-amber-300">{change.data.kind === "clarify" ? change.data.clarify.question : change.data.cannot}</p>
          )}
        </section>
        <Result answer={answer} error={error} loading={isFetching} show={query.show ?? "auto"} onShow={(show) => set({ show })} />
      </div>
      <aside className="w-full shrink-0 space-y-2 lg:w-64">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Fields — drag onto a blank</h2>
        {fields.map((f) => <FieldChip key={f.name} f={f} />)}
      </aside>
    </div>
  );
}

function FieldChip({ f }: { f: StudioField }) {
  const tag = { money: "$", number: "#", date: "D", time: "T", choice: "≡", link: "→", flag: "✓", text: "Aa", id: "id", file: "F" }[f.kind];
  return (
    <div draggable onDragStart={(e) => e.dataTransfer.setData("text/field", f.name)}
      className="flex cursor-grab items-center gap-2 rounded-md border border-slate-200 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900">
      <span className="flex h-5 w-6 items-center justify-center rounded bg-slate-100 text-[10px] font-bold text-slate-600 dark:bg-slate-800 dark:text-slate-300">{tag}</span>{f.label}
    </div>
  );
}

function Condition({ cond, fields, onChange, onRemove }: {
  cond: { field: string; op: string; value?: unknown }; fields: StudioField[];
  onChange: (c: { field: string; op: string; value?: unknown }) => void; onRemove: () => void;
}) {
  const f = fields.find((x) => x.name === cond.field);
  const needsValue = cond.op !== "empty" && cond.op !== "not_empty";
  const sel = "rounded-md border border-slate-300 bg-white px-1.5 py-1 text-sm dark:border-slate-700 dark:bg-slate-950";
  return (
    <span className="inline-flex flex-wrap items-center gap-1 rounded-lg bg-blue-50 px-2 py-1 dark:bg-blue-950">
      <select aria-label="Field" value={cond.field} onChange={(e) => onChange({ field: e.target.value, op: "is", value: fields.find((x) => x.name === e.target.value)?.choices[0] ?? "" })} className={sel}>
        {fields.map((x) => <option key={x.name} value={x.name}>{x.label}</option>)}
      </select>
      <select aria-label="Condition" value={cond.op} onChange={(e) => onChange({ ...cond, op: e.target.value })} className={sel}>
        {OPS.filter((o) => !["gt", "lt"].includes(o.id) || f?.kind === "money" || f?.kind === "number" || f?.kind === "date").map((o) => <option key={o.id} value={o.id}>{o.w}</option>)}
      </select>
      {needsValue && (f?.choices.length ? (
        <select aria-label="Value" value={String(cond.value ?? "")} onChange={(e) => onChange({ ...cond, value: e.target.value })} className={sel}>
          {f.choices.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      ) : (
        <input aria-label="Value" value={String(cond.value ?? "")} onChange={(e) => onChange({ ...cond, value: e.target.value })}
          type={f?.kind === "date" ? "date" : "text"} className={`${sel} w-32`} />
      ))}
      <button type="button" aria-label="Remove condition" onClick={onRemove}><X className="h-3.5 w-3.5" /></button>
    </span>
  );
}

function Result({ answer, error, loading, show, onShow }: {
  answer?: Answer; error: unknown; loading: boolean; show: string; onShow: (s: string) => void;
}) {
  return (
    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-2 text-xs text-slate-500">{loading && <Loader2 className="h-3.5 w-3.5 animate-spin" />}{answer ? freshness(answer) : ""}</span>
        <div role="group" aria-label="Chart" className="flex gap-0.5 rounded-lg bg-slate-100 p-0.5 dark:bg-slate-800">
          {["auto", "bar", "line", "table", "number"].map((s) => (
            <button key={s} type="button" onClick={() => onShow(s)} aria-pressed={show === s}
              className={`rounded-md px-2.5 py-1 text-xs font-medium capitalize ${show === s ? "bg-white text-blue-800 shadow-sm dark:bg-slate-900 dark:text-blue-200" : "text-slate-600 dark:text-slate-300"}`}>{s}</button>
          ))}
        </div>
      </div>
      {error ? <p className="text-sm text-amber-800 dark:text-amber-300">{error instanceof ApiError ? error.message : "That report cannot run."}</p>
        : answer ? (<>
          <AnswerChart chart={answer.chart} columns={answer.columns} rows={answer.rows} />
          <p className="text-sm text-slate-600 dark:text-slate-400"><b>How I got this:</b> {answer.how}</p>
          {(answer as Answer & { notes?: string[] }).notes?.map((n) => <p key={n} className="text-xs text-amber-800 dark:text-amber-300">{n}</p>)}
        </>) : null}
    </section>
  );
}

export function useDebounced<T>(v: T, ms = 300): T {
  const [x, setX] = useState(v);
  useEffect(() => { const t = setTimeout(() => setX(v), ms); return () => clearTimeout(t); }, [v, ms]);
  return x;
}
