"use client";
// The report builder: fields dragged (or clicked) into Rows, Values and Filters —
// or into Columns for a list of records — functions on each value, calculations
// a person writes or describes in words, and "Generate report". It edits the same
// report object Ask writes (backend services/data_studio/query.py).

import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AreaChart, BarChart3, Braces, Calendar, ChartBarStacked, ChartNoAxesCombined, CheckSquare, ChevronDown, Coins, Filter, FunctionSquare,
  Gauge, Grid3x3, GripVertical, Hash, LayoutGrid, Link2, List, ListChecks, Map as MapIcon, Palette, Pencil, PieChart, Play, Plus,
  Rows3, ScatterChart, Search, Sigma, Sparkles, Table2, TableProperties, Trash2, TrendingUp, Type, Waves, X,
  CalendarDays, CandlestickChart, ChartColumn, ChartGantt, CircleDashed, Cloud, Earth, GalleryVerticalEnd, GitFork, ListTree,
  Network, SunMedium, Target, Workflow, AlignLeft,
} from "lucide-react";
import { ApiError } from "@/lib/api";
import { ago, bucketRange, CHART_WORDS, daysAgo, studio2, WINDOWS, type Answer, type ChartKind, type ColourRule, type DrillBy, type DrillChoices, type Overview, type StudioField, type StudioRecord } from "@/lib/data-studio";
import { AnswerChart, Insights, Sentence } from "@/components/data-studio/AnswerChart";
import { canExplain, Why } from "@/components/data-studio/Why";
import { CalcDialog, type Calc } from "@/components/data-studio/CalcDialog";
import type { Picked } from "@/components/data-studio/charts";
import { atOf, PickBar } from "@/components/data-studio/Drill";
import { btn, Busy, Dialog, Notice } from "@/components/data-studio/kit";
import { starter } from "@/components/data-studio/CustomVisual";

export type ShownAs = "share" | "running_total" | "moving_average" | "rank" | "change" | "pct_change";
export type Measure = { key: string; aggregation: string; field?: string | null; as?: ShownAs | null; over?: number };
export type Query = {
  from: { record: string };
  measures: Measure[];
  dimensions?: { field: string; bucket?: string | null }[];
  /** A matrix only: the grouping that makes its columns. */
  across?: { field: string; bucket?: string | null } | null;
  where?: { field: string; op: string; value?: unknown }[];
  period?: { field: string; window?: string | null } | null;
  /** Beside an earlier period, a target (one value, one grouping at most), or how it was at the end of a past day:
   *  the engine adds the columns. */
  compare?: "previous_period" | "last_year" | { target: number } | { as_at: string } | null;
  /** The records as they were at the end of a past day (YYYY-MM-DD); none for now. */
  as_at?: string | null;
  /** A value above or below a figure shown good, as a warning, or bad. */
  rules?: ColourRule[];
  /** Over time: draw the trend line, and forecast this many periods ahead. */
  analyse?: { trend?: boolean; forecast?: number } | null;
  calcs?: Calc[];
  columns?: string[];
  sort?: { by: string; order: "asc" | "desc" } | null;
  show?: string; limit?: number;
  /** A custom chart: an ECharts option written as JSON, bound to the answer's columns by name (`encode`). */
  visual?: Record<string, unknown> | null;
  /** Where a click goes down to, level by level, widest first (at most four); none, the report's own groupings. */
  drill_path?: { field: string; bucket?: string | null }[] | null;
};

/** A field or a calculation, as the builder handles it. */
type Item = { name: string; label: string; kind: string; choices: string[]; calc?: Calc; via?: string };

const FUNCS: { id: string; w: string; needs?: "number" | "order" }[] = [
  { id: "count", w: "Count" }, { id: "sum", w: "Sum", needs: "number" }, { id: "avg", w: "Average", needs: "number" },
  { id: "median", w: "Middle value", needs: "number" }, { id: "min", w: "Smallest", needs: "order" },
  { id: "max", w: "Largest", needs: "order" }, { id: "distinct", w: "Count different" },
];
const OPS = [{ id: "is", w: "is" }, { id: "is_not", w: "is not" }, { id: "gt", w: "is over" }, { id: "lt", w: "is under" },
  { id: "contains", w: "contains" }, { id: "empty", w: "is empty" }, { id: "not_empty", w: "is filled in" }];
const KIND_ICON: Record<string, typeof Hash> = {
  money: Coins, number: Hash, date: Calendar, time: Calendar, choice: List, link: Link2, flag: CheckSquare, text: Type, id: Hash, file: Type, place: MapIcon,
};
const SHOW_ICON: Record<ChartKind, typeof Hash> = {
  number: Hash, kpi: Target, bar: BarChart3, line: TrendingUp, area: AreaChart, donut: PieChart, table: Table2,
  stacked: ChartBarStacked, combo: ChartNoAxesCombined, scatter: ScatterChart, funnel: Filter, treemap: LayoutGrid,
  waterfall: Waves, heatmap: Grid3x3, map: MapIcon, matrix: TableProperties, custom: Braces,
  gauge: Gauge, ring: CircleDashed, bullet: AlignLeft, cards: GalleryVerticalEnd, histogram: ChartColumn, boxplot: CandlestickChart,
  sankey: Workflow, sunburst: SunMedium, tree: GitFork, breakdown: ListTree, graph: Network, calendar: CalendarDays,
  gantt: ChartGantt, regions: Earth, wordcloud: Cloud,
};
/** How a value can be shown (backend query.SHOWN_AS); a share is of a count or a total only. */
const SHOWN_AS: { id: ShownAs | ""; w: string; needsRows?: boolean; addsUp?: boolean }[] = [
  { id: "", w: "as it is" }, { id: "share", w: "as % of all", addsUp: true },
  { id: "running_total", w: "as a running total", needsRows: true }, { id: "moving_average", w: "as a 3-step average", needsRows: true },
  { id: "rank", w: "as a rank", needsRows: true }, { id: "change", w: "as change from the one before", needsRows: true },
  { id: "pct_change", w: "as % change from the one before", needsRows: true },
];
/** Offered before the first answer, and whenever the engine hasn't said what fits yet. */
const FIRST_SHOWS: ChartKind[] = ["bar", "line", "donut", "number", "table"];
const isNum = (k: string) => k === "money" || k === "number";
const isDate = (k: string) => k === "date" || k === "time";
const LIMITS = { rows: 2, matrixRows: 3, values: 6, columns: 25 } as const;

/** A comparison that no longer fits what the report became is dropped, so the report never asks for what the engine
 *  would refuse: an earlier period needs a period, a target needs one number with nothing grouped. A matrix keeps
 *  three rows and one across, each value as it is; anything else keeps two rows and no across. */
export function consistent(q0: Query): Query {
  let q = q0;
  if (q.show === "matrix") {
    if (q.measures.some((m) => m.as) || q.compare) q = { ...q, measures: q.measures.map((m) => ({ ...m, as: null })), compare: null };
  } else if (q.across || (q.dimensions ?? []).length > LIMITS.rows) {
    q = { ...q, across: null, dimensions: (q.dimensions ?? []).slice(0, LIMITS.rows) };
  }
  if (!(q.dimensions ?? []).length && q.measures.some((m) => m.as && m.as !== "share")) {
    q = { ...q, measures: q.measures.map((m) => (m.as && m.as !== "share" ? { ...m, as: null } : m)) };
  }
  const c = q.compare;
  if (!c) return q;
  const listLike = !!q.columns?.length || q.measures.length === 0;
  const hasPeriod = !!q.period && !!q.period.window && q.period.window !== "all";
  const keep = !listLike && (typeof c === "string" ? hasPeriod : "as_at" in c ? true : (q.dimensions ?? []).length <= 1 && q.measures.length === 1);
  return keep ? q : { ...q, compare: null };
}

