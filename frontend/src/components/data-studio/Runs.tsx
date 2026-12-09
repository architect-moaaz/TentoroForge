"use client";
// Runs of a source or feed, in words; their "Needs a look" rows; and Undo for a feed's run.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleAlert, FlaskConical, RotateCcw, XCircle } from "lucide-react";
import { ApiError } from "@/lib/api";
import { ago, studio2, type RunRow } from "@/lib/data-studio";
import { Badge, btn, Busy, Notice, Panel } from "@/components/data-studio/kit";

function Mark({ r }: { r: RunRow }) {
  if (r.dry_run) return <FlaskConical className="h-4 w-4 text-ds-ink-3" aria-label="Tried" />;
  if (r.status === "done" && !r.rows_set_aside) return <CheckCircle2 className="h-4 w-4 text-ds-good" aria-label="Done" />;
  if (r.status === "done") return <CircleAlert className="h-4 w-4 text-ds-warn" aria-label="Done, with rows set aside" />;
  return <XCircle className="h-4 w-4 text-ds-bad" aria-label={r.status} />;
}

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
    <Panel title="Runs">
      {undo.data && <div className="mb-3"><Notice tone="good">{undo.data.message}</Notice></div>}
      {undo.isError && <div className="mb-3"><Notice tone="bad">{undo.error instanceof ApiError ? undo.error.message : "The run could not be undone."}</Notice></div>}
      <ul className="divide-y divide-ds-line">
        {data.map((r) => (
          <li key={r.id} className="space-y-2 py-3 first:pt-0 last:pb-0">
            <div className="flex flex-wrap items-center gap-3">
              <Mark r={r} />
              <span className="min-w-[220px] flex-1 text-sm text-ds-ink">
                {r.dry_run && <Badge>Tried</Badge>}{" "}
                {!r.dry_run && r.kind === "feed" && r.side && r.side !== "store" && <Badge tone={r.side === "production" ? "bad" : "info"}>{r.side === "production" ? "Production" : r.side === "preview" ? "Preview" : "Test"}</Badge>}{" "}
                {r.message}
                {r.undone && <span className="ml-1 text-ds-ink-3">Undone.</span>}
              </span>
              <span className="text-xs text-ds-ink-3" title={r.started_at ? new Date(r.started_at).toLocaleString() : undefined}>{ago(r.started_at)}</span>
              {r.rows_set_aside > 0 && (
                <button type="button" aria-expanded={openRun === r.id} onClick={() => setOpenRun(openRun === r.id ? null : r.id)}
                  className="rounded-full bg-ds-warn-soft px-2.5 py-0.5 text-xs font-medium text-ds-warn hover:underline">
                  {r.rows_set_aside} {r.rows_set_aside === 1 ? "row needs" : "rows need"} a look
                </button>
              )}
              {canUndo && !r.dry_run && r.kind === "feed" && r.status === "done" && !r.undone && (r.rows_new + r.rows_changed + r.rows_removed) > 0 && (
                <button type="button" disabled={undo.isPending} onClick={() => { if (confirm("Put back everything this run changed? Rows someone has changed since are left alone.")) undo.mutate(r.id); }}
                  className={btn("secondary", "sm")}>
                  <Busy on={undo.isPending && undo.variables === r.id}><RotateCcw className="h-3.5 w-3.5" aria-hidden="true" /></Busy>Undo this run
                </button>
              )}
            </div>
            {openRun === r.id && (
              <ul className="ds-rise ml-7 space-y-1 rounded-xl bg-ds-warn-soft p-3 text-xs text-ds-warn">
                {(aside ?? []).map((a) => <li key={a.id}><b>{a.reason}</b> <span className="opacity-80">{JSON.stringify(a.row).slice(0, 200)}</span></li>)}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </Panel>
  );
}
