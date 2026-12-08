"use client";
// Data Studio — one board: tiles under one filter bar; edit to drag, resize,
// add a report or a note; share, export, schedule, versions.

import { Suspense, use, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, Download, History, Loader2, Pencil, Plus, Share2, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2, WINDOWS, type Tile } from "@/lib/data-studio";
import { StudioHeader, useOverview } from "@/components/data-studio/StudioHeader";
import { BoardGrid } from "@/components/data-studio/BoardGrid";
import { ShareDialog } from "@/components/data-studio/ShareDialog";
import { ExportMenu } from "@/components/data-studio/ExportMenu";
import { Versions } from "@/components/data-studio/Versions";

function Board({ orgId, boardId }: { orgId: string; boardId: string }) {
  const router = useRouter();
  const search = useSearchParams();
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const { data: item } = useQuery({ queryKey: ["studio-item", orgId, boardId], queryFn: () => studio2.item(orgId, boardId) });
  const [filters, setFilters] = useState<{ label: string; value: unknown }[] | null>(null);
  const [period, setPeriod] = useState<string | null>(null);
  const [editing, setEditing] = useState(search.get("edit") === "1");
  const [draft, setDraft] = useState<Tile[] | null>(null);
  const [name, setName] = useState("");
  const [panel, setPanel] = useState<"share" | "export" | "versions" | "add" | null>(null);
  useEffect(() => { if (item && !name) setName(item.name); }, [item, name]);

  const { data: result, isFetching, error } = useQuery({
    queryKey: ["studio-run", orgId, boardId, item?.version, JSON.stringify(filters), period],
    queryFn: () => studio2.run(orgId, boardId, { filters, period }),
    enabled: !!item,
  });
  const save = useMutation({
    mutationFn: () => studio2.save(orgId, boardId, { name, body: { ...(item?.body ?? {}), tiles: (draft ?? []).map(({ columns, rows, chart, how, error: _e, note, ...t }) => t) } }),
    onSuccess: (saved) => { qc.setQueryData(["studio-item", orgId, boardId], saved); setEditing(false); setDraft(null); },
  });
  const trust = useMutation({ mutationFn: (t: boolean) => studio2.trust(orgId, boardId, t), onSuccess: (s) => qc.setQueryData(["studio-item", orgId, boardId], s) });
  const remove = useMutation({ mutationFn: () => studio2.remove(orgId, boardId), onSuccess: () => router.replace(`/org/${orgId}/data-studio/boards`) });

  const canEdit = item?.level === "owner" || item?.level === "editor";
  // in edit mode the tiles come from the saved layout, carrying the answers already drawn
  const answered = new Map((result?.tiles ?? []).map((t) => [t.id, t]));
  const layout: Tile[] = (draft ?? (item?.body?.tiles as Tile[] | undefined) ?? []).map((t) => ({ ...t, ...(answered.get(t.id) ?? {}), w: t.w, h: t.h, title: t.title }));
  const options = result?.filter_options ?? [];
  const btn = "inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800";
  const valueOf = (label: string) => String((filters ?? result?.filters ?? []).find((f) => f.label === label)?.value ?? "");

  return (
    <div className="flex min-h-full flex-col">
      <StudioHeader orgId={orgId} />
      <div className="space-y-4 px-6 py-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              {editing ? (
                <input aria-label="Board name" value={name} onChange={(e) => setName(e.target.value)}
                  className="min-w-0 rounded-md border border-slate-300 px-2 py-1 text-2xl font-semibold dark:border-slate-700 dark:bg-slate-900" />
              ) : <h1 className="truncate text-2xl font-semibold text-slate-900 dark:text-white">{item?.name}</h1>}
              {item?.trusted && <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-xs font-semibold text-emerald-800"><BadgeCheck className="h-3.5 w-3.5" />Trusted</span>}
            </div>
            <p className="text-xs text-slate-500">{result?.fresh}{result ? ` · ${result.rows_mode === "same" ? "everyone sees the owner’s numbers" : "each person sees their own rows"}` : ""}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            {editing ? (
              <>
                <button type="button" className={btn} onClick={() => setPanel("add")}><Plus className="h-4 w-4" />Add</button>
                <button type="button" className={btn} onClick={() => { setEditing(false); setDraft(null); setName(item?.name ?? ""); }}>Cancel</button>
                <button type="button" onClick={() => save.mutate()} disabled={save.isPending}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-60">
                  {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}Save
                </button>
              </>
            ) : (
              <>
                {canEdit && <button type="button" className={btn} onClick={() => { setEditing(true); setDraft((item?.body?.tiles as Tile[]) ?? []); }}><Pencil className="h-4 w-4" />Edit</button>}
                <button type="button" className={btn} onClick={() => setPanel("versions")}><History className="h-4 w-4" />Versions</button>
                <button type="button" className={btn} onClick={() => setPanel("export")}><Download className="h-4 w-4" />Export</button>
                {canEdit && <button type="button" className={btn} onClick={() => setPanel("share")}><Share2 className="h-4 w-4" />Share</button>}
                {overview?.me?.is_admin && <button type="button" className={btn} onClick={() => trust.mutate(!item?.trusted)}>{item?.trusted ? "Not trusted" : "Mark Trusted"}</button>}
                {item?.level === "owner" && <button type="button" className={btn} aria-label="Delete board" onClick={() => { if (confirm("Delete this board?")) remove.mutate(); }}><Trash2 className="h-4 w-4" /></button>}
              </>
            )}
          </div>
        </div>
        {(
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white px-4 py-2.5 dark:border-slate-800 dark:bg-slate-900">
            <label className="flex items-center gap-2 text-xs text-slate-500">Period
              <select value={period ?? result?.period ?? "all"} onChange={(e) => setPeriod(e.target.value)}
                className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm text-slate-800 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200">
                {WINDOWS.map((w) => <option key={w.id} value={w.id}>{w.label}</option>)}
              </select>
            </label>
            {options.map((o) => (
              <label key={o.label} className="flex items-center gap-2 text-xs text-slate-500">{o.label}
                <select value={valueOf(o.label)} onChange={(e) => {
                  const rest = (filters ?? result?.filters ?? []).filter((f) => f.label !== o.label);
                  setFilters(e.target.value ? [...rest, { label: o.label, value: e.target.value }] : rest);
                }} className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm text-slate-800 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200">
                  <option value="">All</option>{o.choices.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
              </label>
            ))}
            {isFetching && <Loader2 className="h-4 w-4 animate-spin text-slate-400" />}
            <span className="ml-auto text-xs text-slate-500">Filters apply to every tile</span>
          </div>
        )}
        {(result?.notes ?? []).map((n) => <p key={n} className="text-xs text-amber-800 dark:text-amber-300">{n}</p>)}
        {error && <p className="text-sm text-red-700">{error instanceof ApiError ? error.message : "This board could not be opened."}</p>}
        {save.isError && <p className="text-sm text-red-700">{save.error instanceof ApiError ? save.error.message : "Could not save."}</p>}
        {layout.length === 0 && !editing ? <p className="text-sm text-slate-500">This board is empty.{canEdit ? " Press Edit to add reports." : ""}</p>
          : <BoardGrid tiles={layout} editing={editing} onChange={setDraft} />}
      </div>
      {panel === "add" && <AddTile orgId={orgId} onAdd={(t) => { setDraft([...(draft ?? []), t]); setPanel(null); }} onClose={() => setPanel(null)} />}
      {panel === "share" && item && <ShareDialog orgId={orgId} itemId={item.id} kind="board" name={item.name} filterOptions={options}
        linksAllowed={!!overview?.me?.links_allowed} onClose={() => setPanel(null)} />}
      {panel === "export" && item && <ExportMenu orgId={orgId} itemId={item.id} name={item.name} filters={filters} period={period}
        canSchedule={canEdit} onClose={() => setPanel(null)} />}
      {panel === "versions" && item && <Versions orgId={orgId} itemId={item.id} canEdit={canEdit}
        onRestored={(saved) => { setName(saved.name); setPanel(null); }} onClose={() => setPanel(null)} />}
    </div>
  );
}

