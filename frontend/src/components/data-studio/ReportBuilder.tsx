"use client";
// The sentence builder (spec §3.4): "From [Claims] show [total payout] by [carrier]
// for [last month] where [status is Approved]". Every blank is a picker in the
// app's own words; fields can be dragged onto a blank; words change the report
// in view. It edits the same report object Ask writes.

import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { BarChart3, Calendar, CheckSquare, ChevronDown, Coins, GripVertical, Hash, Link2, List, Plus, Sparkles, Table2, TrendingUp, Type, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { ago, studio2, WINDOWS, type Answer, type Overview, type StudioField, type StudioRecord } from "@/lib/data-studio";
import { AnswerChart, Sentence } from "@/components/data-studio/AnswerChart";
import { btn, Busy, Notice } from "@/components/data-studio/kit";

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
const KIND_ICON: Record<string, typeof Hash> = { money: Coins, number: Hash, date: Calendar, time: Calendar, choice: List, link: Link2, flag: CheckSquare, text: Type, id: Hash, file: Type };

export function firstQuery(r: StudioRecord): Query {
  return { from: { record: r.key }, measures: [{ key: "m1", aggregation: "count" }], dimensions: [], where: [], period: null };
}

/** A blank in the sentence: a select dressed as the word it stands for. */
function Blank({ label, value, onChange, children, over }: {
  label: string; value: string; onChange: (v: string) => void; children: React.ReactNode; over?: boolean;
}) {
  return (
    <span className={`relative inline-flex items-center rounded-lg transition-shadow ${over ? "ring-2 ring-ds-act ring-offset-2 ring-offset-ds-paper" : ""}`}>
      <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}
        className="cursor-pointer appearance-none [field-sizing:content] rounded-lg border-b-2 border-ds-act/40 bg-ds-act-soft py-0.5 pl-2.5 pr-7 font-semibold text-ds-act hover:border-ds-act focus:outline-none focus-visible:ring-2 focus-visible:ring-ds-act">
        {children}
      </select>
      <ChevronDown className="pointer-events-none absolute right-1.5 h-4 w-4 text-ds-act" aria-hidden="true" />
    </span>
  );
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
  const [dragging, setDragging] = useState(false);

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
    setDragOver(null); setDragging(false);
    if (!f) return;
    if (blankId === "show") set({ measures: [{ key: "m1", aggregation: f.kind === "money" || f.kind === "number" ? "sum" : "distinct", field: f.name }] });
    if (blankId === "by" && f.kind !== "money" && f.kind !== "number") set({ dimensions: [{ field: f.name, bucket: f.kind === "date" || f.kind === "time" ? "month" : null }] });
    if (blankId === "where") set({ where: [...(query.where ?? []), { field: f.name, op: f.choices.length ? "is" : "not_empty", value: f.choices[0] }] });
  };
  const zone = (id: string) => ({
    onDragOver: (e: React.DragEvent) => { e.preventDefault(); setDragOver(id); },
    onDragLeave: () => setDragOver(null),
    onDrop: (e: React.DragEvent) => { e.preventDefault(); drop(id, e.dataTransfer.getData("text/field")); },
  });

  return (
    <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
      <div className="min-w-0 flex-1 space-y-5">
        <section className="space-y-5 rounded-2xl border border-ds-line bg-ds-paper p-6">
          <p className="flex flex-wrap items-center gap-x-2.5 gap-y-3 text-[19px] leading-relaxed text-ds-ink">
            <span>From</span>
            <Blank label="Which records" value={query.from.record} onChange={(v) => { const r = records.find((x) => x.key === v); if (r) onQuery(firstQuery(r)); }}>
              {overview.apps.map((a) => (
                <optgroup key={a.short_id} label={a.name}>{a.records.map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}</optgroup>
              ))}
            </Blank>
            <span>show</span>
            <span {...zone("show")}>
              <Blank label="What to show" value={measureValue} onChange={pickMeasure} over={dragOver === "show"}>
                <option value="count">{AGG_WORDS.count.toLowerCase()}</option>
                {numeric.flatMap((f) => ["sum", "avg", "min", "max"].map((a) => <option key={`${a}:${f.name}`} value={`${a}:${f.name}`}>{AGG_WORDS[a].toLowerCase()} {f.label.toLowerCase()}</option>))}
                {groupable.filter((f) => f.kind !== "date" && f.kind !== "time").map((f) => <option key={`distinct:${f.name}`} value={`distinct:${f.name}`}>different {f.label.toLowerCase()}</option>)}
              </Blank>
            </span>
            <span {...zone("by")} className="inline-flex flex-wrap items-center gap-2.5">
              <span>by</span>
              <Blank label="Group by" value={d?.field ?? ""} over={dragOver === "by"} onChange={(v) => {
                const f = fields.find((x) => x.name === v);
                set({ dimensions: f ? [{ field: f.name, bucket: f.kind === "date" || f.kind === "time" ? "month" : null }] : [] });
              }}>
                <option value="">nothing</option>
                {groupable.map((f) => <option key={f.name} value={f.name}>{f.label.toLowerCase()}</option>)}
              </Blank>
              {d && dates.some((x) => x.name === d.field) && (
                <Blank label="Group dates by" value={d.bucket ?? "month"} onChange={(v) => set({ dimensions: [{ field: d.field, bucket: v }] })}>
                  {["day", "week", "month", "quarter", "year"].map((b) => <option key={b} value={b}>{b}</option>)}
                </Blank>
              )}
            </span>
            {dates.length > 0 && (
              <span className="inline-flex flex-wrap items-center gap-2.5">
                <span>for</span>
                <Blank label="Period" value={query.period?.window ?? "all"} onChange={(v) => set({
                  period: v === "all" ? null : { field: query.period?.field ?? dates[0].name, window: v } })}>
                  {WINDOWS.map((w) => <option key={w.id} value={w.id}>{w.label.toLowerCase()}</option>)}
                </Blank>
                {query.period && dates.length > 1 && (
                  <Blank label="By which date" value={query.period.field} onChange={(v) => set({ period: { ...query.period!, field: v } })}>
                    {dates.map((f) => <option key={f.name} value={f.name}>by {f.label.toLowerCase()}</option>)}
                  </Blank>
                )}
              </span>
            )}
          </p>
          <div {...zone("where")}
            className={`flex flex-wrap items-center gap-2 rounded-xl border border-dashed p-2.5 transition-colors ${dragOver === "where" ? "border-ds-act bg-ds-act-soft/50" : dragging ? "border-ds-act/50" : "border-ds-line"}`}>
            <span className="px-1 text-[15px] text-ds-ink-2">{(query.where ?? []).length ? "Only where" : "All of them, or only where…"}</span>
            {(query.where ?? []).map((c, i) => <Condition key={i} cond={c} fields={fields}
              onChange={(n) => set({ where: (query.where ?? []).map((x, k) => (k === i ? n : x)) })}
              onRemove={() => set({ where: (query.where ?? []).filter((_, k) => k !== i) })} />)}
            <button type="button" onClick={() => fields[0] && set({ where: [...(query.where ?? []), { field: fields[0].name, op: "is", value: fields[0].choices[0] ?? "" }] })}
              className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[13px] font-medium text-ds-act hover:bg-ds-act-soft">
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />Add a condition
            </button>
          </div>
          <form className="flex items-center gap-2 rounded-xl bg-ds-wash p-1.5 pl-3" onSubmit={(e) => { e.preventDefault(); if (words.trim()) change.mutate(); }}>
            <Sparkles className="h-4 w-4 shrink-0 text-ds-act" aria-hidden="true" />
            <label htmlFor="change-words" className="sr-only">Change it in your own words</label>
            <input id="change-words" value={words} onChange={(e) => setWords(e.target.value)} placeholder="Or say what to change, for example: make it weekly and only open ones"
              className="h-9 min-w-0 flex-1 bg-transparent text-sm text-ds-ink outline-none placeholder:text-ds-ink-3" />
            <button type="submit" disabled={change.isPending || !words.trim()} className={btn("secondary", "sm")}><Busy on={change.isPending} />Change it</button>
          </form>
          {change.data && change.data.kind !== "answer" && (
            <Notice tone="warn">{change.data.kind === "clarify" ? change.data.clarify.question : change.data.cannot}</Notice>
          )}
          {change.isError && <Notice tone="bad">{change.error instanceof ApiError ? change.error.message : "That change could not be made. Try picking it in the sentence."}</Notice>}
        </section>
        <Result answer={answer} error={error} loading={isFetching} show={query.show ?? "auto"} onShow={(show) => set({ show })} />
      </div>
      <aside className="w-full shrink-0 lg:sticky lg:top-16 lg:w-64">
        <div className="rounded-2xl border border-ds-line bg-ds-paper p-4">
          <h2 className="text-sm font-semibold text-ds-ink">Fields</h2>
          <p className="mb-3 mt-0.5 text-[13px] text-ds-ink-2">Drag one onto a blue blank.</p>
          <div className="max-h-[60vh] space-y-1 overflow-y-auto">
            {fields.map((f) => <FieldChip key={f.name} f={f} onDrag={setDragging} />)}
            {!fields.length && <p className="text-[13px] text-ds-ink-3">This kind of record has no fields to use.</p>}
          </div>
        </div>
      </aside>
    </div>
  );
}

