"use client";

// A board's draft and published stages (plan 2026-12-23 part H). With drafts on, an editor's saves are a draft;
// viewers, links, embeds, keys and schedules keep seeing the published version until someone publishes it.
// Publishing, or going back to an earlier version, is in the board's history and the audit log.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, EyeOff, Rocket, Undo2 } from "lucide-react";
import { studio2, type Item } from "@/lib/data-studio";
import { Busy } from "./kit";

export interface Stage { published: number; at?: string; by?: string }

export function stageOf(item: Item | undefined): Stage | null {
  const s = (item?.body as { stage?: Stage } | undefined)?.stage;
  return s && typeof s.published === "number" ? s : null;
}

/** The bar an editor sees over a board that uses drafts. */
export function StageBar({ orgId, item, viewing, onViewing }: {
  orgId: string; item: Item; viewing: boolean; onViewing: (v: boolean) => void;
}) {
  const qc = useQueryClient();
  const stage = stageOf(item);
  const { data: versions } = useQuery({ queryKey: ["studio-versions", orgId, item.id, item.version],
    queryFn: () => studio2.versions(orgId, item.id), enabled: !!stage });
  const set = useMutation({
    mutationFn: (body: { on?: boolean; publish?: number }) => studio2.stage(orgId, item.id, body),
    onSuccess: (s) => { qc.setQueryData(["studio-item", orgId, item.id], s); qc.invalidateQueries({ queryKey: ["studio-run", orgId, item.id] }); },
  });
  if (!stage) return null;
  const ahead = item.version !== stage.published;
  const earlier = (versions ?? []).filter((v) => v.version !== stage.published);
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-ds-line bg-ds-paper px-4 py-2.5 text-sm">
      <span className="text-ds-ink-2">
        {ahead
          ? <>You’re working on a draft (version {item.version}). Viewers see version {stage.published}{stage.by ? `, published by ${stage.by}` : ""}.</>
          : <>Viewers see this version ({stage.published}). Your next save is a draft until you publish it.</>}
      </span>
      <span className="flex flex-wrap items-center gap-2">
        {ahead && (
          <button type="button" onClick={() => onViewing(!viewing)}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 font-semibold text-ds-ink-2 hover:bg-ds-act-soft">
            {viewing ? <EyeOff className="h-4 w-4" aria-hidden="true" /> : <Eye className="h-4 w-4" aria-hidden="true" />}
            {viewing ? "Back to the draft" : "See what viewers see"}
          </button>
        )}
        {earlier.length > 0 && (
          <label className="inline-flex items-center gap-1.5 text-ds-ink-2">
            <Undo2 className="h-4 w-4" aria-hidden="true" />
            <select aria-label="Publish another version" value="" disabled={set.isPending}
              onChange={(e) => { const v = Number(e.target.value); if (v && confirm(`Show viewers version ${v}?`)) set.mutate({ publish: v }); }}
              className="h-8 rounded-lg border border-ds-line bg-transparent px-2 text-sm">
              <option value="">Publish another version…</option>
              {earlier.map((v) => <option key={v.version} value={v.version}>Version {v.version}{v.version < stage.published ? " (go back)" : ""} — {v.name}</option>)}
            </select>
          </label>
        )}
        {ahead && (
          <button type="button" onClick={() => set.mutate({ publish: item.version })} disabled={set.isPending}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-ds-act px-3 font-semibold text-white hover:opacity-90 disabled:opacity-60">
            <Busy on={set.isPending}><Rocket className="h-4 w-4" aria-hidden="true" /></Busy>Publish
          </button>
        )}
      </span>
    </div>
  );
}

/** Turn drafts on or off for a board (from its ⋯ menu). */
export function useStageSwitch(orgId: string, item: Item | undefined) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (on: boolean) => studio2.stage(orgId, item!.id, { on }),
    onSuccess: (s) => { qc.setQueryData(["studio-item", orgId, item!.id], s); qc.invalidateQueries({ queryKey: ["studio-run", orgId, item!.id] }); },
  });
}