function AddTile({ orgId, onAdd, onClose }: { orgId: string; onAdd: (t: Tile) => void; onClose: () => void }) {
  const { data: reports } = useQuery({ queryKey: ["studio-items", orgId, "report"], queryFn: () => studio2.items(orgId, "report") });
  const id = () => `t${Date.now().toString(36)}`;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/30 p-6" onClick={onClose}>
      <section role="dialog" aria-modal="true" aria-label="Add to the board" onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md space-y-3 rounded-xl bg-white p-6 shadow-xl dark:bg-slate-900">
        <h2 className="text-lg font-semibold">Add to the board</h2>
        <button type="button" onClick={() => onAdd({ id: id(), kind: "text", title: "Note", text: "", w: 2, h: 1 })}
          className="w-full rounded-lg border border-dashed border-slate-300 px-3 py-2 text-left text-sm dark:border-slate-600">A note (text)</button>
        <h3 className="text-sm font-semibold text-slate-600">A saved report</h3>
        <ul className="max-h-80 space-y-1 overflow-y-auto">
          {(reports ?? []).map((r) => (
            <li key={r.id}><button type="button" onClick={() => onAdd({ id: id(), kind: "report", report_id: r.id, title: r.name, w: 2, h: 1 })}
              className="w-full rounded-md px-3 py-2 text-left text-sm hover:bg-slate-50 dark:hover:bg-slate-800">{r.name}</button></li>
          ))}
          {reports && !reports.length && <li className="text-sm text-slate-500">No saved reports yet.</li>}
        </ul>
      </section>
    </div>
  );
}

export default function BoardPage({ params }: { params: Promise<{ orgId: string; boardId: string }> }) {
  const { orgId, boardId } = use(params);
  return <Suspense fallback={null}><Board orgId={orgId} boardId={boardId} /></Suspense>;
}