export function firstQuery(r: StudioRecord): Query {
  return { from: { record: r.key }, measures: [{ key: "m1", aggregation: "count" }], dimensions: [], where: [], period: null };
}

function newKey(prefix: string, taken: string[]): string {
  for (let i = 1; ; i++) if (!taken.includes(`${prefix}${i}`)) return `${prefix}${i}`;
}

type Zone = "rows" | "values" | "filters" | "columns" | "across";

export function ReportBuilder({ orgId, overview, query, onQuery }: {
  orgId: string; overview: Overview; query: Query; onQuery: (q: Query) => void;
}) {
  const records = useMemo(() => overview.apps.flatMap((a) => a.records.map((r) => ({ ...r, app: a.name }))), [overview]);
  const record = records.find((r) => r.key === query.from.record);
  const calcs = query.calcs ?? [];
  const fields: Item[] = useMemo(() => [
    ...(record?.fields ?? []).filter((f: StudioField) => !f.sensitive && f.kind !== "id" && f.kind !== "file")
      .map((f) => ({ name: f.name, label: f.label, kind: f.kind, choices: f.choices })),
    ...calcs.map((c) => ({ name: c.key, label: c.label, kind: c.kind ?? "text", choices: [], calc: c })),
    // fields one link away: the claim's carrier's region, the same customer's country in another app
    ...(record?.through ?? []).map((f) => ({ name: f.name, label: f.label, kind: f.kind, choices: f.choices, via: f.via })),
  ], [record, calcs]);
  const byName = (n?: string | null) => fields.find((f) => f.name === n);
  const listMode = !!query.columns?.length || (query.measures.length === 0 && !query.dimensions?.length);
  const set = (patch: Partial<Query>) => onQuery(consistent({ ...query, ...patch }));

  const [find, setFind] = useState("");
  const [over, setOver] = useState<Zone | null>(null);
  const [dragging, setDragging] = useState(false);
  const [menu, setMenu] = useState<string | null>(null);
  const [calcOpen, setCalcOpen] = useState<Calc | "new" | null>(null);
  const [visualOpen, setVisualOpen] = useState(false);
  const [words, setWords] = useState("");

  // ── generating ──
  const [generated, setGenerated] = useState<Query | null>(null);
  const key = JSON.stringify(query);
  const { data: answer, error, isFetching, refetch } = useQuery({
    queryKey: ["studio-q", orgId, JSON.stringify(generated)],
    queryFn: () => studio2.query(orgId, generated as unknown as Record<string, unknown>),
    enabled: !!generated && !!record,
  });
  const generate = () => { if (generated && JSON.stringify(generated) === key) refetch(); else setGenerated(query); };
  const stale = !!generated && JSON.stringify(generated) !== key;
  useEffect(() => { if (!generated && record) setGenerated(query); }, [record]);  // eslint-disable-line react-hooks/exhaustive-deps

  // ── clicking the answer: keep only that, drill down, or the records behind it (plan …-beyond.md part B) ──
  const qc = useQueryClient();
  const [pick, setPick] = useState<Picked | null>(null);
  const [back, setBack] = useState<{ query: Query; said: string }[]>([]);
  const drill = useMutation({
    mutationFn: ({ p, to, by }: { p: Picked; to: "down" | "records"; by?: DrillBy }) =>
      studio2.drill(orgId, (generated ?? query) as unknown as Record<string, unknown>, atOf(p), to, by),
    onSuccess: (a) => {
      const q = a.query as unknown as Query;
      setBack((b) => [...b, { query: generated ?? query, said: a.drilled }]);
      qc.setQueryData(["studio-q", orgId, JSON.stringify(q)], a);      // already answered: no second trip
      onQuery(q); setGenerated(q); setPick(null);
    },
  });
  const keepOnly = (p: Picked) => {
    const r = p.column.bucket ? bucketRange(p.column.bucket, p.value) : null;
    const adds = r ? [{ field: p.column.key, op: "gte", value: r[0] }, { field: p.column.key, op: "lte", value: r[1] }]
      : p.value === null || p.value === undefined || p.value === "" ? [{ field: p.column.key, op: "empty" }]
      : [{ field: p.column.key, op: "is", value: p.value }];
    set({ where: [...where.filter((w) => r || w.field !== p.column.key || w.op !== "is"), ...adds] });
    setPick(null);
  };
  const goBack = () => {
    const last = back[back.length - 1];
    if (!last) return;
    setBack(back.slice(0, -1)); onQuery(last.query); setGenerated(last.query);
  };

  const change = useMutation({
    mutationFn: () => studio2.change(orgId, words, query as unknown as Record<string, unknown>),
    onSuccess: (r) => { if (r.kind === "answer") { const q = r.query as unknown as Query; onQuery(q); setGenerated(q); setWords(""); } },
  });

  // ── putting a field into a zone ──
  const measures = query.measures;
  const dims = query.dimensions ?? [];
  const where = query.where ?? [];
  const columns = query.columns ?? [];
  const matrix = query.show === "matrix";
  const rowLimit = matrix ? LIMITS.matrixRows : LIMITS.rows;
  const put = (zone: Zone, it: Item) => {
    setMenu(null);
    if (zone === "across") {
      if (dims.some((d) => d.field === it.name)) return;
      set({ across: { field: it.name, bucket: isDate(it.kind) ? "month" : null } });
    } else if (zone === "rows") {
      if (dims.some((d) => d.field === it.name) || dims.length >= rowLimit) return;
      set({ dimensions: [...dims, { field: it.name, bucket: isDate(it.kind) ? "month" : null }], columns: undefined,
            measures: measures.length ? measures : [{ key: "m1", aggregation: "count" }] });
    } else if (zone === "values") {
      if (measures.length >= LIMITS.values) return;
      const aggregation = isNum(it.kind) ? "sum" : "distinct";
      set({ measures: [...measures, { key: newKey("m", measures.map((m) => m.key)), aggregation, field: it.name }], columns: undefined });
    } else if (zone === "filters") {
      set({ where: [...where, { field: it.name, op: it.choices.length || it.kind === "flag" ? "is" : "not_empty",
                                value: it.choices[0] ?? (it.kind === "flag" ? "yes" : undefined) }] });
    } else if (zone === "columns") {
      if (columns.includes(it.name) || columns.length >= LIMITS.columns) return;
      set({ columns: [...columns, it.name], measures: [], dimensions: [] });
    }
  };
  const dropProps = (zone: Zone) => ({
    onDragOver: (e: React.DragEvent) => { e.preventDefault(); setOver(zone); },
    onDragLeave: () => setOver(null),
    onDrop: (e: React.DragEvent) => {
      e.preventDefault(); setOver(null); setDragging(false);
      const name = e.dataTransfer.getData("text/field");
      const it = byName(name);
      if (it) put(zone, it);
    },
  });
  /** Reorder inside a zone: drop one chip on another. */
  const move = <T,>(list: T[], from: number, to: number): T[] => {
    const next = [...list];
    const [x] = next.splice(from, 1);
    next.splice(to, 0, x);
    return next;
  };

  const setMode = (list: boolean) => {
    if (list === listMode) return;
    if (list) {
      const start = [...dims.map((d) => d.field), ...measures.map((m) => m.field).filter(Boolean) as string[]];
      set({ columns: start.length ? start : fields.slice(0, 5).map((f) => f.name), measures: [], dimensions: [] });
    } else {
      set({ columns: undefined, measures: [{ key: "m1", aggregation: "count" }], dimensions: [] });
    }
  };

  const saveCalc = (c: Calc) => {
    const exists = calcs.some((x) => x.key === c.key);
    set({ calcs: exists ? calcs.map((x) => (x.key === c.key ? c : x)) : [...calcs, c] });
    setCalcOpen(null);
  };
  const removeCalc = (c: Calc) => {
    set({
      calcs: calcs.filter((x) => x.key !== c.key),
      measures: measures.filter((m) => m.field !== c.key),
      dimensions: dims.filter((d) => d.field !== c.key),
      where: where.filter((w) => w.field !== c.key),
      columns: query.columns ? columns.filter((x) => x !== c.key) : undefined,
    });
  };

  const shown = fields.filter((f) => !find.trim() || f.label.toLowerCase().includes(find.trim().toLowerCase()));
  /** Why a field can't go into a zone now, or null when it can. */
  const blocked = (z: Zone, it: Item): string | null => {
    if (z === "rows") return dims.some((d) => d.field === it.name) ? "already there" : dims.length >= rowLimit ? "Rows is full" : null;
    if (z === "across") return dims.some((d) => d.field === it.name) ? "already a row" : null;
    if (z === "values") return measures.length >= LIMITS.values ? "Values is full" : null;
    if (z === "columns") return columns.includes(it.name) ? "already there" : columns.length >= LIMITS.columns ? "Columns is full" : null;
    return null;
  };
  const plain = shown.filter((f) => !f.calc && !f.via);
  const made = shown.filter((f) => f.calc);
  const reached = shown.filter((f) => f.via).reduce<Record<string, Item[]>>((acc, f) => {
    (acc[f.via!] ??= []).push(f);
    return acc;
  }, {});
  const dateFields = fields.filter((f) => isDate(f.kind));

  return (
    <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
      {/* ── fields ── */}
      <aside className="w-full shrink-0 lg:sticky lg:top-16 lg:w-72">
        <div className="space-y-4 rounded-2xl border border-ds-line bg-ds-paper p-4">
          <label className="block space-y-1.5">
            <span className="block text-[13px] font-medium text-ds-ink-2">The report looks at</span>
            <span className="relative block">
              <select value={query.from.record} aria-label="What the report looks at"
                onChange={(e) => { const r = records.find((x) => x.key === e.target.value); if (r) { onQuery(firstQuery(r)); setGenerated(null); } }}
                className="w-full appearance-none rounded-[10px] border border-ds-line bg-ds-paper py-2 pl-3 pr-8 text-sm font-semibold text-ds-ink focus:border-ds-act focus:outline-none">
                {overview.apps.map((a) => (
                  <optgroup key={a.short_id} label={a.name}>{a.records.map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}</optgroup>
                ))}
              </select>
              <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ds-ink-3" aria-hidden="true" />
            </span>
          </label>
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ds-ink-3" aria-hidden="true" />
            <input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find a field" aria-label="Find a field"
              className="h-9 w-full rounded-lg border border-ds-line bg-ds-wash pl-8 pr-2 text-sm text-ds-ink placeholder:text-ds-ink-3 focus:border-ds-act focus:outline-none" />
          </div>
          <div>
            <p className="mb-1.5 text-[13px] text-ds-ink-2">Drag a field into the report, or click it.</p>
            <ul className="max-h-[42vh] space-y-0.5 overflow-y-auto pr-1">
              {plain.map((f) => (
                <FieldChip key={f.name} it={f} open={menu === f.name} onOpen={() => setMenu(menu === f.name ? null : f.name)}
                  onDrag={setDragging} onPut={(z) => put(z, f)} listMode={listMode} blocked={(z) => blocked(z, f)} />
              ))}
              {!plain.length && <li className="px-2 py-1 text-[13px] text-ds-ink-3">{find ? "No field by that name." : "No fields to use."}</li>}
            </ul>
          </div>
          {Object.keys(reached).length > 0 && (
            <div className="space-y-1 border-t border-ds-line pt-3">
              <p className="text-[13px] font-medium text-ds-ink">Through a link</p>
              {Object.entries(reached).map(([via, list]) => (
                <details key={via} open={!!find.trim()} className="group rounded-lg">
                  <summary className="flex cursor-pointer list-none items-center gap-1.5 rounded-md px-1.5 py-1 text-[13px] text-ds-ink-2 hover:bg-ds-wash">
                    <ChevronDown className="h-3.5 w-3.5 -rotate-90 transition-transform group-open:rotate-0" aria-hidden="true" />
                    {via}<span className="text-ds-ink-3">· {list.length}</span>
                  </summary>
                  <ul className="ml-3 space-y-0.5 border-l border-ds-line pl-2">
                    {list.map((f) => (
                      <FieldChip key={f.name} it={{ ...f, label: f.label.replace(/ \([^)]*\)$/, "") }} open={menu === f.name}
                        onOpen={() => setMenu(menu === f.name ? null : f.name)} onDrag={setDragging} onPut={(z) => put(z, f)}
                        listMode={listMode} blocked={(z) => blocked(z, f)} />
                    ))}
                  </ul>
                </details>
              ))}
            </div>
          )}
          <div className="border-t border-ds-line pt-3">
            <div className="mb-1.5 flex items-center justify-between">
              <p className="text-[13px] font-medium text-ds-ink">Calculations</p>
              <button type="button" onClick={() => setCalcOpen("new")} className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[13px] font-medium text-ds-act hover:bg-ds-act-soft">
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />New
              </button>
            </div>
            <ul className="space-y-0.5">
              {made.map((f) => (
                <FieldChip key={f.name} it={f} open={menu === f.name} onOpen={() => setMenu(menu === f.name ? null : f.name)}
                  onDrag={setDragging} onPut={(z) => put(z, f)} listMode={listMode} blocked={(z) => blocked(z, f)}
                  onEdit={() => setCalcOpen(f.calc!)} onRemove={() => removeCalc(f.calc!)} />
              ))}
              {!made.length && (
                <li className="px-1 text-[13px] leading-snug text-ds-ink-3">
                  Make a new column from others, like a payout with tax or the days a claim was open.
                </li>
              )}
            </ul>
          </div>
        </div>
      </aside>

      {/* ── the report ── */}
      <div className="min-w-0 flex-1 space-y-5">
        <section className="space-y-4 rounded-2xl border border-ds-line bg-ds-paper p-5">
          <div role="radiogroup" aria-label="What kind of report" className="inline-flex rounded-xl bg-ds-wash p-1 ring-1 ring-inset ring-ds-line">
            {[{ list: false, label: "Totals and counts", Icon: Sigma }, { list: true, label: "A list of records", Icon: ListChecks }].map(({ list, label, Icon }) => (
              <button key={label} type="button" role="radio" aria-checked={listMode === list} onClick={() => setMode(list)}
                className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-sm font-medium ${listMode === list ? "bg-ds-paper text-ds-ink shadow-sm" : "text-ds-ink-2 hover:text-ds-ink"}`}>
                <Icon className="h-4 w-4" aria-hidden="true" />{label}
              </button>
            ))}
          </div>

          {!listMode ? (
            <>
              <DropZone zone="rows" title="Rows" hint="Drop a field to split the report by it, like Carrier or Month." over={over} dragging={dragging} drop={dropProps("rows")}
                full={dims.length >= rowLimit}>
                {dims.map((d, i) => {
                  const it = byName(d.field);
                  return (
                    <Chip key={d.field} label={it?.label ?? d.field} kind={it?.kind ?? "text"} index={i} zone="rows"
                      onMove={(from, to) => set({ dimensions: move(dims, from, to) })} onRemove={() => set({ dimensions: dims.filter((_, k) => k !== i) })}>
                      {it && isDate(it.kind) && (
                        <InlineSelect label="Group dates by" value={d.bucket ?? "month"} onChange={(v) => set({ dimensions: dims.map((x, k) => (k === i ? { ...x, bucket: v } : x)) })}
                          options={["day", "week", "month", "quarter", "year"].map((b) => ({ value: b, label: `by ${b}` }))} />
                      )}
                    </Chip>
                  );
                })}
              </DropZone>
              {matrix && (
                <DropZone zone="across" title="Across" hint="Drop a field to give the matrix a column for each of its values, like Channel or Month."
                  over={over} dragging={dragging} drop={dropProps("across")} full={!!query.across}>
                  {query.across && (() => {
                    const a = query.across; const it = byName(a.field);
                    return (
                      <Chip label={it?.label ?? a.field} kind={it?.kind ?? "text"} index={0} zone="across" onMove={() => undefined}
                        onRemove={() => set({ across: null })}>
                        {it && isDate(it.kind) && (
                          <InlineSelect label="Group dates by" value={a.bucket ?? "month"} onChange={(v) => set({ across: { ...a, bucket: v } })}
                            options={["day", "week", "month", "quarter", "year"].map((b) => ({ value: b, label: `by ${b}` }))} />
                        )}
                      </Chip>
                    );
                  })()}
                </DropZone>
              )}
              <DropZone zone="values" title="Values" hint="Drop a field to add it up, average it or count it." over={over} dragging={dragging} drop={dropProps("values")}
                full={measures.length >= LIMITS.values}
                extra={measures.every((m) => m.aggregation !== "count") && measures.length < LIMITS.values && (
                  <button type="button" onClick={() => set({ measures: [...measures, { key: newKey("m", measures.map((m) => m.key)), aggregation: "count" }] })}
                    className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[13px] font-medium text-ds-act hover:bg-ds-act-soft">
                    <Plus className="h-3.5 w-3.5" aria-hidden="true" />Count of records
                  </button>
                )}>
                {measures.map((m, i) => {
                  const it = byName(m.field);
                  const kind = it?.kind ?? "number";
                  const allowed = FUNCS.filter((f) => !m.field ? f.id === "count"
                    : f.id !== "count" && (!f.needs || (f.needs === "number" ? isNum(kind) : isNum(kind) || isDate(kind))));
                  return (
                    <Chip key={m.key} label={m.field ? it?.label ?? m.field : "Records"} kind={m.field ? kind : "number"} index={i} zone="values"
                      onMove={(from, to) => set({ measures: move(measures, from, to) })}
                      onRemove={() => set({ measures: measures.filter((_, k) => k !== i) })}
                      lead={m.field ? (
                        <InlineSelect label="Function" value={m.aggregation} strong
                          onChange={(v) => set({ measures: measures.map((x, k) => (k === i ? { ...x, aggregation: v, as: ["count", "sum", "distinct"].includes(v) ? x.as : null } : x)) })}
                          options={allowed.map((f) => ({ value: f.id, label: f.w }))} />
                      ) : <span className="font-semibold text-ds-act">Count</span>}>
                      {!matrix && (
                        <InlineSelect label="Show the value" value={m.as ?? ""}
                          onChange={(v) => set({ measures: measures.map((x, k) => (k === i ? { ...x, as: (v || null) as ShownAs | null } : x)) })}
                          options={SHOWN_AS.filter((o) => (!o.addsUp || ["count", "sum", "distinct"].includes(m.aggregation)) && (!o.needsRows || dims.length > 0))
                            .map((o) => ({ value: o.id, label: o.w }))} />
                      )}
                    </Chip>
                  );
                })}
              </DropZone>
            </>
          ) : (
            <DropZone zone="columns" title="Columns" hint="Drop the fields to list, then drag them into the order you want." over={over} dragging={dragging} drop={dropProps("columns")}
              full={columns.length >= LIMITS.columns}>
              {columns.map((c, i) => {
                const it = byName(c);
                return (
                  <Chip key={c} label={it?.label ?? c} kind={it?.kind ?? "text"} index={i} zone="columns"
                    onMove={(from, to) => set({ columns: move(columns, from, to) })}
                    onRemove={() => set({ columns: columns.filter((_, k) => k !== i) })} />
                );
              })}
            </DropZone>
          )}

          <DropZone zone="filters" title="Filters" hint="Drop a field to keep only some records." over={over} dragging={dragging} drop={dropProps("filters")}>
            {where.map((c, i) => (
              <Condition key={i} cond={c} it={byName(c.field)} fields={fields}
                onChange={(n) => set({ where: where.map((x, k) => (k === i ? n : x)) })}
                onRemove={() => set({ where: where.filter((_, k) => k !== i) })} />
            ))}
          </DropZone>

          <div className="flex flex-wrap items-center gap-x-5 gap-y-3 border-t border-ds-line pt-4 text-sm">
            {dateFields.length > 0 && (
              <span className="flex items-center gap-2 text-ds-ink-2">Period
                <InlineSelect label="Period" value={query.period?.window ?? "all"} boxed
                  onChange={(v) => set({ period: v === "all" ? null : { field: query.period?.field ?? dateFields[0].name, window: v },
                    // an earlier period needs a period to be earlier than; a target does not
                    ...(v === "all" && typeof query.compare === "string" ? { compare: null } : {}) })}
                  options={WINDOWS.map((w) => ({ value: w.id, label: w.label }))} />
                {query.period && dateFields.length > 1 && (
                  <InlineSelect label="By which date" value={query.period.field} boxed onChange={(v) => set({ period: { ...query.period!, field: v } })}
                    options={dateFields.map((f) => ({ value: f.name, label: `by ${f.label.toLowerCase()}` }))} />
                )}
              </span>
            )}
            {!listMode && <CompareWith query={query} onChange={(compare) => set({ compare })} />}
            <AsAt query={query} onChange={(as_at) => set({ as_at })} />
            <SortPicker query={query} byName={byName} onSort={(sort) => set({ sort })} listMode={listMode} />
            {!listMode && answer?.drill && (
              <DrillPathPicker path={query.drill_path ?? []} choices={answer.drill}
                onChange={(drill_path) => set({ drill_path: drill_path.length ? drill_path : undefined })} />
            )}
            {!listMode && measures.length > 0 && (
              <ColourRules rules={query.rules ?? []} values={measures.map((m) => ({ key: m.key, label: valueLabel(m, byName) }))}
                onChange={(rules) => set({ rules: rules.length ? rules : undefined })} />
            )}
            {!listMode && (answer?.analysis || query.analyse) && (
              <span className="flex items-center gap-3 text-[13px] text-ds-ink-2">
                <label className="inline-flex cursor-pointer items-center gap-1.5">
                  <input type="checkbox" checked={!!query.analyse?.trend} className="accent-[var(--ds-act)]"
                    onChange={(e) => set({ analyse: { ...query.analyse, trend: e.target.checked } })} />Trend line
                </label>
                <span className="flex items-center gap-1.5">Forecast
                  <InlineSelect label="Forecast" value={String(query.analyse?.forecast ?? 0)} boxed
                    onChange={(v) => set({ analyse: { ...query.analyse, forecast: Number(v) } })}
                    options={[{ value: "0", label: "off" }, { value: "3", label: "3 ahead" }, { value: "6", label: "6 ahead" }, { value: "12", label: "12 ahead" }]} />
                </span>
              </span>
            )}
            {(!listMode || answer?.fits?.includes("map")) && (
              // only the ways this answer can be drawn so the picture says something (backend query.fits)
              <div role="group" aria-label="Show as" className="ml-auto flex flex-wrap rounded-lg bg-ds-wash p-0.5 ring-1 ring-inset ring-ds-line">
                {(["auto", ...(answer?.fits ?? FIRST_SHOWS)] as ("auto" | ChartKind)[])
                  .concat(query.show && query.show !== "auto" && !(answer?.fits ?? FIRST_SHOWS).includes(query.show as ChartKind) ? [query.show as ChartKind] : [])
                  .map((id) => {
                    const Icon = id === "auto" ? Sparkles : SHOW_ICON[id];
                    const label = id === "auto" ? "Best fit" : CHART_WORDS[id];
                    return (
                      <button key={id} type="button" onClick={() => set({ show: id })} aria-pressed={(query.show ?? "auto") === id} title={label}
                        className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium ${(query.show ?? "auto") === id ? "bg-ds-paper text-ds-ink shadow-sm" : "text-ds-ink-2 hover:text-ds-ink"}`}>
                        <Icon className="h-3.5 w-3.5" aria-hidden="true" /><span className="hidden xl:inline">{label}</span>
                      </button>
                    );
                  })}
                <button type="button" onClick={() => setVisualOpen(true)} aria-pressed={query.show === "custom"} title="Write a custom chart"
                  className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium ${query.show === "custom" ? "bg-ds-paper text-ds-ink shadow-sm" : "text-ds-ink-2 hover:text-ds-ink"}`}>
                  <Braces className="h-3.5 w-3.5" aria-hidden="true" /><span className="hidden xl:inline">Custom</span>
                </button>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-3 border-t border-ds-line pt-4">
            <form className="flex min-w-[260px] flex-1 items-center gap-2 rounded-xl bg-ds-wash p-1.5 pl-3" onSubmit={(e) => { e.preventDefault(); if (words.trim()) change.mutate(); }}>
              <Sparkles className="h-4 w-4 shrink-0 text-ds-act" aria-hidden="true" />
              <label htmlFor="change-words" className="sr-only">Change it in your own words</label>
              <input id="change-words" value={words} onChange={(e) => setWords(e.target.value)} placeholder="Or say what to change: make it weekly, only paid ones"
                className="h-9 min-w-0 flex-1 bg-transparent text-sm text-ds-ink outline-none placeholder:text-ds-ink-3" />
              <button type="submit" disabled={change.isPending || !words.trim()} className={btn("secondary", "sm")}><Busy on={change.isPending} />Change it</button>
            </form>
            <button type="button" onClick={generate} disabled={!record || (listMode ? !columns.length : !measures.length)} className={`${btn("primary")} h-11 px-5`}>
              <Busy on={isFetching}><Play className="h-4 w-4" aria-hidden="true" /></Busy>Generate report
            </button>
          </div>
          {change.data && change.data.kind !== "answer" && (
            <Notice tone="warn">{change.data.kind === "clarify" ? change.data.clarify.question : change.data.cannot}</Notice>
          )}
          {change.isError && <Notice tone="bad">{change.error instanceof ApiError ? change.error.message : "That change could not be made. Try dragging the fields instead."}</Notice>}
        </section>

        {back.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 text-[13px] text-ds-ink-2">
            <button type="button" onClick={goBack} className={btn("secondary", "sm")}>Back</button>
            <span className="truncate">Drilled: {back.map((b) => b.said).join(" → ")}</span>
          </div>
        )}
        {pick && answer && (
          <PickBar picked={pick} columns={answer.columns} choices={answer.drill} recordsOk filterLabel="Keep only this" onClose={() => setPick(null)}
            onFilter={pick.column.role === "dimension" && pick.column.kind !== "range" ? () => keepOnly(pick) : undefined}
            onDrill={(to, by) => drill.mutate({ p: pick, to, by })} />
        )}
        {drill.isError && <Notice tone="warn">{drill.error instanceof ApiError ? drill.error.message : "That can’t be drilled into."}</Notice>}
        <Result orgId={orgId} answer={answer} error={error} loading={isFetching || drill.isPending} stale={stale} onGenerate={generate} listMode={listMode}
          onPick={stale ? undefined : (p) => { if (p.column.role === "dimension") setPick(p); }} />
      </div>

      {visualOpen && (
        <VisualDialog value={query.visual ?? null} columns={answer?.columns ?? []}
          onSave={(v) => { set({ show: "custom", visual: v }); setVisualOpen(false); }}
          onRemove={query.show === "custom" ? () => { set({ show: "auto", visual: null }); setVisualOpen(false); } : undefined}
          onClose={() => setVisualOpen(false)} />
      )}
      {calcOpen && record && (
        <CalcDialog orgId={orgId} record={record.key} fields={fields.filter((f) => !f.calc)} calcs={calcs}
          editing={calcOpen === "new" ? null : calcOpen} keyFor={() => newKey("c", calcs.map((c) => c.key))}
          onSave={saveCalc} onClose={() => setCalcOpen(null)} />
      )}
    </div>
  );
}

// ── the pieces ─────────────────────────────────────────────────────────────

function FieldChip({ it, open, onOpen, onDrag, onPut, listMode, blocked, onEdit, onRemove }: {
  it: Item; open: boolean; onOpen: () => void; onDrag: (on: boolean) => void; onPut: (z: Zone) => void; listMode: boolean;
  blocked: (z: Zone) => string | null; onEdit?: () => void; onRemove?: () => void;
}) {
  const Icon = it.calc ? FunctionSquare : KIND_ICON[it.kind] ?? Type;
  const actions: { zone: Zone; w: string }[] = listMode
    ? [{ zone: "columns", w: "Show as a column" }, { zone: "filters", w: "Filter by it" }]
    : [{ zone: "rows", w: "Split the report by it" }, { zone: "values", w: isNum(it.kind) ? "Add it up" : "Count it" }, { zone: "filters", w: "Filter by it" }];
  return (
    <li className="relative">
      <div draggable onDragStart={(e) => { e.dataTransfer.setData("text/field", it.name); e.dataTransfer.effectAllowed = "copy"; onDrag(true); }}
        onDragEnd={() => onDrag(false)}
        className="group flex cursor-grab items-center gap-2 rounded-lg px-1.5 py-1 text-sm text-ds-ink hover:bg-ds-wash active:cursor-grabbing">
        <span className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-md ${it.calc ? "bg-ds-act-soft text-ds-act" : "bg-ds-wash text-ds-ink-2 group-hover:bg-ds-act-soft group-hover:text-ds-act"}`}>
          <Icon className="h-3.5 w-3.5" aria-hidden="true" />
        </span>
        <button type="button" onClick={onOpen} aria-expanded={open} className="min-w-0 flex-1 truncate text-left" title={it.calc ? it.calc.expression : `Add ${it.label} to the report`}>
          {it.label}
        </button>
        {onEdit && <button type="button" aria-label={`Change ${it.label}`} onClick={onEdit} className="rounded p-0.5 text-ds-ink-3 opacity-0 hover:text-ds-ink group-hover:opacity-100 focus:opacity-100"><Pencil className="h-3.5 w-3.5" /></button>}
        {onRemove && <button type="button" aria-label={`Remove ${it.label}`} onClick={onRemove} className="rounded p-0.5 text-ds-ink-3 opacity-0 hover:text-ds-bad group-hover:opacity-100 focus:opacity-100"><Trash2 className="h-3.5 w-3.5" /></button>}
        <GripVertical className="h-3.5 w-3.5 shrink-0 text-ds-ink-3 opacity-0 group-hover:opacity-100" aria-hidden="true" />
      </div>
      {open && (
        <div role="menu" className="ds-rise absolute left-8 right-0 z-30 mt-1 overflow-hidden rounded-xl border border-ds-line bg-ds-paper py-1 shadow-[0_16px_40px_-16px_rgba(27,42,64,0.35)]">
          {actions.map((a) => { const why = blocked(a.zone); return (
            <button key={a.zone} type="button" role="menuitem" onClick={() => onPut(a.zone)} disabled={!!why}
              className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[13px] text-ds-ink hover:bg-ds-wash disabled:cursor-not-allowed disabled:text-ds-ink-3 disabled:hover:bg-transparent">
              {a.zone === "rows" ? <Rows3 className="h-3.5 w-3.5 text-ds-ink-3" /> : a.zone === "values" ? <Sigma className="h-3.5 w-3.5 text-ds-ink-3" />
                : a.zone === "columns" ? <ListChecks className="h-3.5 w-3.5 text-ds-ink-3" /> : <Search className="h-3.5 w-3.5 text-ds-ink-3" />}
              {a.w}
              {why && <span className="ml-auto text-[11px]">{why}</span>}
            </button>
          ); })}
        </div>
      )}
    </li>
  );
}

