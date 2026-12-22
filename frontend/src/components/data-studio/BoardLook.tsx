"use client";
// A board's pages, look and saved views (plan 2026-12-22-data-studio-beyond.md part E).
// - Pages: tabs over the tiles, one page answered at a time; in edit mode added, renamed and taken away.
// - Look: the layout (flow or free), a theme (accent and series colours) and how close tiles sit.
// - Views: a filter, period and page kept under a name: your own (kept in this browser), or, for those who can change
//   the board, everyone's.

import { useEffect, useState } from "react";
import { Bookmark, Plus, Trash2, X } from "lucide-react";
import { THEMES, toFree, type BoardFilter, type BoardLook, type BoardPage, type BoardView, type ThemeId, type Tile } from "@/lib/data-studio";

export function themeStyle(theme?: ThemeId): React.CSSProperties {
  return (THEMES[theme ?? "studio"]?.vars ?? {}) as React.CSSProperties;
}

export function PageTabs({ pages, current, onPick, editing, onPages }: {
  pages: BoardPage[]; current: string; onPick: (id: string) => void; editing?: boolean; onPages?: (p: BoardPage[]) => void;
}) {
  if (!editing && pages.length < 2) return null;
  const add = () => {
    const id = `p${Date.now().toString(36)}`;
    onPages?.([...(pages.length ? pages : [{ id: "p1", name: "Page 1" }]), { id, name: `Page ${pages.length + (pages.length ? 1 : 2)}` }]);
    onPick(id);
  };
  return (
    <div role="tablist" aria-label="Pages" className="flex flex-wrap items-center gap-1 border-b border-ds-line">
      {pages.map((p) => (
        <span key={p.id} className={`-mb-px flex items-center border-b-2 ${current === p.id ? "border-ds-act" : "border-transparent"}`}>
          {editing && current === p.id ? (
            <input aria-label="Page name" value={p.name} onChange={(e) => onPages?.(pages.map((x) => (x.id === p.id ? { ...x, name: e.target.value } : x)))}
              className="w-32 rounded-md border border-ds-line bg-ds-paper px-2 py-1 text-sm font-semibold text-ds-ink focus:outline-none focus-visible:ring-2 focus-visible:ring-ds-act" />
          ) : (
            <button type="button" role="tab" aria-selected={current === p.id} onClick={() => onPick(p.id)}
              className={`px-3 py-2 text-sm font-semibold ${current === p.id ? "text-ds-ink" : "text-ds-ink-2 hover:text-ds-ink"}`}>{p.name}</button>
          )}
          {editing && pages.length > 1 && current === p.id && (
            <button type="button" aria-label={`Take away the page ${p.name}; its tiles go to the first page`}
              onClick={() => { const rest = pages.filter((x) => x.id !== p.id); onPages?.(rest); onPick(rest[0].id); }}
              className="ml-1 rounded p-1 text-ds-ink-3 hover:text-ds-bad"><X className="h-3.5 w-3.5" aria-hidden="true" /></button>
          )}
        </span>
      ))}
      {editing && (
        <button type="button" onClick={add} className="ml-1 inline-flex items-center gap-1 px-2 py-2 text-[13px] font-medium text-ds-act hover:underline">
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />Add a page
        </button>
      )}
    </div>
  );
}

/** The edit bar's look controls. Moving to the free layout places the tiles in the order they read. */
export function LookControls({ look, tiles, onLook, onTiles }: {
  look: BoardLook; tiles: Tile[]; onLook: (l: BoardLook) => void; onTiles: (t: Tile[]) => void;
}) {
  const sel = "h-9 rounded-lg bg-white/10 px-2 text-sm font-semibold text-ds-paper focus:outline-none focus-visible:ring-2 focus-visible:ring-white";
  return (
    <span className="flex flex-wrap items-center gap-2 text-sm">
      <label className="flex items-center gap-1.5">Layout
        <select aria-label="Layout" value={look.layout ?? "flow"} className={sel} onChange={(e) => {
          const layout = e.target.value as "flow" | "free";
          if (layout === "free" && tiles.some((t) => !t.pos)) onTiles(toFree(tiles));
          onLook({ ...look, layout });
        }}>
          <option value="flow">In order</option><option value="free">Free</option>
        </select>
      </label>
      <label className="flex items-center gap-1.5">Look
        <select aria-label="Look" value={look.theme ?? "studio"} className={sel} onChange={(e) => onLook({ ...look, theme: e.target.value as ThemeId })}>
          {Object.entries(THEMES).map(([id, t]) => <option key={id} value={id}>{t.name}</option>)}
        </select>
      </label>
      <label className="flex items-center gap-1.5">Spacing
        <select aria-label="Spacing" value={look.density ?? "comfortable"} className={sel} onChange={(e) => onLook({ ...look, density: e.target.value as BoardLook["density"] })}>
          <option value="comfortable">Roomy</option><option value="compact">Close</option>
        </select>
      </label>
    </span>
  );
}

