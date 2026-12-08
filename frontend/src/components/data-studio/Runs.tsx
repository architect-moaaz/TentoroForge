"use client";
// Runs of a source or feed, in words; their "Needs a look" rows; and Undo for a feed's run.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "@/lib/api";
import { studio2 } from "@/lib/data-studio";

export function Runs({ orgId, itemId, canUndo }: { orgId: string; itemId: string; canUndo: boolean }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["studio-runs", orgId, itemId], queryFn: () => studio2.runs(orgId, itemId) });
  const [openRun, setOpenRun] = useState<string | null>(null);
  const { data: aside } = useQuery({ queryKey: ["studio-aside", orgId, openRun], queryFn: () => studio2.setAside(orgId, openRun!), enabled: !!openRun });
  const undo = useMutation({
    mutationFn: (runId: string) => studio2.undo(orgId, runId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-runs", orgId, itemId] }),
  });
  if (!data?.length) return null;
  return (
    <section className="space-y-2 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
      <h2 className="text-base font-semibold">Runs</h2>
      {undo.data && <p className="text-sm text-emerald-800">{undo.data.message}</p>}
      {undo.isError && <p className="text-sm text-red-700">{undo.error instanceof ApiError ? undo.error.message : "Could not undo."}</p>}
      <ul className="divide-y divide-slate-100 text-sm dark:divide-slate-800">
        {data.map((r) => (
          <li key={r.id} className="space-y-1 py-2">
            <div className="flex flex-wrap items-center gap-3">
              <span className="w-36 shrink-0 text-xs text-slate-500">{r.started_at ? new Date(r.started_at).toLocaleString() : ""}</span>
              <span className="min-w-[200px] flex-1">
                {r.dry_run ? <b className="mr-1">Tried:</b> : r.kind === "feed" && r.side && r.side !== "store" ? <b className="mr-1 capitalize">{r.side}:</b> : null}
                {r.message}{r.undone ? " — undone" : ""}
              </span>
              {r.rows_set_aside > 0 && <button type="button" onClick={() => setOpenRun(openRun === r.id ? null : r.id)} className="text-xs font-medium text-amber-800 underline">{r.rows_set_aside} need a look</button>}
              {canUndo && !r.dry_run && r.kind === "feed" && r.status === "done" && !r.undone && (r.rows_new + r.rows_changed + r.rows_removed) > 0 && (
                <button type="button" onClick={() => { if (confirm("Put back what this run changed?")) undo.mutate(r.id); }} className="rounded-md border border-slate-300 px-2 py-1 text-xs dark:border-slate-700">Undo this run</button>
              )}
            </div>
            {openRun === r.id && (
              <ul className="ml-36 space-y-1 rounded-md bg-amber-50 p-2 text-xs text-amber-950">
                {(aside ?? []).map((a) => <li key={a.id}><b>{a.reason}</b> <span className="text-amber-800">{JSON.stringify(a.row).slice(0, 200)}</span></li>)}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