function DropZone({ zone, title, hint, over, dragging, drop, children, extra, full }: {
  zone: Zone; title: string; hint: string; over: Zone | null; dragging: boolean;
  drop: { onDragOver: (e: React.DragEvent) => void; onDragLeave: () => void; onDrop: (e: React.DragEvent) => void };
  children?: React.ReactNode; extra?: React.ReactNode; full?: boolean;
}) {
  const items = Array.isArray(children) ? children.filter(Boolean) : children ? [children] : [];
  const hot = over === zone;
  return (
    <div {...drop} data-zone={zone}
      className={`grid gap-3 rounded-xl border-2 border-dashed p-3 transition-colors sm:grid-cols-[96px_minmax(0,1fr)] ${hot ? "border-ds-act bg-ds-act-soft/60" : dragging ? "border-ds-act/40" : "border-ds-line"}`}>
      <span className="pt-1 text-sm font-semibold text-ds-ink">{title}</span>
      <div className="flex min-h-[34px] flex-wrap items-center gap-2">
        {items.length ? children : <span className="text-[13px] text-ds-ink-3">{hint}</span>}
        {extra}
        {full && <span className="text-xs text-ds-ink-3">That’s as many as fit.</span>}
      </div>
    </div>
  );
}

function Chip({ label, kind, index, zone, onMove, onRemove, lead, children }: {
  label: string; kind: string; index: number; zone: Zone; onMove: (from: number, to: number) => void; onRemove: () => void;
  lead?: React.ReactNode; children?: React.ReactNode;
}) {
  const [hot, setHot] = useState(false);
  const Icon = KIND_ICON[kind] ?? Type;
  return (
    <span draggable
      onDragStart={(e) => { e.stopPropagation(); e.dataTransfer.setData("text/chip", `${zone}:${index}`); e.dataTransfer.effectAllowed = "move"; }}
      onDragOver={(e) => { if (e.dataTransfer.types.includes("text/chip")) { e.preventDefault(); e.stopPropagation(); setHot(true); } }}
      onDragLeave={() => setHot(false)}
      onDrop={(e) => {
        const [z, i] = e.dataTransfer.getData("text/chip").split(":");
        setHot(false);
        if (z === zone) { e.preventDefault(); e.stopPropagation(); onMove(Number(i), index); }
      }}
      className={`inline-flex cursor-grab items-center gap-1.5 rounded-lg bg-ds-paper py-1 pl-1.5 pr-1 text-[13px] text-ds-ink ring-1 ring-inset active:cursor-grabbing ${hot ? "ring-2 ring-ds-act" : "ring-ds-line"}`}>
      <GripVertical className="h-3.5 w-3.5 text-ds-ink-3" aria-hidden="true" />
      {lead}
      <Icon className="h-3.5 w-3.5 text-ds-ink-3" aria-hidden="true" />
      <span className="font-medium">{label}</span>
      {children}
      <button type="button" aria-label={`Remove ${label}`} onClick={onRemove} className="rounded-md p-0.5 text-ds-ink-3 hover:bg-ds-bad-soft hover:text-ds-bad"><X className="h-3.5 w-3.5" /></button>
    </span>
  );
}