const mineKey = (boardId: string) => `ds-views-${boardId}`;

/** Named views: one click back to a filter, period and page. */
export function Views({ boardId, shared, canShare, now, onApply, onShare }: {
  boardId: string; shared: BoardView[]; canShare: boolean;
  now: { filters: BoardFilter[]; period: string | null; page: string | null };
  onApply: (v: BoardView) => void; onShare: (views: BoardView[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [mine, setMine] = useState<BoardView[]>([]);
  const [name, setName] = useState("");
  const [forAll, setForAll] = useState(false);
  useEffect(() => {
    try { setMine(JSON.parse(localStorage.getItem(mineKey(boardId)) ?? "[]")); } catch { setMine([]); }
  }, [boardId]);
  const keepMine = (v: BoardView[]) => { setMine(v); localStorage.setItem(mineKey(boardId), JSON.stringify(v.slice(0, 20))); };
  const save = () => {
    const v: BoardView = { id: `v${Date.now().toString(36)}`, name: name.trim(), ...now };
    if (!v.name) return;
    if (forAll && canShare) onShare([...shared, v]); else keepMine([...mine, v]);
    setName(""); setForAll(false);
  };
  const row = (v: BoardView, remove: () => void) => (
    <li key={v.id} className="flex items-center gap-1">
      <button type="button" onClick={() => { onApply(v); setOpen(false); }} className="min-w-0 flex-1 truncate rounded-md px-2 py-1.5 text-left text-sm text-ds-ink hover:bg-ds-wash">{v.name}</button>
      <button type="button" aria-label={`Forget the view ${v.name}`} onClick={remove} className="rounded p-1 text-ds-ink-3 hover:text-ds-bad"><Trash2 className="h-3.5 w-3.5" aria-hidden="true" /></button>
    </li>
  );
  return (
    <span className="relative">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        className="inline-flex items-center gap-1.5 rounded-full py-1.5 pl-3 pr-3 text-[13px] font-medium text-ds-ink-2 ring-1 ring-inset ring-ds-line hover:text-ds-ink">
        <Bookmark className="h-3.5 w-3.5" aria-hidden="true" />Views{shared.length + mine.length ? ` (${shared.length + mine.length})` : ""}
      </button>
      {open && (
        <div className="absolute left-0 top-10 z-30 w-72 space-y-3 rounded-xl border border-ds-line bg-ds-paper p-3 shadow-lg">
          {shared.length > 0 && <div><h4 className="px-2 text-xs font-semibold text-ds-ink-3">For everyone</h4>
            <ul>{shared.map((v) => row(v, () => canShare && onShare(shared.filter((x) => x.id !== v.id))))}</ul></div>}
          {mine.length > 0 && <div><h4 className="px-2 text-xs font-semibold text-ds-ink-3">Yours</h4>
            <ul>{mine.map((v) => row(v, () => keepMine(mine.filter((x) => x.id !== v.id))))}</ul></div>}
          <form className="space-y-2 border-t border-ds-line pt-3" onSubmit={(e) => { e.preventDefault(); save(); }}>
            <label className="block text-xs font-semibold text-ds-ink-2" htmlFor="view-name">Keep what’s on screen now as</label>
            <input id="view-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Riyadh this quarter" maxLength={60}
              className="h-9 w-full rounded-lg border border-ds-line bg-ds-paper px-2.5 text-sm text-ds-ink focus:outline-none focus-visible:ring-2 focus-visible:ring-ds-act" />
            {canShare && <label className="flex items-center gap-2 text-[13px] text-ds-ink-2"><input type="checkbox" checked={forAll} onChange={(e) => setForAll(e.target.checked)} className="accent-[var(--ds-act)]" />For everyone who opens this board</label>}
            <button type="submit" disabled={!name.trim()} className="h-8 rounded-lg bg-ds-act px-3 text-[13px] font-semibold text-white disabled:opacity-50">Keep this view</button>
          </form>
        </div>
      )}
    </span>
  );
}
