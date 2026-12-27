"use client";
// A kind of record's rows: filter, sort, change a cell, add a row — and pick records to change or remove many at once
// (plan 2026-12-27, part 2). Every change goes through the app's own rules, as the person.

import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, History as Clock, Lock, Pencil, Plus, Trash2, Undo2, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { show, studio, studio2, type BulkAsk, type Condition, type StudioRecord } from "@/lib/data-studio";
import { BulkChange, settable } from "@/components/data-studio/BulkChange";
import { HistoryBar, Story, useKept } from "@/components/data-studio/History";
import { btn, Notice, pick } from "@/components/data-studio/kit";

const PAGE = 100;

export function Explore({ orgId, record, canWrite: mayWrite, ids, startWith, pickAll = false }: {
  orgId: string; record: StudioRecord; canWrite: boolean;
  /** Only these records (a quality problem's). */
  ids?: string[] | null;
  /** Start with every record shown picked, ready to change. */
  pickAll?: boolean;
  /** A field the change starts on (a quality problem's). */
  startWith?: string;
}) {
  const qc = useQueryClient();
  const [editing, setEditing] = useState<{ row: number; col: number; value: string } | null>(null);
  const [said, setSaid] = useState<{ ok: boolean; text: string; undo?: string } | null>(null);
  const [adding, setAdding] = useState<Record<string, string> | null>(null);
  const [where, setWhere] = useState<Condition[]>([]);
  const [sort, setSort] = useState<{ by: string; order: "asc" | "desc" } | null>(null);
  const [offset, setOffset] = useState(0);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [allOf, setAllOf] = useState(false);
  const [changing, setChanging] = useState<"set" | "remove" | null>(null);
  const [asAt, setAsAt] = useState<string | null>(null);
  const [story, setStory] = useState<{ id: string; name: string } | null>(null);
  const { data: kept } = useKept(orgId, record);
  const canWrite = mayWrite && !asAt;          // a past day is read, never changed
  const idsKey = ids ? ids.join(",") : "";
  useEffect(() => { setWhere([]); setSort(null); setOffset(0); setSaid(null); setAdding(null); setPicked(new Set()); setAllOf(pickAll && mayWrite); setAsAt(null); }, [record.key, idsKey, pickAll, mayWrite]);
  useEffect(() => { setOffset(0); setPicked(new Set()); setAllOf(false); setEditing(null); }, [asAt]);
  useEffect(() => { if (where.length) { setPicked(new Set()); setAllOf(false); } }, [where]);
  const { data, isFetching, error } = useQuery({
    queryKey: ["studio-explore", orgId, record.key, where, sort, offset, idsKey, asAt],
    queryFn: () => studio.explore(orgId, { record: record.key, where, sort, offset, ids: ids ?? null, as_at: asAt }),
    enabled: record.rows !== null && record.rows !== undefined,
  });
  const fresh = () => {
    qc.invalidateQueries({ queryKey: ["studio-explore", orgId, record.key] });
    qc.invalidateQueries({ queryKey: ["studio-quality", orgId] });
  };
  const saveCell = async (rowIdx: number, colIdx: number, value: string) => {
    const col = data!.columns[colIdx];
    const id = data!.ids?.[rowIdx];
    setEditing(null);
    if (!id) { setSaid({ ok: false, text: "This row cannot be changed here." }); return; }
    const r = await studio2.editCell(orgId, record.key, id, { [col.key]: value });
    setSaid({ ok: r.ok, text: r.message });
    if (r.ok) fresh();
  };
  const addRow = async () => {
    const r = await studio2.addRows(orgId, record.key, [adding ?? {}]);
    setSaid({ ok: !!r.added, text: r.results[0]?.message ?? "" });
    if (r.added) { setAdding(null); fresh(); }
  };
  const undo = async (run: string) => {
    try {
      const r = await studio2.bulkUndo(orgId, run);
      setSaid({ ok: !r.skipped.length, text: r.message });
      fresh();
    } catch (e) { setSaid({ ok: false, text: e instanceof ApiError ? e.message : "It could not be undone." }); }
  };
  const choices = record.fields.filter((f) => f.kind === "choice" && !f.sensitive && f.choices.length);
  const pageIds = data?.ids ?? [];
  const canPick = canWrite && pageIds.length > 0 && settable(record).length > 0;
  const allOnPage = pageIds.length > 0 && pageIds.every((i) => picked.has(i));
  const count = allOf ? data?.total ?? 0 : picked.size;
  const ask: BulkAsk = allOf
    ? { record: record.key, where, ids: ids ?? null, every: !where.length && !ids }
    : { record: record.key, ids: [...picked] };
  const hasStory = !!kept?.first && pageIds.length > 0;
  const nameAt = Math.max(0, data?.columns.findIndex((c) => !c.sensitive && c.kind === "text") ?? 0);
  const toggle = (id: string) => { const n = new Set(picked); if (n.has(id)) n.delete(id); else n.add(id); setPicked(n); setAllOf(false); };

  return (
    <section className="overflow-hidden rounded-2xl border border-ds-line bg-ds-paper">
      {!ids && <HistoryBar orgId={orgId} record={record} asAt={asAt} onAsAt={setAsAt} />}
      {asAt && (
        <div className="border-b border-ds-line bg-ds-warn-soft/50 px-4 py-2.5 text-[13px] text-ds-ink">
          These are the records as Data Studio’s copy held them at the end of {new Date(`${asAt}T12:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" })}. They can’t be changed here.
        </div>
      )}
      {(choices.length > 0 || where.length > 0) && (
        <div className="flex flex-wrap items-center gap-2 border-b border-ds-line px-4 py-3">
          {where.map((c, i) => (
            <span key={i} className="inline-flex items-center gap-1.5 rounded-full bg-ds-act-soft py-1 pl-3 pr-1.5 text-[13px] font-medium text-ds-ink">
              {record.fields.find((f) => f.name === c.field)?.label}: {show(c.value, "choice")}
              <button type="button" aria-label="Remove this filter" className="rounded-full p-0.5 hover:bg-ds-paper"
                onClick={() => { setWhere(where.filter((_, k) => k !== i)); setOffset(0); }}><X className="h-3.5 w-3.5" /></button>
            </span>
          ))}
          {choices.filter((f) => !where.some((c) => c.field === f.name)).map((f) => (
            <label key={f.name} className="inline-flex items-center gap-1.5 text-[13px] text-ds-ink-2">
              <span className="sr-only">Filter by </span>{f.label}
              <select value="" onChange={(e) => { if (e.target.value) { setWhere([...where.filter((c) => c.field !== f.name), { field: f.name, op: "is", value: e.target.value }]); setOffset(0); } }}
                className={`${pick} py-1 text-[13px]`}>
                <option value="">Any</option>
                {f.choices.map((c) => <option key={c} value={c}>{show(c, "choice")}</option>)}
              </select>
            </label>
          ))}
          {isFetching && <span className="text-xs text-ds-ink-3">Updating…</span>}
        </div>
      )}
      {count > 0 && (
        <div className="ds-rise flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-ds-line bg-ds-act-soft/60 px-4 py-2.5 text-sm">
          <span className="font-medium text-ds-ink">{count.toLocaleString()} selected</span>
          {!allOf && allOnPage && data && data.total > pageIds.length && (
            <button type="button" onClick={() => setAllOf(true)} className="font-medium text-ds-act hover:underline">
              Select all {data.total.toLocaleString()}{where.length || ids ? " that match" : ""}
            </button>
          )}
          <span className="ml-auto flex flex-wrap gap-2">
            <button type="button" onClick={() => setChanging("set")} className={btn("primary", "sm")}><Pencil className="h-3.5 w-3.5" aria-hidden="true" />Change</button>
            <button type="button" onClick={() => setChanging("remove")} className={btn("danger", "sm")}><Trash2 className="h-3.5 w-3.5" aria-hidden="true" />Remove</button>
            <button type="button" onClick={() => { setPicked(new Set()); setAllOf(false); }} className={btn("quiet", "sm")}>Clear</button>
          </span>
        </div>
      )}
      {error && <div className="p-4"><Notice tone="bad">{error instanceof ApiError ? error.message : "The rows could not be loaded."}</Notice></div>}
      {!record.rows && !error && <p className="px-5 py-10 text-center text-sm text-ds-ink-2">{record.error ?? "There are no rows yet."}</p>}
      {data && data.rows.length === 0 && record.rows ? <p className="px-5 py-10 text-center text-sm text-ds-ink-2">{ids ? "None of these records is left: they may have been put right." : "No rows match these filters."}</p> : null}
      {data && data.rows.length > 0 && (
        <div className="max-h-[62vh] overflow-auto">
          <table className="w-full text-sm tabular-nums">
            <thead className="sticky top-0 z-10 bg-ds-wash">
              <tr>
                {canPick && (
                  <th scope="col" className="w-10 border-b border-ds-line px-4 py-2.5">
                    <input type="checkbox" aria-label="Select every record on this page" checked={allOnPage}
                      onChange={() => { setAllOf(false); setPicked(allOnPage ? new Set([...picked].filter((i) => !pageIds.includes(i))) : new Set([...picked, ...pageIds])); }} />
                  </th>
                )}
                {hasStory && <th scope="col" className="w-10 border-b border-ds-line px-2 py-2.5"><span className="sr-only">History</span></th>}
                {data.columns.map((c) => (
                  <th key={c.key} scope="col" className="whitespace-nowrap border-b border-ds-line px-4 py-2.5 text-left text-xs font-semibold text-ds-ink-2">
                    {c.sensitive ? (
                      <span className="inline-flex items-center gap-1 text-ds-ink-3" title={c.why}><Lock className="h-3 w-3" aria-hidden="true" />{c.label}</span>
                    ) : (
                      <button type="button" className="inline-flex items-center gap-1 hover:text-ds-ink" aria-sort={sort?.by === c.key ? (sort.order === "desc" ? "descending" : "ascending") : undefined}
                        onClick={() => setSort({ by: c.key, order: sort?.by === c.key && sort.order === "desc" ? "asc" : "desc" })}>
                        {c.label}
                        {sort?.by === c.key && (sort.order === "desc" ? <ArrowDown className="h-3 w-3" /> : <ArrowUp className="h-3 w-3" />)}
                      </button>
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-ds-line">
              {data.rows.map((row, k) => {
                const id = pageIds[k];
                const on = allOf || (!!id && picked.has(id));
                return (
                  <tr key={k} className={on ? "bg-ds-act-soft/40" : "hover:bg-ds-wash/60"}>
                    {canPick && (
                      <td className="w-10 px-4 py-2.5">
                        {id && <input type="checkbox" aria-label="Select this record" checked={on} disabled={allOf} onChange={() => toggle(id)} />}
                      </td>
                    )}
                    {hasStory && (
                      <td className="w-10 px-2 py-2.5">
                        {id && <button type="button" aria-label="This record's history" title="Its history"
                          onClick={() => setStory({ id, name: String(row[nameAt] ?? id) })}
                          className="rounded p-1 text-ds-ink-3 hover:bg-ds-wash hover:text-ds-act"><Clock className="h-3.5 w-3.5" /></button>}
                      </td>
                    )}
                    {row.map((v, i) => {
                      const c = data.columns[i];
                      const editable = canWrite && !c?.sensitive && c?.kind !== "link";
                      return (
                        <td key={i} onDoubleClick={() => editable && setEditing({ row: k, col: i, value: v == null ? "" : String(v) })}
                          title={editable ? "Double-click to change" : undefined}
                          className={`whitespace-nowrap px-4 py-2.5 ${c?.sensitive ? "text-ds-ink-3" : "text-ds-ink"} ${editable ? "cursor-text" : ""}`}>
                          {editing && editing.row === k && editing.col === i ? (
                            <input autoFocus aria-label={`New ${c.label}`} value={editing.value}
                              onChange={(e) => setEditing({ ...editing, value: e.target.value })}
                              onKeyDown={(e) => { if (e.key === "Enter") saveCell(k, i, editing.value); if (e.key === "Escape") setEditing(null); }}
                              onBlur={() => setEditing(null)} className="w-full min-w-[8rem] rounded-md border border-ds-act bg-ds-paper px-2 py-1 text-sm text-ds-ink outline-none ring-2 ring-ds-act/20" />
                          ) : c?.sensitive ? "••••" : show(v, c?.kind)}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {data && data.total > PAGE && (
        <div className="flex items-center justify-between gap-3 border-t border-ds-line px-4 py-3 text-sm">
          <span className="text-ds-ink-2">{(offset + 1).toLocaleString()} to {Math.min(offset + PAGE, data.total).toLocaleString()} of {data.total.toLocaleString()}</span>
          <span className="flex gap-2">
            <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} className={btn("secondary", "sm")}>Previous</button>
            <button type="button" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)} className={btn("secondary", "sm")}>Next</button>
          </span>
        </div>
      )}
      {said && (
        <div className="border-t border-ds-line p-4">
          <Notice tone={said.ok ? "good" : "warn"} action={said.undo ? (
            <button type="button" onClick={() => undo(said.undo!)} className={btn("secondary", "sm")}><Undo2 className="h-3.5 w-3.5" aria-hidden="true" />Undo</button>
          ) : undefined}>{said.text}</Notice>
        </div>
      )}
      {canWrite && data && adding && (
        <div className="ds-rise space-y-3 border-t border-ds-line bg-ds-wash/60 p-4">
          <p className="text-sm font-medium text-ds-ink">A new {record.name.toLowerCase()}</p>
          <div className="flex flex-wrap items-end gap-3">
            {data.columns.filter((c) => !c.sensitive && c.kind !== "link").slice(0, 8).map((c) => (
              <label key={c.key} className="space-y-1 text-[13px] text-ds-ink-2">
                <span className="block">{c.label}</span>
                <input value={adding[c.key] ?? ""} onChange={(e) => setAdding({ ...adding, [c.key]: e.target.value })}
                  className="block h-9 w-40 rounded-lg border border-ds-line bg-ds-paper px-2.5 text-sm text-ds-ink focus:border-ds-act focus:outline-none" />
              </label>
            ))}
            <button type="button" onClick={addRow} className={btn("primary", "sm")}>Add it</button>
            <button type="button" onClick={() => setAdding(null)} className={btn("quiet", "sm")}>Cancel</button>
          </div>
        </div>
      )}
      {data && (canWrite || data.columns.some((c) => c.sensitive)) && !adding && (
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-ds-line px-4 py-3 text-[13px] text-ds-ink-2">
          {canWrite && !ids && <button type="button" onClick={() => setAdding({})} className="inline-flex items-center gap-1 font-medium text-ds-act hover:underline"><Plus className="h-3.5 w-3.5" aria-hidden="true" />Add a row</button>}
          {canWrite && <span>Double-click a cell to change it, or tick records to change many at once. Every change goes through the app’s own rules.</span>}
          {data.columns.some((c) => c.sensitive) && <span className="inline-flex items-center gap-1"><Lock className="h-3 w-3" aria-hidden="true" />Locked columns are sensitive in the app and never copied here.</span>}
        </div>
      )}
      {story && <Story orgId={orgId} record={record} id={story.id} name={story.name} onClose={() => setStory(null)} />}
      {changing && (
        <BulkChange orgId={orgId} record={record} ask={ask} count={count} remove={changing === "remove"} startWith={startWith}
          onClose={() => setChanging(null)}
          onDone={(d) => {
            setChanging(null); setPicked(new Set()); setAllOf(false); fresh();
            const refused = d.refused ? ` ${d.refused.toLocaleString()} ${d.refused === 1 ? "was" : "were"} left as ${d.refused === 1 ? "it was" : "they were"}. ${d.reasons.join("; ")}.` : "";
            setSaid({ ok: !d.refused, text: d.message + "." + refused + (d.shown ? "" : " It shows in reports after the next “Refresh data”."), undo: d.run ?? undefined });
          }} />
      )}
    </section>
  );
}
