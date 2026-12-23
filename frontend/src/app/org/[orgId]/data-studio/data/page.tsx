"use client";
// Data Studio — Your data: every app's record types, how they connect, and
// their rows (docs/plans/2026-12-09-data-studio.md §3.3).

import { use, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Boxes, Lock, Plus, Search, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { ago, show, studio, studio2, type Condition, type StudioApp, type StudioRecord } from "@/lib/data-studio";
import { Matches } from "@/components/data-studio/Matches";
import { CombinedRecords, LinkYourself } from "@/components/data-studio/Combine";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { Badge, btn, Empty, Facts, Notice, pick, Spinner, StudioPage } from "@/components/data-studio/kit";

/** Owners and admins only: an app that cannot yet act for each person says so, with the one button that fixes it. */
function PrepareApp({ orgId, app }: { orgId: string; app: StudioApp }) {
  const qc = useQueryClient();
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true); setProblem(null);
    try { await studio.prepare(orgId, app.short_id); await qc.invalidateQueries({ queryKey: ["studio", orgId] }); }
    catch (e) { setProblem(e instanceof ApiError ? e.message : "Could not prepare this app."); }
    finally { setBusy(false); }
  };
  return (
    <div className="mx-2 space-y-1.5 rounded-lg bg-ds-wash px-2.5 py-2 text-xs text-ds-ink-2" data-testid="door-not-ready">
      <p>{app.door?.say}</p>
      <button type="button" onClick={run} disabled={busy} className="font-medium text-ds-act hover:underline disabled:opacity-60">
        {busy ? "Preparing…" : "Prepare this app"}
      </button>
      {problem && <p role="alert" className="text-ds-bad">{problem}</p>}
    </div>
  );
}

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
  const app = overview?.apps.find((a) => a.records.some((r) => r.key === picked));
  const pointedAtBy = useMemo(() => [...new Set((overview?.links ?? []).filter((l) => l.target === picked).map((l) => l.source))], [overview, picked]);

  return (
    <StudioPage orgId={orgId} wide>
      <div className="space-y-1">
        <h1 className="text-[28px] font-semibold leading-tight tracking-[-0.015em] text-ds-ink">Your data</h1>
        <p className="text-[15px] text-ds-ink-2">Everything your apps keep, and how it connects. Pick a kind of record to see its rows.</p>
      </div>
      {isLoading && <Spinner />}
      {overview?.me?.is_admin && <Matches orgId={orgId} />}
      {overview?.me?.is_admin && overview.apps.length > 1 && <LinkYourself orgId={orgId} overview={overview} />}
      {overview?.me?.is_data_owner && overview.apps.length > 1 && <CombinedRecords orgId={orgId} overview={overview} />}
      {overview && !overview.apps.length && (
        <Empty icon={<Boxes className="h-5 w-5" />} title="No app has data yet" body="Build an app in Forge and use it for a while. Its records show up here, ready to ask about." />
      )}
      {!!overview?.apps.length && (
        <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
          <aside className="w-full shrink-0 lg:sticky lg:top-16 lg:w-72">
            <div className="relative mb-3">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ds-ink-3" aria-hidden="true" />
              <label htmlFor="studio-find" className="sr-only">Find a kind of record</label>
              <input id="studio-find" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find a kind of record"
                className="h-10 w-full rounded-[10px] border border-ds-line bg-ds-paper pl-9 pr-3 text-sm text-ds-ink placeholder:text-ds-ink-3 focus:border-ds-act focus:outline-none focus:ring-2 focus:ring-ds-act/20" />
            </div>
            <div className="space-y-5 rounded-2xl border border-ds-line bg-ds-paper p-3 lg:max-h-[calc(100vh-13rem)] lg:overflow-y-auto">
              {overview.apps.map((a) => {
                const shown = a.records.filter((r) => !find.trim() || r.name.toLowerCase().includes(find.trim().toLowerCase()));
                if (!shown.length) return null;
                return (
                  <section key={a.short_id} className="space-y-1">
                    <div className="flex items-center justify-between gap-2 px-2 pb-1">
                      <h2 className="truncate text-[13px] font-semibold text-ds-ink">{a.name}</h2>
                      {a.kind === "source" ? <Badge>Source</Badge>
                        : a.source === "production" ? <Badge tone="good">Live</Badge>
                        : a.source === "preview" ? <Badge tone="warn" title="Not published yet, so these are its preview rows">Preview</Badge>
                        : <Badge>Not copied</Badge>}
                    </div>
                    {a.error && <p className="px-2 text-xs text-ds-warn">{a.error}</p>}
                    {a.kind !== "source" && a.door && !a.door.ready && <PrepareApp orgId={orgId} app={a} />}
                    {shown.map((r) => {
                      const on = picked === r.key;
                      return (
                        <button key={r.key} type="button" onClick={() => setPicked(r.key)} aria-current={on}
                          className={`flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-sm transition-colors ${on ? "bg-ds-act-soft font-medium text-ds-ink" : "text-ds-ink-2 hover:bg-ds-wash hover:text-ds-ink"}`}>
                          <span className="truncate">{r.name}</span>
                          <span className={`shrink-0 text-xs tabular-nums ${on ? "text-ds-act" : "text-ds-ink-3"}`}>{r.rows === null || r.rows === undefined || r.rows < 0 ? "" : r.rows.toLocaleString()}</span>
                        </button>
                      );
                    })}
                  </section>
                );
              })}
            </div>
          </aside>
          <div className="min-w-0 flex-1 space-y-5">
            {current && (
              <section className="space-y-4">
                <div className="space-y-2">
                  <h2 className="text-2xl font-semibold tracking-[-0.01em] text-ds-ink">{current.name}</h2>
                  <Facts items={[app?.name, current.rows != null && current.rows >= 0 ? `${current.rows.toLocaleString()} rows` : null,
                    app?.synced_at ? `copied ${ago(app.synced_at)}` : null]} />
                  <p className="max-w-3xl text-[15px] leading-relaxed text-ds-ink-2">{current.description || "The app’s design doesn’t describe this kind of record."}</p>
                </div>
                {(current.links.length > 0 || pointedAtBy.length > 0) && (
                  <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
                    {current.links.length > 0 && (
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className="text-ds-ink-2">Linked to</span>
                        {current.links.map((k) => (
                          <button key={k} type="button" onClick={() => setPicked(k)}
                            className="rounded-full bg-ds-act-soft px-2.5 py-0.5 text-[13px] font-medium text-ds-act hover:underline">{nameOf(k)}</button>
                        ))}
                      </span>
                    )}
                    {pointedAtBy.length > 0 && (
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className="text-ds-ink-2">Used in</span>
                        {pointedAtBy.map((k) => (
                          <button key={k} type="button" onClick={() => setPicked(k)}
                            className="rounded-full bg-ds-paper px-2.5 py-0.5 text-[13px] font-medium text-ds-ink ring-1 ring-ds-line hover:ring-ds-ink-3">{nameOf(k)}</button>
                        ))}
                      </span>
                    )}
                  </div>
                )}
              </section>
            )}
            {current && <Explore orgId={orgId} record={current}
              canWrite={!!overview?.me?.can_write && app?.kind !== "source"} />}
          </div>
        </div>
      )}
    </StudioPage>
  );
}

