"use client";
// A board's tiles. Two layouts (plan 2026-12-22-data-studio-beyond.md part E):
// - flow: a grid that snaps to four columns, tiles in reading order, resized in steps (as boards always were);
// - free: a 12-column grid, each tile at its own place and size, dragged to move and pulled at its corner to resize
//   (arrow keys move it, shift and arrows resize it), never on top of another.
// On a phone both read as one column in reading order (left to right, top to bottom), and a tile can be hidden there.

import { useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent } from "react";
import { ChevronsUpDown, GripVertical, Smartphone, Trash2 } from "lucide-react";
import { AnswerChart, Insights, Sentence } from "@/components/data-studio/AnswerChart";
import type { Picked } from "@/components/data-studio/charts";
import { settle, type BoardPage, type Tile, type TilePos } from "@/lib/data-studio";

const SPAN: Record<number, string> = { 1: "lg:col-span-1", 2: "lg:col-span-2", 3: "lg:col-span-3", 4: "lg:col-span-4" };
const HEIGHT: Record<number, string> = { 1: "min-h-[200px]", 2: "min-h-[340px]", 3: "min-h-[480px]" };
const WIDTHS = [{ w: 1, label: "Quarter" }, { w: 2, label: "Half" }, { w: 3, label: "Three quarters" }, { w: 4, label: "Full width" }];
const ROW = 72;          // a free layout's row, in pixels
const GAP = 16;

type Props = {
  tiles: Tile[]; editing?: boolean; onChange?: (tiles: Tile[]) => void;
  /** A bar, slice, block, dot or row of a tile was clicked: filter the board by it, or drill. */
  onPick?: (tile: Tile, p: Picked) => void;
  layout?: "flow" | "free"; density?: "comfortable" | "compact";
  /** The board's pages: in edit mode a tile can be moved to another; with `sections`, each page's tiles under its name. */
  pages?: BoardPage[]; sections?: boolean;
};

export function BoardGrid(props: Props) {
  const { tiles, pages, sections } = props;
  if (sections && pages && pages.length > 1) {
    // a link or an app page shows every page, one after the other, each under its name
    return (
      <div className="space-y-8">
        {pages.map((pg) => {
          const mine = tiles.filter((t) => (t.page ?? pages[0].id) === pg.id);
          return mine.length ? (
            <section key={pg.id} aria-label={pg.name} className="space-y-3">
              <h2 className="text-base font-semibold text-ds-ink">{pg.name}</h2>
              <Grid {...props} tiles={mine} />
            </section>
          ) : null;
        })}
      </div>
    );
  }
  return <Grid {...props} />;
}

