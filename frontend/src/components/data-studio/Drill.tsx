"use client";
// A click on a bar, slice, block, dot, cell or row (plan 2026-12-22-data-studio-beyond.md part B): filter the whole
// board by it, drill down a level — the report's saved drill path, its own next grouping, a date's finer step, or any
// grouping the person picks — or see the records behind it. The engine works each drill out (`query.drill`), adding
// conditions only, so a drill never shows more than the tile did.

import { useEffect, useState } from "react";
import { ArrowLeft, Filter, ListTree, Rows3, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { canDrillDown, nextOnPath, show, type Column, type DrillAt, type DrillBy, type DrillChoices, type DrillStep, type MapData, type MatrixData } from "@/lib/data-studio";
import { AnswerChart } from "@/components/data-studio/AnswerChart";
import type { Picked } from "@/components/data-studio/charts";
import { btn, Busy, Dialog, Notice, pick as pickStyle } from "@/components/data-studio/kit";

/** The groups a click names, as a drill step takes them. */
export function atOf(p: Picked): DrillAt[] {
  return p.at ?? [{ field: p.column.key, value: p.value }];
}

const DATED = new Set(["date", "time"]);
const FINER_STEP: Record<string, true> = { year: true, quarter: true, month: true, week: true };

/** What a person can do with what they clicked: a bar under the board's filters. */
export function PickBar({ picked, columns, choices, onFilter, filterLabel = "Filter the board by it", onDrill, recordsOk, onClose, sticky = true }: {
  picked: Picked; columns: Column[]; choices?: DrillChoices; onFilter?: () => void; filterLabel?: string;
  onDrill: (to: DrillStep["to"], by?: DrillBy) => void;
  /** False where the rows are not the viewer's own (a board showing its owner's numbers, a link). */
  recordsOk: boolean; onClose: () => void; sticky?: boolean;
}) {
  const col = picked.column;
  const at = atOf(picked);
  const of = (f: string) => (f === col.key ? col : columns.find((c) => c.key === f));
  const next = col.role === "dimension" ? nextOnPath(choices?.path, at.map((a) => ({ field: a.field, bucket: of(a.field)?.bucket ?? null }))) : null;
  // one group, or a matrix cell (its row groups and its column): the engine's own next level, as backend _next_level
  const own = at.length === 1 ? canDrillDown(columns, col) : !!picked.deeper || (!!col.bucket && col.bucket in FINER_STEP && at[at.length - 1].field === col.key);
  const down = col.role === "dimension" && (own || !!picked.deeper || !!next);
  const clicked = new Set(at.map((a) => a.field));
  const by = col.role === "dimension" ? (choices?.by ?? []).filter((b) => !clicked.has(b.field)) : [];
  const named = col.kind === "range" ? `${col.label}: ${String(picked.value ?? "")}`
    : at.length > 1 ? at.map((a) => show(a.value ?? null, of(a.field)?.kind ?? "text")).join(" › ")
    : `${col.label}: ${show(picked.value ?? null, col.kind)}`;
  return (
    <div role="region" aria-label="What to do with what you clicked"
      className={`${sticky ? "sticky top-14 z-20" : ""} flex flex-wrap items-center gap-2 rounded-2xl border border-ds-act/30 bg-ds-act-soft px-4 py-2.5 shadow-sm`}>
      <span className="min-w-0 flex-[1_1_10rem] truncate text-sm font-semibold text-ds-ink" title={named}>{named}</span>
      {onFilter && <button type="button" onClick={onFilter} className={btn("primary", "sm")}><Filter className="h-3.5 w-3.5" aria-hidden="true" />{filterLabel}</button>}
      {down && (
        <button type="button" onClick={() => onDrill("down")} className={btn("secondary", "sm")}>
          <ListTree className="h-3.5 w-3.5" aria-hidden="true" />{next ? `Drill down to ${next.label.toLowerCase()}${next.bucket ? ` by ${next.bucket}` : ""}` : "Drill down"}
        </button>
      )}
      {by.length > 0 && (
        <select aria-label="Break it down by" value="" className={`${pickStyle} py-1 text-[13px]`}
          onChange={(e) => {
            const b = by.find((x) => x.field === e.target.value);
            if (b) onDrill("down", DATED.has(b.kind) ? { field: b.field, bucket: "month" } : { field: b.field });
          }}>
          <option value="">Break it down by…</option>
          {by.map((b) => <option key={b.field} value={b.field}>{DATED.has(b.kind) ? `${b.label} (by month)` : b.label}</option>)}
        </select>
      )}
      {col.role === "dimension" && (recordsOk
        ? <button type="button" onClick={() => onDrill("records")} className={btn("secondary", "sm")}><Rows3 className="h-3.5 w-3.5" aria-hidden="true" />See the records</button>
        : <span className="text-xs text-ds-ink-2">These are the owner’s numbers, so the records behind them aren’t shown.</span>)}
      <button type="button" aria-label="Close" onClick={onClose} className="rounded-md p-1 text-ds-ink-3 hover:text-ds-ink"><X className="h-4 w-4" aria-hidden="true" /></button>
    </div>
  );
}

/** A drilled tile: its words, its answer, and a way back up. A click inside it offers the same choices again. */
export function DrillView({ title, said, columns, rows, chart, map, matrix, choices, loading, error, depth, recordsOk, onDrill, onBack, onClose }: {
  title: string; said?: string; columns?: Column[]; rows?: unknown[][]; chart?: string; map?: MapData; matrix?: MatrixData;
  choices?: DrillChoices; loading: boolean; error: unknown;
  depth: number; recordsOk: boolean; onDrill: (at: DrillStep["at"], to: DrillStep["to"], by?: DrillBy) => void; onBack: () => void; onClose: () => void;
}) {
  const [picked, setPicked] = useState<Picked | null>(null);
  useEffect(() => { setPicked(null); }, [depth]);
  const list = columns?.every((c) => c.role === "column");
  return (
    <Dialog title={title} onClose={onClose} width="max-w-4xl"
      footer={<div className="flex w-full items-center justify-between gap-2">
        <button type="button" onClick={onBack} className={btn("secondary", "sm")}><ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />{depth > 1 ? "Back up a level" : "Back to the board"}</button>
        <button type="button" onClick={onClose} className={btn("secondary", "sm")}>Close</button>
      </div>}>
      {said && <p className="text-sm text-ds-ink-2">{said}</p>}
      {error ? <Notice tone="warn">{error instanceof ApiError || error instanceof Error ? error.message : "That can’t be drilled into."}</Notice>
        : loading || !columns || !rows ? <div className="flex h-40 items-center justify-center text-sm text-ds-ink-2"><Busy on />&nbsp;Drilling…</div>
        : (
          <div className="max-h-[65vh] space-y-3 overflow-auto">
            {picked && (
              <PickBar picked={picked} columns={columns} choices={choices} recordsOk={recordsOk} sticky={false} onClose={() => setPicked(null)}
                onDrill={(to, by) => { onDrill(atOf(picked), to, by); setPicked(null); }} />
            )}
            <AnswerChart chart={chart ?? "table"} columns={columns} rows={rows} map={map} matrix={matrix}
              onPick={list ? undefined : (p) => { if (p.column.role === "dimension") setPicked(p); }} />
            {!list && <p className="text-xs text-ds-ink-3">Click a bar or a group to go deeper{recordsOk ? ", down to the records" : ""}.</p>}
          </div>
        )}
    </Dialog>
  );
}