function Explore({ orgId, record, canWrite }: { orgId: string; record: StudioRecord; canWrite: boolean }) {
  const qc = useQueryClient();
  const [editing, setEditing] = useState<{ row: number; col: number; value: string } | null>(null);
  const [said, setSaid] = useState<{ ok: boolean; text: string } | null>(null);
  const [adding, setAdding] = useState<Record<string, string> | null>(null);
  const [where, setWhere] = useState<Condition[]>([]);
  const [sort, setSort] = useState<{ by: string; order: "asc" | "desc" } | null>(null);
  const [offset, setOffset] = useState(0);
  useEffect(() => { setWhere([]); setSort(null); setOffset(0); setSaid(null); setAdding(null); }, [record.key]);
  const { data, isFetching, error } = useQuery({
    queryKey: ["studio-explore", orgId, record.key, where, sort, offset],
    queryFn: () => studio.explore(orgId, { record: record.key, where, sort, offset }),
    enabled: record.rows !== null && record.rows !== undefined,
  });
  const saveCell = async (rowIdx: number, colIdx: number, value: string) => {
    const col = data!.columns[colIdx];
    const id = data!.ids?.[rowIdx];
    setEditing(null);
    if (!id) { setSaid({ ok: false, text: "This row cannot be changed here." }); return; }
    const r = await studio2.editCell(orgId, record.key, id, { [col.key]: value });
    setSaid({ ok: r.ok, text: r.message });
    if (r.ok) qc.invalidateQueries({ queryKey: ["studio-explore", orgId, record.key] });
  };
  const addRow = async () => {
    const r = await studio2.addRows(orgId, record.key, [adding ?? {}]);
    setSaid({ ok: !!r.added, text: r.results[0]?.message ?? "" });
    if (r.added) { setAdding(null); qc.invalidateQueries({ queryKey: ["studio-explore", orgId, record.key] }); }
  };
  const choices = record.fields.filter((f) => f.kind === "choice" && !f.sensitive && f.choices.length);

  return (
    <section className="overflow-hidden rounded-2xl border border-ds-line bg-ds-paper">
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
      {error && <div className="p-4"><Notice tone="bad">{error instanceof ApiError ? error.message : "The rows could not be loaded."}</Notice></div>}
      {!record.rows && !error && <p className="px-5 py-10 text-center text-sm text-ds-ink-2">{record.error ?? "There are no rows yet."}</p>}
      {data && data.rows.length === 0 && record.rows ? <p className="px-5 py-10 text-center text-sm text-ds-ink-2">No rows match these filters.</p> : null}
      {data && data.rows.length > 0 && (
        <div className="max-h-[62vh] overflow-auto">
          <table className="w-full text-sm tabular-nums">
            <thead className="sticky top-0 z-10 bg-ds-wash">
              <tr>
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
              {data.rows.map((row, k) => (
                <tr key={k} className="hover:bg-ds-wash/60">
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
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && data.total > 100 && (
        <div className="flex items-center justify-between gap-3 border-t border-ds-line px-4 py-3 text-sm">
          <span className="text-ds-ink-2">{(offset + 1).toLocaleString()} to {Math.min(offset + 100, data.total).toLocaleString()} of {data.total.toLocaleString()}</span>
          <span className="flex gap-2">
            <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 100))} className={btn("secondary", "sm")}>Previous</button>
            <button type="button" disabled={offset + 100 >= data.total} onClick={() => setOffset(offset + 100)} className={btn("secondary", "sm")}>Next</button>
          </span>
        </div>
      )}
      {said && <div className="border-t border-ds-line p-4"><Notice tone={said.ok ? "good" : "warn"}>{said.text}</Notice></div>}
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
          {canWrite && <button type="button" onClick={() => setAdding({})} className="inline-flex items-center gap-1 font-medium text-ds-act hover:underline"><Plus className="h-3.5 w-3.5" aria-hidden="true" />Add a row</button>}
          {canWrite && <span>Double-click a cell to change it. Every change goes through the app’s own rules.</span>}
          {data.columns.some((c) => c.sensitive) && <span className="inline-flex items-center gap-1"><Lock className="h-3 w-3" aria-hidden="true" />Locked columns are sensitive in the app and never copied here.</span>}
        </div>
      )}
    </section>
  );
}

export default function DataStudioData({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <YourData orgId={orgId} />;
}