function Grid({ tiles, editing, onChange, onPick, layout = "flow", density = "comfortable", pages }: Props) {
  const [dragging, setDragging] = useState<number | null>(null);
  const [over, setOver] = useState<number | null>(null);
  const [moving, setMoving] = useState<{ id: string; pos: TilePos } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const free = layout === "free";
  const set = (i: number, patch: Partial<Tile>) => onChange?.(tiles.map((t, k) => (k === i ? { ...t, ...patch } : t)));
  const move = (from: number, to: number) => {
    if (!onChange || from === to) return;
    const next = [...tiles];
    const [t] = next.splice(from, 1);
    next.splice(to, 0, t);
    onChange(next);
  };
  const place = (id: string, pos: TilePos) => onChange?.(settle(tiles.map((t) => (t.id === id ? { ...t, pos } : t)), id));

  /** Drag a tile (or its corner) on the free grid: the cells moved follow the pointer; it lands when let go. */
  const drag = (e: ReactPointerEvent, t: Tile, how: "move" | "size") => {
    if (!editing || !free || !t.pos || !box.current) return;
    e.preventDefault();
    const cell = (box.current.clientWidth - GAP * 11) / 12 + GAP;
    const start = { x: e.clientX, y: e.clientY, pos: t.pos };
    let last = t.pos;
    const step = (ev: PointerEvent) => {
      const dx = Math.round((ev.clientX - start.x) / cell), dy = Math.round((ev.clientY - start.y) / (ROW + GAP));
      const p = start.pos;
      last = how === "move" ? { ...p, x: Math.max(0, Math.min(12 - p.w, p.x + dx)), y: Math.max(0, p.y + dy) }
        : { ...p, w: Math.max(2, Math.min(12 - p.x, p.w + dx)), h: Math.max(2, Math.min(12, p.h + dy)) };
      setMoving({ id: t.id, pos: last });
    };
    const done = () => {
      window.removeEventListener("pointermove", step);
      window.removeEventListener("pointerup", done);
      setMoving(null);
      place(t.id, last);
    };
    window.addEventListener("pointermove", step);
    window.addEventListener("pointerup", done);
  };
  const keys = (e: React.KeyboardEvent, t: Tile) => {
    if (!editing || !free || !t.pos) return;
    const d = ({ ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<string, number[]>)[e.key];
    if (!d) return;
    e.preventDefault();
    const p = t.pos;
    place(t.id, e.shiftKey ? { ...p, w: Math.max(2, Math.min(12 - p.x, p.w + d[0])), h: Math.max(2, Math.min(12, p.h + d[1])) }
      : { ...p, x: Math.max(0, Math.min(12 - p.w, p.x + d[0])), y: Math.max(0, p.y + d[1]) });
  };

  // a phone reads tiles left to right, top to bottom
  const reading = free ? [...tiles].sort((a, b) => ((a.pos?.y ?? 0) - (b.pos?.y ?? 0)) || ((a.pos?.x ?? 0) - (b.pos?.x ?? 0))) : tiles;
  return (
    <div ref={box} className={`grid grid-cols-1 ${density === "compact" ? "gap-2.5" : "gap-4"} ${free ? "lg:grid-cols-12" : "lg:grid-cols-4"}`}
      style={free ? { gridAutoRows: `minmax(${ROW}px, auto)` } : undefined}>
      {tiles.map((t, i) => {
        const pos = moving?.id === t.id ? moving.pos : t.pos;
        const style = (free && pos
          ? { "--gc": `${pos.x + 1} / span ${pos.w}`, "--gr": `${pos.y + 1} / span ${pos.h}`, "--mh": `${Math.min(pos.h, 6) * ROW}px`, order: reading.indexOf(t) }
          : { order: reading.indexOf(t) }) as CSSProperties;
        return (
          <section key={t.id} style={style}
            draggable={!!editing && !free}
            onDragStart={() => setDragging(i)}
            onDragEnd={() => { setDragging(null); setOver(null); }}
            onDragOver={(e) => { if (editing && !free) { e.preventDefault(); setOver(i); } }}
            onDrop={() => { if (dragging !== null) move(dragging, i); setDragging(null); setOver(null); }}
            className={`${free ? "min-h-[var(--mh)] lg:min-h-0 lg:[grid-column:var(--gc)] lg:[grid-row:var(--gr)]" : `${SPAN[t.w] ?? SPAN[2]} ${HEIGHT[t.h] ?? HEIGHT[1]}`}
              ${t.phone === false ? "hidden lg:flex" : "flex"} group relative min-w-0 flex-col ${density === "compact" ? "gap-2.5 p-3.5" : "gap-4 p-5"} rounded-2xl bg-ds-paper transition-shadow
              ${editing ? "border-2 border-dashed" : "border"} ${dragging === i || moving?.id === t.id ? "border-ds-act opacity-80 shadow-lg" : over === i && dragging !== null ? "border-ds-act ring-4 ring-ds-act/15" : "border-ds-line"}`}>
            <div className="flex items-start justify-between gap-2">
              <h3 className="flex min-w-0 flex-1 items-center gap-1.5 text-sm font-semibold text-ds-ink">
                {editing && (
                  <span role={free ? "button" : undefined} tabIndex={free ? 0 : undefined}
                    aria-label={free ? "Move this tile (arrow keys move it, shift and arrows resize it)" : undefined}
                    onPointerDown={(e) => drag(e, t, "move")} onKeyDown={(e) => keys(e, t)}
                    className={`shrink-0 rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-ds-act ${free ? "cursor-move touch-none" : "cursor-grab"}`}>
                    <GripVertical className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />
                  </span>
                )}
                {editing ? (
                  <input value={t.title ?? ""} aria-label="Tile title" onChange={(e) => set(i, { title: e.target.value })}
                    className="min-w-0 flex-1 rounded-md border border-ds-line bg-ds-paper px-2 py-1 text-sm font-semibold focus:border-ds-act focus:outline-none" />
                ) : <span className="truncate">{t.title}</span>}
              </h3>
              {editing && (
                <span className="flex shrink-0 flex-wrap items-center justify-end gap-1">
                  {pages && pages.length > 1 && (
                    <select aria-label="Page" value={t.page ?? pages[0].id} onChange={(e) => set(i, { page: e.target.value })}
                      className="h-7 rounded-md border border-ds-line bg-ds-paper px-1.5 text-xs text-ds-ink-2">
                      {pages.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                    </select>
                  )}
                  <button type="button" aria-pressed={t.phone === false} title={t.phone === false ? "Hidden on phones" : "Shown on phones"}
                    aria-label={t.phone === false ? "Show this tile on phones" : "Hide this tile on phones"}
                    onClick={() => set(i, { phone: t.phone === false ? undefined : false })}
                    className={`rounded-md p-1 ring-1 ring-inset ring-ds-line ${t.phone === false ? "bg-ds-wash text-ds-ink-3 opacity-60" : "text-ds-ink-2 hover:text-ds-ink"}`}>
                    <Smartphone className="h-4 w-4" aria-hidden="true" />
                  </button>
                  {!free && (<>
                    <span role="group" aria-label="Width" className="flex rounded-md bg-ds-wash p-0.5 ring-1 ring-inset ring-ds-line">
                      {WIDTHS.map(({ w, label }) => (
                        <button key={w} type="button" aria-label={label} title={label} aria-pressed={t.w === w} onClick={() => set(i, { w })}
                          className={`flex h-6 w-7 items-center justify-center rounded ${t.w === w ? "bg-ds-act text-white" : "text-ds-ink-3 hover:text-ds-ink"}`}>
                          <span aria-hidden="true" className="flex h-2 w-4 gap-px">
                            {[1, 2, 3, 4].map((k) => <span key={k} className={`flex-1 rounded-[1px] ${k <= w ? "bg-current" : "bg-current opacity-25"}`} />)}
                          </span>
                        </button>
                      ))}
                    </span>
                    <button type="button" aria-label={t.h >= 3 ? "Make it short again" : "Make it taller"} title="Height" onClick={() => set(i, { h: t.h >= 3 ? 1 : t.h + 1 })}
                      className="rounded-md p-1 text-ds-ink-2 ring-1 ring-inset ring-ds-line hover:text-ds-ink"><ChevronsUpDown className="h-4 w-4" /></button>
                  </>)}
                  <button type="button" aria-label="Remove this tile" onClick={() => onChange?.(tiles.filter((_, k) => k !== i))}
                    className="rounded-md p-1 text-ds-ink-3 hover:bg-ds-bad-soft hover:text-ds-bad"><Trash2 className="h-4 w-4" /></button>
                </span>
              )}
            </div>
            {t.kind === "text" ? (
              editing ? (
                <textarea value={t.text ?? ""} aria-label="Note" placeholder="Write a note for whoever reads this board" onChange={(e) => set(i, { text: e.target.value })}
                  className="min-h-[90px] flex-1 rounded-lg border border-ds-line bg-ds-paper p-3 text-sm text-ds-ink focus:border-ds-act focus:outline-none" />
              ) : <p className="whitespace-pre-wrap text-[15px] leading-relaxed text-ds-ink-2">{t.text}</p>
            ) : t.error ? (
              <p className="rounded-lg bg-ds-warn-soft px-3 py-2 text-sm text-ds-warn">{t.error}</p>
            ) : t.columns && t.rows ? (
              <>
                {t.chart !== "number" && t.chart !== "table" && t.chart !== "kpi" && (free ? (pos?.w ?? 6) >= 5 : t.w >= 2) && (
                  <Sentence size="sm" answer={{ chart: t.chart ?? "table", columns: t.columns, rows: t.rows, query: t.query ?? {} }} />
                )}
                <div className="min-h-0 flex-1 overflow-auto">
                  <AnswerChart compact chart={t.chart ?? "table"} columns={t.columns} rows={t.rows} rules={t.rules}
                    onPick={!editing && onPick ? (p) => onPick(t, p) : undefined} analysis={t.analysis} trend={!!t.analyse?.trend} map={t.map} matrix={t.matrix} visual={t.visual} />
                  <Insights analysis={t.analysis} compact />
                </div>
                {t.note && <p className="text-xs text-ds-warn">{t.note}</p>}
                {t.how && !editing && density !== "compact" && <p className="line-clamp-2 text-xs text-ds-ink-3" title={t.how}>{t.how}</p>}
              </>
            ) : <div className="flex-1 animate-pulse rounded-xl bg-ds-wash" aria-label="Working it out" />}
            {editing && free && (
              <span aria-hidden="true" onPointerDown={(e) => drag(e, t, "size")}
                className="absolute bottom-1 right-1 hidden h-4 w-4 cursor-se-resize touch-none rounded-sm border-b-2 border-r-2 border-ds-ink-3 lg:block" />
            )}
          </section>
        );
      })}
    </div>
  );
}