/** "Compared with": nothing, the period before, the same period last year, or a target. The earlier
 *  periods need a period to be earlier than; a target is for one number with nothing grouped. */
const dayBox = "h-8 rounded-md border border-ds-line bg-ds-paper px-2 text-sm tabular-nums text-ds-ink focus:outline-none focus-visible:ring-2 focus-visible:ring-ds-act";

/** "As at": the records as they were at the end of a past day, or now. */
function AsAt({ query, onChange }: { query: Query; onChange: (d: string | null) => void }) {
  return (
    <span className="flex items-center gap-2 text-ds-ink-2">As at
      <InlineSelect label="As at" value={query.as_at ? "day" : "now"} boxed
        options={[{ value: "now", label: "now" }, { value: "day", label: "a past day" }]}
        onChange={(v) => onChange(v === "now" ? null : query.as_at ?? daysAgo(1))} />
      {query.as_at && <input type="date" aria-label="As at the end of" value={query.as_at} max={daysAgo(1)}
        onChange={(e) => onChange(e.target.value || null)} className={dayBox} />}
    </span>
  );
}

function CompareWith({ query, onChange }: { query: Query; onChange: (c: Query["compare"]) => void }) {
  const hasPeriod = !!query.period && !!query.period.window && query.period.window !== "all";
  const oneNumber = (query.dimensions ?? []).length <= 1 && query.measures.length === 1;
  const c = query.compare;
  const now = typeof c === "string" ? c : c && "as_at" in c ? "as_at" : c ? "target" : "none";
  const options = [
    { value: "none", label: "nothing" },
    ...(hasPeriod ? [{ value: "previous_period", label: "the period before" }, { value: "last_year", label: "the same period last year" }] : []),
    ...(oneNumber ? [{ value: "target", label: "a target" }] : []),
    { value: "as_at", label: "how it was on a day" },
  ];
  const before = query.as_at ? (() => { const d = new Date(query.as_at); d.setDate(d.getDate() - 1); return d.toISOString().slice(0, 10); })() : daysAgo(1);
  return (
    <span className="flex items-center gap-2 text-ds-ink-2">Compare with
      <InlineSelect label="Compare with" value={options.some((o) => o.value === now) ? now : "none"} boxed options={options}
        onChange={(v) => onChange(v === "none" ? null
          : v === "target" ? { target: c && typeof c === "object" && "target" in c ? c.target : 0 }
          : v === "as_at" ? { as_at: c && typeof c === "object" && "as_at" in c ? c.as_at : daysAgo(7) }
          : (v as "previous_period" | "last_year"))} />
      {c && typeof c === "object" && "target" in c && (
        <input type="number" aria-label="Target" value={Number.isFinite(c.target) ? c.target : 0}
          onChange={(e) => onChange({ target: Number(e.target.value) })} className={`${dayBox} w-28`} />
      )}
      {c && typeof c === "object" && "as_at" in c && (
        <input type="date" aria-label="Compared with the end of" value={c.as_at} max={before}
          onChange={(e) => e.target.value && onChange({ as_at: e.target.value })} className={dayBox} />
      )}
    </span>
  );
}

