"use client";
// Data Studio — Your data: the map of every app's record types, and Explore
// (docs/plans/2026-12-09-data-studio.md §3.3).

import { use, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Lock, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { freshness, show, studio, studio2, type Condition, type StudioRecord } from "@/lib/data-studio";
import { StudioHeader, useOverview } from "@/components/data-studio/StudioHeader";

function YourData({ orgId }: { orgId: string }) {
  const { data: overview, isLoading } = useOverview(orgId);
  const [picked, setPicked] = useState<string | null>(null);
  const records = useMemo(() => (overview?.apps ?? []).flatMap((a) => a.records), [overview]);
  useEffect(() => {
    if (!picked && records.length) setPicked((records.find((r) => r.rows) ?? records[0]).key);
  }, [picked, records]);
  const nameOf = (key: string) => records.find((r) => r.key === key)?.name ?? key.split(".").pop();
  const [find, setFind] = useState("");
  const current = records.find((r) => r.key === picked);
  const pointedAtBy = useMemo(() => [...new Set((overview?.links ?? []).filter((l) => l.target === picked).map((l) => l.source))], [overview, picked]);

  return (
    <div className="flex min-h-full flex-col">
      <StudioHeader orgId={orgId} />
      <div className="space-y-6 px-6 py-8">
        <div>
          <h1 className="text-3xl font-semibold tracking-tight text-slate-900 dark:text-white">Your data</h1>
          <p className="mt-1 text-slate-600 dark:text-slate-400">Everything your apps keep, and how it connects. Click a card to look inside.</p>
        </div>
        {isLoading && <Loader2 className="h-5 w-5 animate-spin text-slate-400" />}
        {overview && !overview.apps.length && (
          <p className="rounded-lg bg-slate-100 px-4 py-3 text-sm text-slate-700 dark:bg-slate-800 dark:text-slate-300">
            No app in this organisation has data yet. Build an app, then come back.
          </p>
        )}
        <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
          <aside className="w-full shrink-0 space-y-3 lg:sticky lg:top-4 lg:w-80">
            <label htmlFor="studio-find" className="sr-only">Find a record type</label>
            <input id="studio-find" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find a record type"
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900 dark:text-white" />
            <div className="space-y-4 lg:max-h-[calc(100vh-14rem)] lg:overflow-y-auto lg:pr-1">
              {overview?.apps.map((app) => {
                const shown = app.records.filter((r) => !find.trim() || r.name.toLowerCase().includes(find.trim().toLowerCase()));
                if (!shown.length) return null;
                return (
                  <section key={app.short_id} className="space-y-1">
                    <div className="flex items-baseline justify-between gap-2 px-2">
                      <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{app.name}</h2>
                      <span className={`text-[11px] ${app.source === "production" ? "text-emerald-700 dark:text-emerald-400" : "text-amber-700 dark:text-amber-400"}`}>
                        {app.source === "production" ? "Production" : app.source === "preview" ? "Preview" : "Not copied"}
                      </span>
                    </div>
                    {app.error && <p className="px-2 text-xs text-amber-800 dark:text-amber-300">{app.error}</p>}
                    {shown.map((r) => (
                      <button key={r.key} type="button" onClick={() => setPicked(r.key)} aria-current={picked === r.key}
                        className={`flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-sm ${picked === r.key ? "bg-blue-50 font-medium text-blue-900 dark:bg-blue-950 dark:text-blue-100" : "text-slate-700 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"}`}>
                        <span className="truncate">{r.name}</span>
                        <span className="shrink-0 text-xs tabular-nums text-slate-500">{r.rows === null || r.rows === undefined || r.rows < 0 ? "" : r.rows.toLocaleString()}</span>
                      </button>
                    ))}
                  </section>
                );
              })}
            </div>
          </aside>
          <div className="min-w-0 flex-1 space-y-4">
            {current && (
              <section className="space-y-2 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
                <p className="text-sm text-slate-700 dark:text-slate-300">{current.description || "No description in the app’s design."}</p>
                {current.links.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2 text-sm">
                    <span className="text-slate-500">Points at</span>
                    {current.links.map((k) => (
                      <button key={k} type="button" onClick={() => setPicked(k)}
                        className="rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-xs font-medium text-blue-800 hover:border-blue-400 dark:border-blue-900 dark:bg-blue-950 dark:text-blue-200">{nameOf(k)}</button>
                    ))}
                  </div>
                )}
                {pointedAtBy.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2 text-sm">
                    <span className="text-slate-500">Used by</span>
                    {pointedAtBy.map((k) => (
                      <button key={k} type="button" onClick={() => setPicked(k)}
                        className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs font-medium text-slate-700 hover:border-slate-400 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">{nameOf(k)}</button>
                    ))}
                  </div>
                )}
              </section>
            )}
            {current && <Explore orgId={orgId} record={current}
              canWrite={!!overview?.me?.can_write && !(overview?.apps.find((a) => a.records.some((r) => r.key === current.key))?.kind === "source")} />}
          </div>
        </div>
      </div>
    </div>
  );
}

