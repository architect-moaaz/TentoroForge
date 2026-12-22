"use client";
// "Put on an app page" for a board (plan 2026-12-22 §4.4): for what one app can't work out by itself — several apps,
// outside data, calculations — the board goes on an app page as a frame. Each person signed in to the app sees their
// own rows: Data Studio asks every app on the board, as them, what they may see. Placements can be turned off here.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ago, studio2, type Embed } from "@/lib/data-studio";
import { Badge, btn, Busy, Dialog, field, Label, Notice, Spinner } from "@/components/data-studio/kit";

export function EmbedOnApp({ orgId, boardId, onClose }: { orgId: string; boardId: string; onClose: () => void }) {
  const qc = useQueryClient();
  const { data: apps, isLoading } = useQuery({ queryKey: ["studio-app-charts", orgId], queryFn: () => studio2.appCharts(orgId) });
  const { data: placed } = useQuery({ queryKey: ["studio-embeds", orgId, boardId], queryFn: () => studio2.embeds(orgId, boardId) });
  const [app, setApp] = useState("");
  const [page, setPage] = useState("");
  const done = () => qc.invalidateQueries({ queryKey: ["studio-embeds", orgId, boardId] });
  const make = useMutation({ mutationFn: () => studio2.embed(orgId, boardId, { app, page_id: page || undefined }), onSuccess: done });
  const off = useMutation({ mutationFn: (id: string) => studio2.embedOff(orgId, id), onSuccess: done });
  const target = apps?.apps.find((a) => a.short_id === app);
  const r = make.data;
  return (
    <Dialog title="Put on an app page" onClose={onClose} width="max-w-xl"
      footer={r ? <button type="button" className={btn("primary")} onClick={onClose}>Done</button> : (
        <>
          <button type="button" className={btn("quiet")} onClick={onClose}>Cancel</button>
          <button type="button" className={btn("primary")} disabled={!app || make.isPending} onClick={() => make.mutate()}>
            <Busy on={make.isPending}>Put it on the page</Busy>
          </button>
        </>
      )}>
      {r ? (
        <div className="space-y-3">
          {r.placed?.in_code ? <Notice tone="good">It is on the page.</Notice> : r.placed ? <Notice tone="warn">{r.placed.says}</Notice> : null}
          <Notice tone={r.door?.ready ? "info" : "warn"}>{r.note}</Notice>
          <div className="space-y-1">
            <p className="text-[13px] font-medium text-ds-ink-2">The line that shows it, for any page of the app</p>
            <code className="block break-all rounded-lg bg-ds-wash px-2 py-1.5 text-[13px] text-ds-ink">{r.snippet}</code>
          </div>
        </div>
      ) : isLoading ? <Spinner /> : (
        <>
          <p className="text-[13px] leading-relaxed text-ds-ink-2">Each person signed in to the app sees their own rows: Data Studio asks every app on the board what they may see, as them. A dataset shows only to people it is shared with in Data Studio, unless the board shows everyone the same numbers.</p>
          <Label text="App">
            <select className={field} value={app} onChange={(e) => { setApp(e.target.value); setPage(""); }}>
              <option value="">Pick an app</option>
              {(apps?.apps ?? []).map((a) => <option key={a.short_id} value={a.short_id}>{a.name}</option>)}
            </select>
          </Label>
          {target && (
            <Label text="Page">
              <select className={field} value={page} onChange={(e) => setPage(e.target.value)}>
                <option value="">Don’t add it to a page — give me the line</option>
                {target.pages.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </Label>
          )}
          {make.isError && <Notice tone="bad">{(make.error as any)?.message ?? "It could not be put on the page."}</Notice>}
        </>
      )}
      {!!placed?.length && (
        <div className="mt-4 space-y-2 border-t border-ds-line pt-3">
          <p className="text-[13px] font-medium text-ds-ink-2">Where it is</p>
          <ul className="space-y-2">
            {placed.map((e: Embed) => (
              <li key={e.id} className="flex flex-wrap items-center justify-between gap-2 text-sm">
                <span className="min-w-0">
                  {apps?.apps.find((a) => a.short_id === e.app)?.name ?? e.app}{e.page_id ? ` · ${apps?.apps.find((a) => a.short_id === e.app)?.pages.find((p) => p.id === e.page_id)?.name ?? e.page_id}` : ""}
                  <span className="ml-2 text-[13px] text-ds-ink-3">{e.last_opened_at ? `opened ${e.opens} times, last ${ago(e.last_opened_at)}` : "not opened yet"}</span>
                </span>
                {e.on ? <button type="button" className={btn("quiet", "sm")} disabled={off.isPending} onClick={() => off.mutate(e.id)}>Turn off</button> : <Badge tone="plain">Off</Badge>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Dialog>
  );
}