function FieldChip({ f, onDrag }: { f: StudioField; onDrag: (on: boolean) => void }) {
  const Icon = KIND_ICON[f.kind] ?? Type;
  return (
    <div draggable onDragStart={(e) => { e.dataTransfer.setData("text/field", f.name); onDrag(true); }} onDragEnd={() => onDrag(false)}
      className="group flex cursor-grab items-center gap-2 rounded-lg px-2 py-1.5 text-sm text-ds-ink hover:bg-ds-wash active:cursor-grabbing">
      <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-ds-wash text-ds-ink-2 group-hover:bg-ds-act-soft group-hover:text-ds-act">
        <Icon className="h-3.5 w-3.5" aria-hidden="true" />
      </span>
      <span className="min-w-0 flex-1 truncate">{f.label}</span>
      <GripVertical className="h-3.5 w-3.5 text-ds-ink-3 opacity-0 group-hover:opacity-100" aria-hidden="true" />
    </div>
  );
}

function Condition({ cond, fields, onChange, onRemove }: {
  cond: { field: string; op: string; value?: unknown }; fields: StudioField[];
  onChange: (c: { field: string; op: string; value?: unknown }) => void; onRemove: () => void;
}) {
  const f = fields.find((x) => x.name === cond.field);
  const needsValue = cond.op !== "empty" && cond.op !== "not_empty";
  const sel = "rounded-md border-0 bg-transparent py-0.5 pl-1.5 pr-6 text-[13px] font-medium text-ds-ink focus:outline-none focus-visible:ring-2 focus-visible:ring-ds-act";
  return (
    <span className="inline-flex flex-wrap items-center gap-0.5 rounded-lg bg-ds-act-soft py-0.5 pl-1 pr-1 ring-1 ring-inset ring-ds-act/20">
      <select aria-label="Field" value={cond.field} onChange={(e) => onChange({ field: e.target.value, op: "is", value: fields.find((x) => x.name === e.target.value)?.choices[0] ?? "" })} className={sel}>
        {fields.map((x) => <option key={x.name} value={x.name}>{x.label}</option>)}
      </select>
      <select aria-label="Condition" value={cond.op} onChange={(e) => onChange({ ...cond, op: e.target.value })} className={`${sel} font-normal text-ds-ink-2`}>
        {OPS.filter((o) => !["gt", "lt"].includes(o.id) || f?.kind === "money" || f?.kind === "number" || f?.kind === "date").map((o) => <option key={o.id} value={o.id}>{o.w}</option>)}
      </select>
      {needsValue && (f?.choices.length ? (
        <select aria-label="Value" value={String(cond.value ?? "")} onChange={(e) => onChange({ ...cond, value: e.target.value })} className={sel}>
          {f.choices.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      ) : (
        <input aria-label="Value" value={String(cond.value ?? "")} onChange={(e) => onChange({ ...cond, value: e.target.value })}
          type={f?.kind === "date" ? "date" : "text"} className="w-28 rounded-md border border-ds-line bg-ds-paper px-1.5 py-0.5 text-[13px] text-ds-ink focus:border-ds-act focus:outline-none" />
      ))}
      <button type="button" aria-label="Remove this condition" onClick={onRemove} className="rounded-md p-1 text-ds-ink-3 hover:bg-ds-paper hover:text-ds-bad"><X className="h-3.5 w-3.5" /></button>
    </span>
  );
}

const SHOWS = [
  { id: "auto", label: "Best fit", Icon: Sparkles }, { id: "bar", label: "Bars", Icon: BarChart3 }, { id: "line", label: "Line", Icon: TrendingUp },
  { id: "number", label: "Number", Icon: Hash }, { id: "table", label: "Table", Icon: Table2 },
];

function Result({ answer, error, loading, show, onShow }: {
  answer?: Answer; error: unknown; loading: boolean; show: string; onShow: (s: string) => void;
}) {
  return (
    <section className="overflow-hidden rounded-2xl border border-ds-line bg-ds-paper">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-ds-line px-6 py-3">
        <span className="text-[13px] text-ds-ink-2">{loading ? "Working it out…" : answer ? (answer.source === "production" ? `Live data${answer.synced_at ? `, copied ${ago(answer.synced_at)}` : ""}` : "Preview data from an unpublished app") : ""}</span>
        <div role="group" aria-label="Draw it as" className="flex rounded-lg bg-ds-wash p-0.5 ring-1 ring-inset ring-ds-line">
          {SHOWS.map(({ id, label, Icon }) => (
            <button key={id} type="button" onClick={() => onShow(id)} aria-pressed={show === id} title={label}
              className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium ${show === id ? "bg-ds-paper text-ds-ink shadow-sm" : "text-ds-ink-2 hover:text-ds-ink"}`}>
              <Icon className="h-3.5 w-3.5" aria-hidden="true" /><span className="hidden sm:inline">{label}</span>
            </button>
          ))}
        </div>
      </div>
      <div className={`space-y-5 p-6 transition-opacity ${loading ? "opacity-60" : ""}`}>
        {error ? <Notice tone="warn">{error instanceof ApiError ? error.message : "This report can’t be worked out as it stands. Change a blank above."}</Notice>
          : answer ? (<>
            <Sentence answer={answer} />
            <AnswerChart chart={answer.chart} columns={answer.columns} rows={answer.rows} />
            {(answer as Answer & { notes?: string[] }).notes?.map((n) => <Notice key={n} tone="warn">{n}</Notice>)}
            <p className="border-t border-ds-line pt-4 text-[13px] leading-relaxed text-ds-ink-2"><span className="font-medium text-ds-ink">How I got this: </span>{answer.how}</p>
          </>) : <div className="h-40 animate-pulse rounded-xl bg-ds-wash" />}
      </div>
    </section>
  );
}

export function useDebounced<T>(v: T, ms = 300): T {
  const [x, setX] = useState(v);
  useEffect(() => { const t = setTimeout(() => setX(v), ms); return () => clearTimeout(t); }, [v, ms]);
  return x;
}