const PATH_MOST = 4;

/** Where a click on the report goes down to, level by level: the levels so far, each one taken out with its ×, and
 *  one more picked from the groupings the answer offers (a date by month). */
function DrillPathPicker({ path, choices, onChange }: {
  path: NonNullable<Query["drill_path"]>; choices: DrillChoices; onChange: (p: NonNullable<Query["drill_path"]>) => void;
}) {
  const named = (f: string) => choices.by.find((b) => b.field === f)?.label ?? choices.path.find((p) => p.field === f)?.label ?? f;
  const dated = (f: string) => ["date", "time"].includes(choices.by.find((b) => b.field === f)?.kind ?? "");
  const left = choices.by.filter((b) => !path.some((p) => p.field === b.field));
  return (
    <span className="flex flex-wrap items-center gap-1.5 text-ds-ink-2">A click goes down to
      {path.length === 0 && <span className="text-[13px] text-ds-ink-3">the next grouping</span>}
      {path.map((p, i) => (
        <span key={`${p.field}.${i}`} className="inline-flex items-center gap-1 rounded-md bg-ds-wash px-1.5 py-0.5 text-[13px] text-ds-ink">
          {i > 0 && <span aria-hidden="true" className="text-ds-ink-3">›</span>}{named(p.field)}{p.bucket ? ` by ${p.bucket}` : ""}
          <button type="button" aria-label={`Take ${named(p.field)} out of the drill path`} onClick={() => onChange(path.filter((_, k) => k !== i))}
            className="rounded px-0.5 text-ds-ink-3 hover:text-ds-ink">×</button>
        </span>
      ))}
      {path.length < PATH_MOST && left.length > 0 && (
        <InlineSelect label="Add a level to the drill path" value="" boxed
          options={[{ value: "", label: path.length ? "then…" : "set levels…" }, ...left.map((b) => ({ value: b.field, label: dated(b.field) ? `${b.label} by month` : b.label }))]}
          onChange={(v) => { if (v) onChange([...path, dated(v) ? { field: v, bucket: "month" } : { field: v }]); }} />
      )}
    </span>
  );
}

