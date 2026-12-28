"use client";
// Data Studio — one board: tiles under one filter bar; edit to drag, resize,
// add a report or a note; share, export, schedule, versions.

import { Suspense, use, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AppWindow, BadgeCheck, BarChart3, BellRing, ChevronLeft, Download, History, LayoutGrid, Pencil, Plus, Rocket, Share2, ShieldCheck, StickyNote, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { filterFor, studio2, type BoardFilter, type BoardLook, type DrillStep, type Tile } from "@/lib/data-studio";
import { LookControls, PageTabs, themeStyle, Views } from "@/components/data-studio/BoardLook";

/** What a board keeps of a tile: where it is and what it reads, never an answer drawn on it. */
const KEEP = ["id", "kind", "report_id", "query", "title", "text", "w", "h", "page", "pos", "phone"] as const;
const kept = (t: Tile) => Object.fromEntries(KEEP.filter((k) => t[k] !== undefined).map((k) => [k, t[k]])) as unknown as Tile;

/** All tiles, with one page's tiles replaced by `next` in the places they held (a tile moved to another page stays). */
function mergePage(all: Tile[], onPage: (t: Tile) => boolean, next: Tile[]): Tile[] {
  const byId = new Map(next.map((t) => [t.id, t]));
  const out = all.filter((t) => !onPage(t) || byId.has(t.id)).map((t) => byId.get(t.id) ?? t);
  return [...out, ...next.filter((t) => !all.some((a) => a.id === t.id))];
}
import type { Picked } from "@/components/data-studio/charts";
import { atOf, DrillView, PickBar } from "@/components/data-studio/Drill";
import { FilterBar } from "@/components/data-studio/FilterBar";
import { WhatIfBar, WhatIfEditor } from "@/components/data-studio/WhatIf";
import { useDebounced } from "@/components/data-studio/ReportBuilder";
import { ItemFacts } from "@/components/data-studio/ItemFacts";
import { AlertMe } from "@/components/data-studio/AlertMe";
import { EmbedOnApp } from "@/components/data-studio/EmbedOnApp";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { BoardGrid } from "@/components/data-studio/BoardGrid";
import { ShareDialog } from "@/components/data-studio/ShareDialog";
import { NoAccess } from "@/components/data-studio/AccessAsk";
import { ExportMenu } from "@/components/data-studio/ExportMenu";
import { Versions } from "@/components/data-studio/Versions";
import { StageBar, stageOf, useStageSwitch } from "@/components/data-studio/Stages";
import { Badge, btn, Busy, Dialog, Empty, MenuItem, More, Notice, Spinner, StudioPage } from "@/components/data-studio/kit";

function Board({ orgId, boardId }: { orgId: string; boardId: string }) {
  const router = useRouter();
  const search = useSearchParams();
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const { data: item, error: itemError } = useQuery({ queryKey: ["studio-item", orgId, boardId], queryFn: () => studio2.item(orgId, boardId), retry: false });
  const [filters, setFilters] = useState<BoardFilter[] | null>(null);
  const [picked, setPicked] = useState<{ tile: Tile; p: Picked } | null>(null);
  const [drill, setDrill] = useState<{ tile: Tile; steps: DrillStep[] } | null>(null);
  const [lookDraft, setLookDraft] = useState<BoardLook | null>(null);
  const [page, setPage] = useState<string | null>(null);
  const [period, setPeriod] = useState<string | null>(null);
  const [values, setValues] = useState<Record<string, number>>({});
  const [picks, setPicks] = useState<Record<string, number>>({});
  const [whatIf, setWhatIf] = useState(false);
  const slid = useDebounced(values, 350);     // a slider asks once it stops, not at every step
  const [editing, setEditing] = useState(search.get("edit") === "1");
  const [draft, setDraft] = useState<Tile[] | null>(null);
  const [name, setName] = useState("");
  const [panel, setPanel] = useState<"share" | "export" | "versions" | "add" | "alert" | "embed" | null>(null);
  const [asViewers, setAsViewers] = useState(false);     // an editor looking at the published board, not the draft
  const staged = stageOf(item);
  const seePublished = asViewers && !!staged && !editing && staged.published !== item?.version;
  useEffect(() => { if (item && !name) setName(item.name); }, [item, name]);
  useEffect(() => { if (editing && item && draft === null) setDraft((item.body?.tiles as Tile[]) ?? []); }, [editing, item, draft]);
  const saved = (item?.body ?? {}) as BoardLook;
  const look: BoardLook = lookDraft ?? saved;
  const pages = look.pages ?? [];
  const onPageId = page && pages.some((p) => p.id === page) ? page : pages[0]?.id ?? null;
  // a tile on no page, or on one just taken away, is on the first page (as the backend keeps it)
  const onPage = (t: Tile) => !onPageId || (pages.some((p) => p.id === t.page) ? t.page : pages[0]?.id) === onPageId;

  const { data: result, isFetching, error } = useQuery({
    queryKey: ["studio-run", orgId, boardId, item?.version, JSON.stringify(filters), period, editing ? null : onPageId, JSON.stringify(slid), JSON.stringify(picks), seePublished, staged?.published],
    // a board with pages answers the page on screen; in edit mode every page, so a tile moved shows its answer
    queryFn: () => studio2.run(orgId, boardId, { filters, period, params: slid, switches: picks, ...(onPageId && !editing ? { page: onPageId } : {}),
      ...(seePublished ? { published: true } : {}) }),
    placeholderData: (prev) => prev,      // a slider moving keeps the tiles drawn while the next answer comes
    enabled: !!item,
  });
  const drilled = useQuery({
    queryKey: ["studio-drill", orgId, boardId, item?.version, JSON.stringify(filters), period, JSON.stringify(slid), JSON.stringify(picks), JSON.stringify(drill && { t: drill.tile.id, s: drill.steps })],
    queryFn: () => studio2.run(orgId, boardId, { filters, period, params: slid, switches: picks, drill: { tile: drill!.tile.id, steps: drill!.steps } }),
    enabled: !!item && !!drill && drill.steps.length > 0, retry: false,
  });
  const save = useMutation({
    mutationFn: () => studio2.save(orgId, boardId, { name, body: { ...(item?.body ?? {}), ...look, tiles: (draft ?? []).map(kept) } }),
    onSuccess: (saved) => { qc.setQueryData(["studio-item", orgId, boardId], saved); setEditing(false); setDraft(null); setLookDraft(null); },
  });
  const shareViews = useMutation({
    mutationFn: (views: BoardLook["views"]) => studio2.save(orgId, boardId, { name: item!.name, body: { ...(item?.body ?? {}), views } }),
    onSuccess: (s) => qc.setQueryData(["studio-item", orgId, boardId], s),
  });
  const trust = useMutation({ mutationFn: (t: boolean) => studio2.trust(orgId, boardId, t), onSuccess: (s) => qc.setQueryData(["studio-item", orgId, boardId], s) });
  const remove = useMutation({ mutationFn: () => studio2.remove(orgId, boardId), onSuccess: () => router.replace(`/org/${orgId}/data-studio/boards`) });

  const canEdit = item?.level === "owner" || item?.level === "editor";
  const stageSwitch = useStageSwitch(orgId, item);
  // in edit mode the tiles come from the saved layout, carrying the answers already drawn; looking at what viewers
  // see, they come from the published board's answer as it is
  const answered = new Map((result?.tiles ?? []).map((t) => [t.id, t]));
  const all: Tile[] = seePublished ? (result?.tiles ?? []) : (draft ?? (item?.body?.tiles as Tile[] | undefined) ?? []).map((t) => ({ ...t, ...(answered.get(t.id) ?? {}), w: t.w, h: t.h, title: t.title,
    page: t.page, pos: t.pos, phone: t.phone }));
  const layout = all.filter(onPage);
  const options = result?.filter_options ?? [];
  const current = filters ?? result?.filters ?? [];
  const recordsOk = result?.rows_mode === "own";
  const drillTile = drilled.data?.tiles[0];
  const startEditing = () => { setEditing(true); setDraft((item?.body?.tiles as Tile[]) ?? []); setLookDraft(saved); };

  if (itemError instanceof ApiError && itemError.status === 403) return <StudioPage orgId={orgId}><NoAccess orgId={orgId} itemId={boardId} what="board" /></StudioPage>;
  if (!item) return <StudioPage orgId={orgId} wide><Spinner label="Opening the board" /></StudioPage>;
  return (
    <StudioPage orgId={orgId} wide>
      <div className="space-y-3">
        <Link href={`/org/${orgId}/data-studio/boards`} className="inline-flex items-center gap-1 text-[13px] font-medium text-ds-ink-2 hover:text-ds-ink">
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />Boards
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex items-center gap-3">
              {editing ? (
                <input aria-label="Board name" value={name} onChange={(e) => setName(e.target.value)}
                  className="min-w-0 flex-1 rounded-lg border border-ds-line bg-ds-paper px-2 py-0.5 text-[28px] font-semibold tracking-[-0.015em] text-ds-ink focus:border-ds-act focus:outline-none" />
              ) : <h1 className="truncate text-[28px] font-semibold tracking-[-0.015em] text-ds-ink">{item.name}</h1>}
              {item.trusted && <Badge tone="good"><BadgeCheck className="h-3.5 w-3.5" />Trusted</Badge>}
            </div>
            {result && !editing && (
              <p className="text-[13px] text-ds-ink-2">
                {result.rows_mode === "same" ? "Everyone sees the owner’s numbers." : "Each person sees only the rows they’re allowed to."} {result.fresh}
              </p>
            )}
            {!editing && <ItemFacts orgId={orgId} id={item.id} />}
          </div>
          {!editing && (
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" className={btn("secondary")} onClick={() => setPanel("export")}><Download className="h-4 w-4" aria-hidden="true" />Export</button>
              {canEdit && <button type="button" className={btn("secondary")} onClick={() => setPanel("share")}><Share2 className="h-4 w-4" aria-hidden="true" />Share</button>}
              {canEdit && <button type="button" className={btn("primary")} onClick={startEditing}><Pencil className="h-4 w-4" aria-hidden="true" />Edit board</button>}
              <More>{(close) => (<>
                <MenuItem onClick={() => { close(); setPanel("versions"); }}><History className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />Earlier versions</MenuItem>
                <MenuItem onClick={() => { close(); setPanel("alert"); }}><BellRing className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />Alert me</MenuItem>
                {canEdit && <MenuItem onClick={() => { close(); setPanel("embed"); }}><AppWindow className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />Put on an app page</MenuItem>}
                {canEdit && <MenuItem onClick={() => { close(); if (staged ? confirm("Stop using drafts? Viewers will see every save as it is made, starting with the latest.") : true) stageSwitch.mutate(!staged); }}>
                  <Rocket className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />{staged ? "Stop using drafts" : "Use drafts: publish when ready"}</MenuItem>}
                {(overview?.me?.is_data_owner ?? overview?.me?.is_admin) && <MenuItem onClick={() => { close(); trust.mutate(!item.trusted); }}><ShieldCheck className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />{item.trusted ? "Stop marking as trusted" : "Mark as trusted"}</MenuItem>}
                {item.level === "owner" && <MenuItem danger onClick={() => { close(); if (confirm("Delete this board for everyone it is shared with?")) remove.mutate(); }}><Trash2 className="h-4 w-4" aria-hidden="true" />Delete board</MenuItem>}
              </>)}</More>
            </div>
          )}
        </div>
      </div>

      {canEdit && !editing && item && <StageBar orgId={orgId} item={item} viewing={seePublished} onViewing={setAsViewers} />}

      {editing && (
        <div className="sticky top-14 z-20 flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-ds-ink px-5 py-3 text-ds-paper shadow-lg">
          <span className="text-sm">Editing. Drag tiles to move them, and use each tile’s controls to resize or remove it.</span>
          <LookControls look={look} tiles={all} onLook={setLookDraft} onTiles={(t) => setDraft(t.map(kept))} />
          <span className="flex flex-wrap gap-2">
            <button type="button" onClick={() => setPanel("add")} className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-white/10 px-3 text-sm font-semibold hover:bg-white/20"><Plus className="h-4 w-4" aria-hidden="true" />Add a tile</button>
            <button type="button" onClick={() => setWhatIf(true)} className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-white/10 px-3 text-sm font-semibold hover:bg-white/20">What if</button>
            <button type="button" onClick={() => { setEditing(false); setDraft(null); setLookDraft(null); setName(item.name); }} className="inline-flex h-9 items-center rounded-lg px-3 text-sm font-semibold hover:bg-white/10">Cancel</button>
            <button type="button" onClick={() => save.mutate()} disabled={save.isPending} className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-ds-paper px-4 text-sm font-semibold text-ds-ink hover:opacity-90 disabled:opacity-60">
              <Busy on={save.isPending} />Save board
            </button>
          </span>
        </div>
      )}

      <div className="space-y-4" style={themeStyle(look.theme)}>
      <PageTabs pages={pages} current={onPageId ?? ""} onPick={setPage} editing={editing} onPages={(p) => setLookDraft({ ...look, pages: p })} />
      {!editing && (
        <div className="flex flex-wrap items-center gap-2">
          <Views boardId={boardId} shared={saved.views ?? []} canShare={canEdit}
            now={{ filters: current, period: period ?? result?.period ?? null, page: onPageId }}
            onApply={(v) => { setFilters(v.filters); setPeriod(v.period ?? "all"); if (v.page) setPage(v.page); }}
            onShare={(views) => shareViews.mutate(views)} />
          <WhatIfBar params={look.params ?? []} switches={look.switches ?? []} values={{ ...(result?.params ?? {}), ...values }}
            picks={{ ...(result?.switches ?? {}), ...picks }} onValue={(id, v) => setValues((x) => ({ ...x, [id]: v }))}
            onPick={(id, n) => setPicks((x) => ({ ...x, [id]: n }))} />
          <FilterBar options={options} filters={current} period={period ?? result?.period ?? "all"} onPeriod={setPeriod}
            onFilters={setFilters} status={isFetching ? "Updating…" : "These apply to every tile. Click any bar or row to filter by it or drill in."} />
        </div>
      )}
      {picked && !editing && (
        <PickBar picked={picked.p} columns={picked.tile.columns ?? []} recordsOk={recordsOk} onClose={() => setPicked(null)}
          onFilter={filterFor(picked.p.column, picked.p.value) ? () => {
            const f = filterFor(picked.p.column, picked.p.value)!;
            setFilters([...current.filter((x) => x.label !== f.label), f]);
            setPicked(null);
          } : undefined}
          choices={picked.tile.drill}
            onDrill={(to, by) => { setDrill({ tile: picked.tile, steps: [{ at: atOf(picked.p), to, ...(by ? { by } : {}) }] }); setPicked(null); }} />
      )}
      {(result?.notes ?? []).map((n) => <Notice key={n} tone="warn">{n}</Notice>)}
      {error && <Notice tone="bad">{error instanceof ApiError ? error.message : "This board could not be opened."}</Notice>}
      {save.isError && <Notice tone="bad">{save.error instanceof ApiError ? save.error.message : "The board could not be saved."}</Notice>}
      {layout.length === 0 && !editing ? (
        <Empty icon={<LayoutGrid className="h-5 w-5" />} title="This board is empty"
          body={canEdit ? "Add a saved report or a note. You can also add any answer from Ask straight onto a board." : "Its owner hasn’t added anything yet."}>
          {canEdit && <button type="button" onClick={() => { startEditing(); setPanel("add"); }} className={btn("primary")}><Plus className="h-4 w-4" aria-hidden="true" />Add a tile</button>}
        </Empty>
      ) : layout.length === 0 && editing ? (
        <button type="button" onClick={() => setPanel("add")}
          className="flex h-48 w-full flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-ds-line text-sm font-medium text-ds-ink-2 hover:border-ds-act hover:text-ds-act">
          <Plus className="h-5 w-5" aria-hidden="true" />Add the first tile
        </button>
      ) : <BoardGrid tiles={layout} editing={editing} layout={look.layout} density={look.density} pages={editing ? pages : undefined}
            onChange={(next) => setDraft(mergePage(all, onPage, next).map(kept))} onPick={(tile, p) => setPicked({ tile, p })} />}
      </div>
      {drill && (
        <DrillView title={drill.tile.title ?? "Drilled"} said={drillTile?.drilled} columns={drillTile?.columns} rows={drillTile?.rows}
          chart={drillTile?.chart} map={drillTile?.map} matrix={drillTile?.matrix} choices={drillTile?.drill} loading={drilled.isFetching} error={drilled.error} depth={drill.steps.length} recordsOk={recordsOk}
          onDrill={(at, to, by) => setDrill({ ...drill, steps: [...drill.steps, { at, to, ...(by ? { by } : {}) }] })}
          onBack={() => setDrill(drill.steps.length > 1 ? { ...drill, steps: drill.steps.slice(0, -1) } : null)}
          onClose={() => setDrill(null)} />
      )}

      {panel === "add" && <AddTile orgId={orgId} onAdd={(t) => {
        const base = draft ?? (item.body?.tiles as Tile[]) ?? [];
        // a new tile goes on the page on screen, below everything on a free layout
        const bottom = Math.max(0, ...base.filter(onPage).map((x) => (x.pos ? x.pos.y + x.pos.h : 0)));
        setDraft([...base, { ...t, ...(onPageId ? { page: onPageId } : {}), ...(look.layout === "free" ? { pos: { x: 0, y: bottom, w: 6, h: 4 } } : {}) }]);
        setPanel(null);
      }} onClose={() => setPanel(null)} />}
      {panel === "share" && <ShareDialog orgId={orgId} itemId={item.id} kind="board" name={item.name} filterOptions={options.filter((o) => o.kind === "choice")}
        linksAllowed={!!overview?.me?.links_allowed} onClose={() => setPanel(null)} />}
      {whatIf && <WhatIfEditor look={look} overview={overview} onLook={setLookDraft} onClose={() => setWhatIf(false)} />}
      {panel === "export" && <ExportMenu orgId={orgId} itemId={item.id} name={item.name} filters={filters} period={period} params={slid} switches={picks}
        canSchedule={canEdit} onClose={() => setPanel(null)} />}
      {panel === "alert" && <AlertMe orgId={orgId} item={item} onClose={() => setPanel(null)} />}
      {panel === "embed" && <EmbedOnApp orgId={orgId} boardId={boardId} onClose={() => setPanel(null)} />}
      {panel === "versions" && <Versions orgId={orgId} itemId={item.id} canEdit={canEdit}
        onRestored={(saved) => { setName(saved.name); setPanel(null); }} onClose={() => setPanel(null)} />}
    </StudioPage>
  );
}

function AddTile({ orgId, onAdd, onClose }: { orgId: string; onAdd: (t: Tile) => void; onClose: () => void }) {
  const { data: reports } = useQuery({ queryKey: ["studio-items", orgId, "report"], queryFn: () => studio2.items(orgId, "report") });
  const id = () => `t${Date.now().toString(36)}`;
  return (
    <Dialog title="Add a tile" onClose={onClose} width="max-w-md">
      <button type="button" onClick={() => onAdd({ id: id(), kind: "text", title: "Note", text: "", w: 2, h: 1 })}
        className="flex w-full items-center gap-3 rounded-xl border border-ds-line p-3.5 text-left hover:border-ds-act">
        <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-ds-wash text-ds-ink-2"><StickyNote className="h-4 w-4" aria-hidden="true" /></span>
        <span><span className="block text-sm font-semibold text-ds-ink">A note</span><span className="block text-[13px] text-ds-ink-2">Words for whoever reads the board.</span></span>
      </button>
      <div className="space-y-2">
        <h3 className="text-sm font-semibold text-ds-ink">A saved report</h3>
        {!reports ? <Spinner /> : reports.length ? (
          <ul className="max-h-80 space-y-1 overflow-y-auto">
            {reports.map((r) => (
              <li key={r.id}>
                <button type="button" onClick={() => onAdd({ id: id(), kind: "report", report_id: r.id, title: r.name, w: 2, h: 1 })}
                  className="flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm text-ds-ink hover:bg-ds-wash">
                  <BarChart3 className="h-4 w-4 shrink-0 text-ds-act" aria-hidden="true" /><span className="truncate">{r.name}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : <p className="text-[13px] text-ds-ink-2">No saved reports yet. Ask a question and press Save as report, or add the answer straight from Ask.</p>}
      </div>
    </Dialog>
  );
}

export default function BoardPage({ params }: { params: Promise<{ orgId: string; boardId: string }> }) {
  const { orgId, boardId } = use(params);
  return <Suspense fallback={null}><Board orgId={orgId} boardId={boardId} /></Suspense>;
}
