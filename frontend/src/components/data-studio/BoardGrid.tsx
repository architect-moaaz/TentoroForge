"use client";
// A board's tiles on a grid that snaps to four columns; on a phone, one column
// in reading order. In edit mode tiles are dragged to reorder and resized in steps.

import { useState } from "react";
import { ChevronsUpDown, GripVertical, Trash2 } from "lucide-react";
import { AnswerChart, Sentence } from "@/components/data-studio/AnswerChart";
import type { Tile } from "@/lib/data-studio";

const SPAN: Record<number, string> = { 1: "lg:col-span-1", 2: "lg:col-span-2", 3: "lg:col-span-3", 4: "lg:col-span-4" };
const HEIGHT: Record<number, string> = { 1: "min-h-[200px]", 2: "min-h-[340px]", 3: "min-h-[480px]" };
const WIDTHS = [{ w: 1, label: "Quarter" }, { w: 2, label: "Half" }, { w: 3, label: "Three quarters" }, { w: 4, label: "Full width" }];

export function BoardGrid({ tiles, editing, onChange }: {
  tiles: Tile[]; editing?: boolean; onChange?: (tiles: Tile[]) => void;
}) {
  const [dragging, setDragging] = useState<number | null>(null);
  const [over, setOver] = useState<number | null>(null);
  const move = (from: number, to: number) => {
    if (!onChange || from === to) return;
    const next = [...tiles];
    const [t] = next.splice(from, 1);
    next.splice(to, 0, t);
    onChange(next);
  };
  const set = (i: number, patch: Partial<Tile>) => onChange?.(tiles.map((t, k) => (k === i ? { ...t, ...patch } : t)));
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-4">
      {tiles.map((t, i) => (
        <section key={t.id}
          draggable={!!editing}
          onDragStart={() => setDragging(i)}
          onDragEnd={() => { setDragging(null); setOver(null); }}
          onDragOver={(e) => { if (editing) { e.preventDefault(); setOver(i); } }}
          onDrop={() => { if (dragging !== null) move(dragging, i); setDragging(null); setOver(null); }}
          className={`${SPAN[t.w] ?? SPAN[2]} ${HEIGHT[t.h] ?? HEIGHT[1]} group flex min-w-0 flex-col gap-4 rounded-2xl bg-ds-paper p-5 transition-shadow
            ${editing ? "border-2 border-dashed" : "border"} ${dragging === i ? "border-ds-act opacity-50" : over === i && dragging !== null ? "border-ds-act ring-4 ring-ds-act/15" : "border-ds-line"}`}>
          <div className="flex items-start justify-between gap-2">
            <h3 className="flex min-w-0 flex-1 items-center gap-1.5 text-sm font-semibold text-ds-ink">
              {editing && <GripVertical className="h-4 w-4 shrink-0 cursor-grab text-ds-ink-3" aria-hidden="true" />}
              {editing ? (
                <input value={t.title ?? ""} aria-label="Tile title" onChange={(e) => set(i, { title: e.target.value })}
                  className="min-w-0 flex-1 rounded-md border border-ds-line bg-ds-paper px-2 py-1 text-sm font-semibold focus:border-ds-act focus:outline-none" />
              ) : <span className="truncate">{t.title}</span>}
            </h3>
            {editing && (
              <span className="flex shrink-0 items-center gap-1">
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
          ) : t.kind === "powerbi" ? (
            editing || !t.embed_url ? (
              <p className="text-sm text-ds-ink-2">A Power BI report. Power BI shows it to people who can see it there.</p>
            ) : (
              <>
                <iframe src={t.embed_url} title={t.title ?? "Power BI report"} className="min-h-0 w-full flex-1 rounded-lg border-0" allowFullScreen />
                {t.how && <p className="line-clamp-1 text-xs text-ds-ink-3" title={t.how}>{t.how}</p>}
              </>
            )
          ) : t.columns && t.rows ? (
            <>
              {t.chart !== "number" && t.chart !== "table" && t.w >= 2 && (
                <Sentence size="sm" answer={{ chart: t.chart ?? "table", columns: t.columns, rows: t.rows, query: t.query ?? {} }} />
              )}
              <div className="min-h-0 flex-1 overflow-auto"><AnswerChart compact chart={t.chart ?? "table"} columns={t.columns} rows={t.rows} /></div>
              {t.note && <p className="text-xs text-ds-warn">{t.note}</p>}
              {t.how && !editing && <p className="line-clamp-2 text-xs text-ds-ink-3" title={t.how}>{t.how}</p>}
            </>
          ) : <div className="flex-1 animate-pulse rounded-xl bg-ds-wash" aria-label="Working it out" />}
        </section>
      ))}
    </div>
  );
}