function valueLabel(m: Measure, byName: (n?: string | null) => Item | undefined): string {
  const f = FUNCS.find((x) => x.id === m.aggregation)?.w ?? m.aggregation;
  return m.aggregation === "count" ? "Count" : `${f} of ${byName(m.field)?.label ?? m.field ?? ""}`;
}

const RULE_OPS: { id: ColourRule["op"]; w: string }[] = [{ id: "gte", w: "is at least" }, { id: "gt", w: "is over" }, { id: "lte", w: "is at most" }, { id: "lt", w: "is under" }];
const TONES: { id: ColourRule["tone"]; w: string; dot: string }[] = [
  { id: "good", w: "good", dot: "bg-ds-good" }, { id: "warn", w: "a warning", dot: "bg-ds-warn" }, { id: "bad", w: "bad", dot: "bg-ds-bad" },
];

/** Colour rules: "when Sum of amount is under 1,000, show it as bad". Bars, table cells and target numbers take them. */
function ColourRules({ rules, values, onChange }: { rules: ColourRule[]; values: { key: string; label: string }[]; onChange: (r: ColourRule[]) => void }) {
  const [open, setOpen] = useState(false);
  const put = (i: number, patch: Partial<ColourRule>) => onChange(rules.map((r, k) => (k === i ? { ...r, ...patch } : r)));
  return (
    <span className="relative">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[13px] text-ds-ink-2 hover:bg-ds-wash hover:text-ds-ink">
        <Palette className="h-3.5 w-3.5" aria-hidden="true" />Colours{rules.length ? ` (${rules.length})` : ""}
      </button>
      {open && (
        <div className="absolute left-0 top-9 z-20 w-[min(92vw,560px)] space-y-2 rounded-xl border border-ds-line bg-ds-paper p-3 shadow-lg">
          {rules.map((r, i) => (
            <div key={i} className="flex flex-wrap items-center gap-1.5 text-sm text-ds-ink-2">
              When
              <InlineSelect label="Value" value={r.measure} boxed options={values.map((v) => ({ value: v.key, label: v.label }))} onChange={(v) => put(i, { measure: v })} />
              <InlineSelect label="Above or below" value={r.op} boxed options={RULE_OPS.map((o) => ({ value: o.id, label: o.w }))} onChange={(v) => put(i, { op: v as ColourRule["op"] })} />
              <input type="number" aria-label="Figure" value={Number.isFinite(r.value) ? r.value : 0} onChange={(e) => put(i, { value: Number(e.target.value) })}
                className="h-8 w-24 rounded-md border border-ds-line bg-ds-paper px-2 tabular-nums text-ds-ink focus:outline-none focus-visible:ring-2 focus-visible:ring-ds-act" />
              show it as
              <InlineSelect label="Colour" value={r.tone} boxed options={TONES.map((t) => ({ value: t.id, label: t.w }))} onChange={(v) => put(i, { tone: v as ColourRule["tone"] })} />
              <button type="button" aria-label="Remove this rule" onClick={() => onChange(rules.filter((_, k) => k !== i))} className="rounded p-1 text-ds-ink-3 hover:text-ds-bad">
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>
          ))}
          {rules.length < 6 && (
            <button type="button" onClick={() => onChange([...rules, { measure: values[0]?.key ?? "m1", op: "lt", value: 0, tone: "bad" }])}
              className="inline-flex items-center gap-1 text-[13px] font-medium text-ds-act hover:underline">
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />Add a colour rule
            </button>
          )}
          <p className="text-xs text-ds-ink-3">The first rule a value meets gives its colour.</p>
        </div>
      )}
    </span>
  );
}

