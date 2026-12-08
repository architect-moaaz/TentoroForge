"use client";
// A board's tiles on a grid that snaps to four columns; on a phone, one column
// in reading order. In edit mode tiles are dragged to reorder and resized in steps.

import { useState } from "react";
import { GripVertical, Trash2 } from "lucide-react";
import { AnswerChart } from "@/components/data-studio/AnswerChart";
import type { Tile } from "@/lib/data-studio";

const SPAN: Record<number, string> = { 1: "lg:col-span-1", 2: "lg:col-span-2", 3: "lg:col-span-3", 4: "lg:col-span-4" };
const HEIGHT: Record<number, string> = { 1: "min-h-[180px]", 2: "min-h-[320px]", 3: "min-h-[460px]" };

export function BoardGrid({ tiles, editing, onChange }: {
  tiles: Tile[]; editing?: boolean; onChange?: (tiles: Tile[]) => void;
}) {
  const [dragging, setDragging] = useState<number | null>(null);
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
          onDragOver={(e) => { if (editing) e.preventDefault(); }}
          onDrop={() => { if (dragging !== null) move(dragging, i); setDragging(null); }}
          className={`${SPAN[t.w] ?? SPAN[2]} ${HEIGHT[t.h] ?? HEIGHT[1]} flex min-w-0 flex-col gap-3 rounded-xl border bg-white p-4 dark:bg-slate-900 ${dragging === i ? "border-blue-500 opacity-60" : "border-slate-200 dark:border-slate-800"}`}>
          <div className="flex items-start justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-sm font-semibold text-slate-900 dark:text-white">
              {editing && <GripVertical className="h-4 w-4 cursor-grab text-slate-400" aria-hidden="true" />}
              {editing ? (
                <input value={t.title ?? ""} aria-label="Tile title" onChange={(e) => set(i, { title: e.target.value })}
                  className="min-w-0 rounded border border-transparent bg-transparent px-1 hover:border-slate-200 focus:border-blue-400" />
              ) : t.title}
            </h3>
            {editing && (
              <span className="flex shrink-0 items-center gap-1">
                {[1, 2, 3, 4].map((w) => (
                  <button key={w} type="button" aria-label={`Width ${w} of 4`} onClick={() => set(i, { w })}
                    className={`h-6 w-6 rounded text-xs ${t.w === w ? "bg-blue-600 text-white" : "bg-slate-100 text-slate-600 dark:bg-slate-800"}`}>{w}</button>
                ))}
                <button type="button" aria-label={t.h > 1 ? "Shorter" : "Taller"} onClick={() => set(i, { h: t.h >= 3 ? 1 : t.h + 1 })}
                  className="h-6 rounded bg-slate-100 px-1.5 text-xs text-slate-600 dark:bg-slate-800">↕</button>
                <button type="button" aria-label="Remove tile" onClick={() => onChange?.(tiles.filter((_, k) => k !== i))}
                  className="rounded p-1 text-slate-500 hover:bg-red-50 hover:text-red-700"><Trash2 className="h-3.5 w-3.5" /></button>
              </span>
            )}
          </div>
          {t.kind === "text" ? (
            editing ? (
              <textarea value={t.text ?? ""} aria-label="Text" onChange={(e) => set(i, { text: e.target.value })}
                className="min-h-[80px] flex-1 rounded-md border border-slate-200 p-2 text-sm dark:border-slate-700 dark:bg-slate-950" />
            ) : <p className="whitespace-pre-wrap text-sm text-slate-700 dark:text-slate-300">{t.text}</p>
          ) : t.error ? (
            <p className="text-sm text-amber-800 dark:text-amber-300">{t.error}</p>
          ) : t.columns && t.rows ? (
            <>
              <div className="min-h-0 flex-1 overflow-auto"><AnswerChart chart={t.chart ?? "table"} columns={t.columns} rows={t.rows} /></div>
              {t.note && <p className="text-xs text-amber-800 dark:text-amber-300">{t.note}</p>}
              {t.how && <p className="text-xs text-slate-500">{t.how}</p>}
            </>
          ) : <p className="text-sm text-slate-500">Working it out…</p>}
        </section>
      ))}
    </div>
  );
}
