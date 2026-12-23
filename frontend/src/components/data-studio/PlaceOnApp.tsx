"use client";
// "Put on an app page": a report becomes one of an app's own charts, on the page chosen. The app runs it itself,
// under its own rules — the page's audience decides who sees it, and each person sees only the rows the app lets
// them. Only a report about one app's own records can be one; anything else is said before anything is written.

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { studio2 } from "@/lib/data-studio";
import { btn, Busy, Dialog, field, Label, Notice, Spinner } from "@/components/data-studio/kit";

export function PlaceOnApp({ orgId, query, name, onClose }: { orgId: string; query: Record<string, any>; name: string; onClose: () => void }) {
  const qc = useQueryClient();
  const app = String(query?.from?.record ?? "").split(".")[0];
  const { data, isLoading } = useQuery({ queryKey: ["studio-app-charts", orgId], queryFn: () => studio2.appCharts(orgId) });
  const target = data?.apps.find((a) => a.short_id === app);
  const [page, setPage] = useState("");
  const [label, setLabel] = useState(name);
  const place = useMutation({
    mutationFn: () => studio2.placeAppChart(orgId, app, { page_id: page, query, label: label.trim() }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-app-charts", orgId] }),
  });
  const chosen = target?.pages.find((p) => p.id === page);
  return (
    <Dialog title="Put on an app page" onClose={onClose}
      footer={place.isSuccess ? (
        <>
          <Link href={`/org/${orgId}/data-studio/app-charts`} className={btn("secondary")}>See app charts</Link>
          <button type="button" className={btn("primary")} onClick={onClose}>Done</button>
        </>
      ) : (
        <>
          <button type="button" className={btn("quiet")} onClick={onClose}>Cancel</button>
          <button type="button" className={btn("primary")} disabled={!page || !label.trim() || place.isPending} onClick={() => place.mutate()}>
            <Busy on={place.isPending}>Put it on the page</Busy>
          </button>
        </>
      )}>
      {isLoading ? <Spinner /> : !target ? (
        <Notice tone="warn">This report is about records that don’t come from one of your apps, so it can’t be one of an app’s charts.</Notice>
      ) : place.isSuccess ? (
        <Notice tone="good">“{place.data.widget.label}” is on {chosen?.name} in {target.name}’s Preview. {place.data.placed.in_code ? "" : place.data.placed.says} Publish the app to put it on Test and Production.</Notice>
      ) : (
        <>
          <p className="text-sm text-ds-ink-2">It goes on a page of <span className="font-medium text-ds-ink">{target.name}</span>, the app these records come from. The app works it out itself: each person sees only the rows the app lets them see.</p>
          <Label text="Its title on the page">
            <input className={field} value={label} maxLength={120} onChange={(e) => setLabel(e.target.value)} />
          </Label>
          <Label text="Which page">
            <select className={field} value={page} onChange={(e) => setPage(e.target.value)}>
              <option value="">Pick a page…</option>
              {target.pages.map((p) => <option key={p.id} value={p.id}>{p.name}{p.route ? ` — ${p.route}` : ""}{p.access === "public" ? " (anyone)" : ""}</option>)}
            </select>
          </Label>
          {chosen?.access === "public" && <Notice tone="warn">Anyone can open this page, signed in or not.</Notice>}
          {place.isError && <Notice tone="bad">{(place.error as any)?.message ?? "It could not be put on the page."}</Notice>}
        </>
      )}
    </Dialog>
  );
}