function InlineSelect({ label, value, options, onChange, strong = false, boxed = false }: {
  label: string; value: string; options: { value: string; label: string }[]; onChange: (v: string) => void; strong?: boolean; boxed?: boolean;
}) {
  return (
    <span className="relative inline-flex items-center">
      <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}
        className={`cursor-pointer appearance-none [field-sizing:content] rounded-md py-0.5 pl-1.5 pr-5 text-[13px] focus:outline-none focus-visible:ring-2 focus-visible:ring-ds-act
          ${boxed ? "border border-ds-line bg-ds-paper py-1 pl-2.5 pr-7 text-sm text-ds-ink" : strong ? "bg-ds-act-soft font-semibold text-ds-act" : "bg-transparent text-ds-ink-2"}`}>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
      <ChevronDown className={`pointer-events-none absolute ${boxed ? "right-2" : "right-0.5"} h-3.5 w-3.5 ${strong ? "text-ds-act" : "text-ds-ink-3"}`} aria-hidden="true" />
    </span>
  );
}

function SortPicker({ query, byName, onSort, listMode }: {
  query: Query; byName: (n?: string | null) => Item | undefined; onSort: (s: Query["sort"]) => void; listMode: boolean;
}) {
  const choices = listMode
    ? (query.columns ?? []).map((c) => ({ value: c, label: byName(c)?.label ?? c }))
    : [...(query.dimensions ?? []).map((d) => ({ value: d.field, label: byName(d.field)?.label ?? d.field })),
       ...query.measures.map((m) => ({ value: m.key, label: m.field ? `${FUNCS.find((f) => f.id === m.aggregation)?.w ?? ""} ${byName(m.field)?.label ?? ""}`.trim() : "Count" }))];
  if (!choices.length) return null;
  const s = query.sort;
  return (
    <span className="flex items-center gap-2 text-ds-ink-2">Sort by
      <InlineSelect label="Sort by" value={s?.by ?? ""} boxed onChange={(v) => onSort(v ? { by: v, order: s?.order ?? "desc" } : null)}
        options={[{ value: "", label: "best fit" }, ...choices]} />
      {s && <InlineSelect label="Order" value={s.order} boxed onChange={(v) => onSort({ ...s, order: v as "asc" | "desc" })}
        options={[{ value: "desc", label: "high to low" }, { value: "asc", label: "low to high" }]} />}
    </span>
  );
}

