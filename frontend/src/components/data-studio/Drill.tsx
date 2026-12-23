"use client";
// A click on a bar, slice, block, dot or row (plan 2026-12-22-data-studio-beyond.md part B): filter the whole board
// by it, drill down a level, or see the records behind it. The engine works each drill out (`query.drill`), adding
// conditions only, so a drill never shows more than the tile did.

import { ArrowLeft, Filter, ListTree, Rows3, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { canDrillDown, show, type Column, type DrillStep } from "@/lib/data-studio";
import { AnswerChart } from "@/components/data-studio/AnswerChart";
import type { Picked } from "@/components/data-studio/charts";
import { btn, Busy, Dialog, Notice } from "@/components/data-studio/kit";

/** What a person can do with what they clicked: a bar under the board's filters. */
export function PickBar({ picked, columns, onFilter, filterLabel = "Filter the board by it", onDrill, recordsOk, onClose }: {
  picked: Picked; columns: Column[]; onFilter?: () => void; filterLabel?: string; onDrill: (to: DrillStep["to"]) => void;
  /** False where the rows are not the viewer's own (a board showing its owner's numbers, a link). */
  recordsOk: boolean; onClose: () => void;
}) {
  const down = canDrillDown(columns, picked.column);
  const named = `${picked.column.label}: ${show(picked.value ?? null, picked.column.kind)}`;
  return (
    <div role="region" aria-label="What to do with what you clicked"
      className="sticky top-14 z-20 flex flex-wrap items-center gap-2 rounded-2xl border border-ds-act/30 bg-ds-act-soft px-4 py-2.5 shadow-sm">
      <span className="min-w-0 flex-1 truncate text-sm font-semibold text-ds-ink">{named}</span>
      {onFilter && <button type="button" onClick={onFilter} className={btn("primary", "sm")}><Filter className="h-3.5 w-3.5" aria-hidden="true" />{filterLabel}</button>}
      {down && <button type="button" onClick={() => onDrill("down")} className={btn("secondary", "sm")}><ListTree className="h-3.5 w-3.5" aria-hidden="true" />Drill down</button>}
      {picked.column.role === "dimension" && (recordsOk
        ? <button type="button" onClick={() => onDrill("records")} className={btn("secondary", "sm")}><Rows3 className="h-3.5 w-3.5" aria-hidden="true" />See the records</button>
        : <span className="text-xs text-ds-ink-2">These are the owner’s numbers, so the records behind them aren’t shown.</span>)}
      <button type="button" aria-label="Close" onClick={onClose} className="rounded-md p-1 text-ds-ink-3 hover:text-ds-ink"><X className="h-4 w-4" aria-hidden="true" /></button>
    </div>
  );
}

/** A drilled tile: its words, its answer, and a way back up. Clicking inside it drills again. */
export function DrillView({ title, said, columns, rows, chart, loading, error, depth, recordsOk, onDrill, onBack, onClose }: {
  title: string; said?: string; columns?: Column[]; rows?: unknown[][]; chart?: string; loading: boolean; error: unknown;
  depth: number; recordsOk: boolean; onDrill: (at: DrillStep["at"], to: DrillStep["to"]) => void; onBack: () => void; onClose: () => void;
}) {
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
          <div className="max-h-[65vh] overflow-auto">
            <AnswerChart chart={chart ?? "table"} columns={columns} rows={rows}
              onPick={list ? undefined : (p) => {
                if (p.column.role !== "dimension") return;
                const to = canDrillDown(columns, p.column) ? "down" : recordsOk ? "records" : null;
                if (to) onDrill([{ field: p.column.key, value: p.value }], to);
              }} />
            {!list && <p className="pt-3 text-xs text-ds-ink-3">Click a bar or a group to go deeper{recordsOk ? ", down to the records" : ""}.</p>}
          </div>
        )}
    </Dialog>
  );
}