function Explore({ orgId, record, canWrite }: { orgId: string; record: StudioRecord; canWrite: boolean }) {
  const qc = useQueryClient();
  const [editing, setEditing] = useState<{ row: number; col: number; value: string } | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [adding, setAdding] = useState<Record<string, string> | null>(null);
  const [where, setWhere] = useState<Condition[]>([]);
  const [sort, setSort] = useState<{ by: string; order: "asc" | "desc" } | null>(null);
  const [offset, setOffset] = useState(0);
  useEffect(() => { setWhere([]); setSort(null); setOffset(0); }, [record.key]);
  const { data, isFetching, error } = useQuery({
    queryKey: ["studio-explore", orgId, record.key, where, sort, offset],
    queryFn: () => studio.explore(orgId, { record: record.key, where, sort, offset }),
    enabled: record.rows !== null && record.rows !== undefined,
  });
  const saveCell = async (rowIdx: number, colIdx: number, value: string) => {
    const col = data!.columns[colIdx];
    const id = data!.ids?.[rowIdx];
    setEditing(null);
    if (!id) { setSaid("This row cannot be changed here."); return; }
    const r = await studio2.editCell(orgId, record.key, id, { [col.key]: value });
    setSaid(r.message);
    if (r.ok) qc.invalidateQueries({ queryKey: ["studio-explore", orgId, record.key] });
  };
  const addRow = async () => {
    const r = await studio2.addRows(orgId, record.key, [adding ?? {}]);
    setSaid(r.results[0]?.message ?? null);
    if (r.added) { setAdding(null); qc.invalidateQueries({ queryKey: ["studio-explore", orgId, record.key] }); }
  };
  const choices = record.fields.filter((f) => f.kind === "choice" && !f.sensitive && f.choices.length);

  return (
    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-xl font-semibold text-slate-900 dark:text-white">{record.name}
          {data && <span className="ml-2 text-sm font-normal text-slate-500">{data.app} · {data.total.toLocaleString()} rows</span>}
        </h2>
        {data && <span className="text-xs text-slate-500">{freshness(data)}</span>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {where.map((c, i) => (
          <span key={i} className="inline-flex items-center gap-1.5 rounded-full bg-blue-50 px-3 py-1 text-xs font-medium text-blue-800 dark:bg-blue-950 dark:text-blue-200">
            {record.fields.find((f) => f.name === c.field)?.label} is {String(c.value)}
            <button type="button" aria-label="Remove this filter" onClick={() => { setWhere(where.filter((_, k) => k !== i)); setOffset(0); }}><X className="h-3 w-3" /></button>
          </span>
        ))}
        {choices.map((f) => (
          <label key={f.name} className="flex items-center gap-1.5 text-xs text-slate-500">
            {f.label}
            <select value="" onChange={(e) => { if (e.target.value) { setWhere([...where.filter((c) => c.field !== f.name), { field: f.name, op: "is", value: e.target.value }]); setOffset(0); } }}
              className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200">
              <option value="">Any</option>
              {f.choices.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
        ))}
        {isFetching && <Loader2 className="h-4 w-4 animate-spin text-slate-400" />}
      </div>
      {error && <p className="text-sm text-red-700">{error instanceof ApiError ? error.message : "Could not load the rows."}</p>}
      {!record.rows && !error && <p className="text-sm text-slate-500">{record.error ?? "No rows yet."}</p>}
      {data && data.rows.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-slate-200 dark:border-slate-800">
          <table className="w-full text-sm tabular-nums">
            <thead className="bg-slate-50 dark:bg-slate-950">
              <tr>
                {data.columns.map((c) => (
                  <th key={c.key} className="whitespace-nowrap px-3 py-2 text-left text-xs font-semibold text-slate-500">
                    {c.sensitive ? (
                      <span className="inline-flex items-center gap-1" title={c.why}><Lock className="h-3 w-3" />{c.label}</span>
                    ) : (
                      <button type="button" className="hover:text-slate-900 dark:hover:text-white"
                        onClick={() => setSort({ by: c.key, order: sort?.by === c.key && sort.order === "desc" ? "asc" : "desc" })}>
                        {c.label}{sort?.by === c.key ? (sort.order === "desc" ? " ↓" : " ↑") : ""}
                      </button>
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.rows.map((row, k) => (
                <tr key={k} className="border-t border-slate-100 dark:border-slate-800">
                  {row.map((v, i) => {
                    const c = data.columns[i];
                    const editable = canWrite && !c?.sensitive && c?.kind !== "link";
                    return (
                      <td key={i} onDoubleClick={() => editable && setEditing({ row: k, col: i, value: v == null ? "" : String(v) })}
                        title={editable ? "Double-click to change" : undefined}
                        className={`whitespace-nowrap px-3 py-2 ${c?.sensitive ? "text-slate-400" : "text-slate-800 dark:text-slate-200"} ${editable ? "cursor-text" : ""}`}>
                        {editing && editing.row === k && editing.col === i ? (
                          <input autoFocus aria-label={`New ${c.label}`} value={editing.value}
                            onChange={(e) => setEditing({ ...editing, value: e.target.value })}
                            onKeyDown={(e) => { if (e.key === "Enter") saveCell(k, i, editing.value); if (e.key === "Escape") setEditing(null); }}
                            onBlur={() => setEditing(null)} className="w-full rounded border border-blue-400 px-1 py-0.5 text-sm" />
                        ) : show(v, c?.kind)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && data.total > 100 && (
        <div className="flex items-center gap-3 text-sm">
          <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 100))} className="rounded-md border px-3 py-1 disabled:opacity-40">Previous</button>
          <span className="text-slate-500">{offset + 1}–{Math.min(offset + 100, data.total)} of {data.total.toLocaleString()}</span>
          <button type="button" disabled={offset + 100 >= data.total} onClick={() => setOffset(offset + 100)} className="rounded-md border px-3 py-1 disabled:opacity-40">Next</button>
        </div>
      )}
      {said && <p className="rounded-md bg-slate-100 px-3 py-2 text-sm dark:bg-slate-800">{said}</p>}
      {canWrite && data && (adding ? (
        <div className="flex flex-wrap items-end gap-2 rounded-lg border border-dashed border-slate-300 p-3 dark:border-slate-700">
          {data.columns.filter((c) => !c.sensitive && c.kind !== "link").slice(0, 8).map((c) => (
            <label key={c.key} className="text-xs text-slate-500">{c.label}
              <input value={adding[c.key] ?? ""} onChange={(e) => setAdding({ ...adding, [c.key]: e.target.value })}
                className="mt-1 block w-36 rounded-md border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-950" />
            </label>
          ))}
          <button type="button" onClick={addRow} className="rounded-md bg-blue-600 px-3 py-1.5 text-sm font-medium text-white">Add it</button>
          <button type="button" onClick={() => setAdding(null)} className="rounded-md px-3 py-1.5 text-sm">Cancel</button>
        </div>
      ) : (
        <div className="flex items-center gap-3 text-xs text-slate-500">
          <button type="button" onClick={() => setAdding({})} className="font-medium text-blue-700 hover:underline dark:text-blue-300">+ Add a row</button>
          <span>Double-click a cell to change it. Every change goes through the app’s own rules.</span>
        </div>
      ))}
      {data && data.columns.some((c) => c.sensitive) && (
        <p className="text-xs text-slate-500">Columns with a lock are sensitive in the app. Their values are never copied into Data Studio.</p>
      )}
    </section>
  );
}

export default function DataStudioData({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <YourData orgId={orgId} />;
}