function Condition({ cond, it, fields, onChange, onRemove }: {
  cond: { field: string; op: string; value?: unknown }; it?: Item; fields: Item[];
  onChange: (c: { field: string; op: string; value?: unknown }) => void; onRemove: () => void;
}) {
  const needsValue = cond.op !== "empty" && cond.op !== "not_empty";
  const kind = it?.kind ?? "text";
  const ordered = isNum(kind) || isDate(kind);
  return (
    <span className="inline-flex flex-wrap items-center gap-1 rounded-lg bg-ds-act-soft py-0.5 pl-2 pr-1 text-[13px] ring-1 ring-inset ring-ds-act/20">
      <InlineSelect label="Field" value={cond.field} strong
        onChange={(v) => { const f = fields.find((x) => x.name === v); onChange({ field: v, op: "is", value: f?.choices[0] ?? "" }); }}
        options={fields.map((x) => ({ value: x.name, label: x.label }))} />
      <InlineSelect label="Condition" value={cond.op} onChange={(v) => onChange({ ...cond, op: v })}
        options={OPS.filter((o) => !["gt", "lt"].includes(o.id) || ordered).map((o) => ({ value: o.id, label: o.w }))} />
      {needsValue && (it?.choices.length ? (
        <InlineSelect label="Value" value={String(cond.value ?? "")} strong onChange={(v) => onChange({ ...cond, value: v })}
          options={it.choices.map((c) => ({ value: c, label: c }))} />
      ) : kind === "flag" ? (
        <InlineSelect label="Value" value={String(cond.value ?? "yes")} strong onChange={(v) => onChange({ ...cond, value: v })}
          options={[{ value: "yes", label: "yes" }, { value: "no", label: "no" }]} />
      ) : (
        <input aria-label="Value" value={String(cond.value ?? "")} onChange={(e) => onChange({ ...cond, value: e.target.value })}
          type={isDate(kind) ? "date" : isNum(kind) ? "number" : "text"}
          className="w-28 rounded-md border border-ds-line bg-ds-paper px-1.5 py-0.5 text-[13px] text-ds-ink focus:border-ds-act focus:outline-none" />
      ))}
      <button type="button" aria-label="Remove this filter" onClick={onRemove} className="rounded-md p-0.5 text-ds-ink-3 hover:bg-ds-paper hover:text-ds-bad"><X className="h-3.5 w-3.5" /></button>
    </span>
  );
}

function Result({ orgId, answer, error, loading, stale, onGenerate, listMode, onPick }: {
  orgId: string; answer?: Answer; error: unknown; loading: boolean; stale: boolean; onGenerate: () => void; listMode: boolean;
  onPick?: (p: Picked) => void;
}) {
  const dims = answer?.columns.filter((c) => c.role === "dimension").length ?? 0;
  const values = answer?.columns.filter((c) => c.role === "measure").length ?? 0;
  const ref = useRef<HTMLElement>(null);
  return (
    <section ref={ref} className="overflow-hidden rounded-2xl border border-ds-line bg-ds-paper">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-ds-line px-6 py-3">
        <span className="text-[13px] text-ds-ink-2">
          {loading ? "Generating…" : answer ? (answer.source === "production" ? `Live data${answer.synced_at ? `, copied ${ago(answer.synced_at)}` : ""}`
            : answer.source === "preview" ? "Preview data from an unpublished app" : "From an outside source") : "Not generated yet"}
          {answer && !loading && <span className="ml-3 text-ds-ink-3">{answer.rows.length.toLocaleString()} {answer.rows.length === 1 ? "row" : "rows"}</span>}
        </span>
        {stale && !loading && (
          <button type="button" onClick={onGenerate} className="inline-flex items-center gap-1.5 rounded-full bg-ds-warn-soft px-3 py-1 text-[13px] font-medium text-ds-warn hover:underline">
            Your changes aren’t shown yet. Generate again
          </button>
        )}
      </div>
      <div className={`space-y-5 p-6 transition-opacity ${loading || stale ? "opacity-60" : ""}`}>
        {error ? <Notice tone="warn">{error instanceof ApiError ? error.message : "This report can’t be worked out as it stands. Change something above."}</Notice>
          : answer ? (<>
            {!listMode && dims <= 1 && values >= 1 && <Sentence answer={answer} />}
            <AnswerChart chart={answer.chart} columns={answer.columns} rows={answer.rows} rules={(answer.query as { rules?: ColourRule[] }).rules}
              onPick={listMode ? undefined : onPick} analysis={answer.analysis} trend={!!(answer.query as Query).analyse?.trend} map={answer.map} matrix={answer.matrix} visual={answer.visual} />
            <Insights analysis={answer.analysis} />
            {!stale && canExplain(answer.query as Query) && <Why key={JSON.stringify(answer.query)} orgId={orgId} query={answer.query} />}
            {answer.note && <Notice tone="warn">{answer.note}</Notice>}
            {(answer as Answer & { notes?: string[] }).notes?.map((n) => <Notice key={n} tone="warn">{n}</Notice>)}
            <p className="border-t border-ds-line pt-4 text-[13px] leading-relaxed text-ds-ink-2"><span className="font-medium text-ds-ink">How I got this: </span>{answer.how}</p>
          </>) : loading ? <div className="h-40 animate-pulse rounded-xl bg-ds-wash" />
          : <p className="py-10 text-center text-sm text-ds-ink-2">Drag fields into the report, then press Generate report.</p>}
      </div>
    </section>
  );
}

export function useDebounced<T>(v: T, ms = 300): T {
  const [x, setX] = useState(v);
  useEffect(() => { const t = setTimeout(() => setX(v), ms); return () => clearTimeout(t); }, [v, ms]);
  return x;
}


/** Write a custom chart: an ECharts option as JSON. The engine checks it when the report runs and says what it refused. */
function VisualDialog({ value, columns, onSave, onRemove, onClose }: {
  value: Record<string, unknown> | null; columns: Answer["columns"];
  onSave: (v: Record<string, unknown>) => void; onRemove?: () => void; onClose: () => void;
}) {
  const [text, setText] = useState(() => (value ? JSON.stringify(value, null, 2) : starter(columns)));
  const [bad, setBad] = useState<string | null>(null);
  const save = () => {
    try {
      const v = JSON.parse(text);
      if (!v || typeof v !== "object" || Array.isArray(v)) throw new Error("It needs to be one JSON object.");
      onSave(v);
    } catch (e) { setBad((e as Error).message); }
  };
  return (
    <Dialog title="Custom chart" onClose={onClose} width="max-w-2xl"
      footer={<>
        {onRemove && <button type="button" className={btn("secondary")} onClick={onRemove}>Go back to a built-in chart</button>}
        <button type="button" className={btn("secondary")} onClick={onClose}>Cancel</button>
        <button type="button" className={btn("primary")} onClick={save}>Draw it</button>
      </>}>
      <p className="text-sm text-ds-ink-2">
        An ECharts option, as JSON. Name this answer’s columns in each series’ <code>encode</code>
        {columns.length ? <>: {columns.map((c) => c.label).join(", ")}</> : null}. The answer’s rows are the data; links and pictures from other sites are refused.
      </p>
      <label htmlFor="visual-json" className="sr-only">Chart settings as JSON</label>
      <textarea id="visual-json" value={text} onChange={(e) => { setText(e.target.value); setBad(null); }} spellCheck={false} rows={16}
        className="w-full rounded-xl border border-ds-line bg-ds-wash p-3 font-mono text-[12.5px] leading-relaxed text-ds-ink outline-none focus:border-ds-act" />
      {bad && <Notice tone="bad">{bad}</Notice>}
    </Dialog>
  );
}
