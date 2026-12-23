"use client";
// Data Studio — asking for access, and answering (docs/plans/2026-12-09-data-studio.md §4.1).
// Opening something you cannot see offers "Ask for access"; the owner gets a one-tap Approve.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Lock, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { ago, studio2 } from "@/lib/data-studio";
import { btn, Busy, Notice, Panel } from "@/components/data-studio/kit";

/** Shown in place of an item the person cannot open (the server said 403). */
export function NoAccess({ orgId, itemId, what }: { orgId: string; itemId: string; what: string }) {
  const qc = useQueryClient();
  const [note, setNote] = useState("");
  const [level, setLevel] = useState<"viewer" | "editor">("viewer");
  const mine = useQuery({ queryKey: ["studio-access", orgId], queryFn: () => studio2.accessRequests(orgId) });
  const open = mine.data?.mine.find((r) => r.item_id === itemId && r.status === "pending");
  const declined = mine.data?.mine.find((r) => r.item_id === itemId && r.status === "declined");
  const ask = useMutation({
    mutationFn: () => studio2.askAccess(orgId, itemId, { level, note }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-access", orgId] }),
  });
  return (
    <div className="mx-auto max-w-lg space-y-4 rounded-2xl border border-ds-line bg-ds-paper p-8 text-center">
      <span className="mx-auto flex h-11 w-11 items-center justify-center rounded-full bg-ds-wash text-ds-ink-2"><Lock className="h-5 w-5" aria-hidden="true" /></span>
      <h1 className="text-xl font-semibold text-ds-ink">You don’t have access to this {what}</h1>
      {open || ask.isSuccess ? (
        <p className="text-[15px] text-ds-ink-2">You asked {open ? ago(open.asked_at ?? "") : "just now"}. Its owner will see your request and can approve it.</p>
      ) : (
        <>
          <p className="text-[15px] text-ds-ink-2">{declined ? "Its owner said no last time. You can ask again." : "Ask its owner to let you in. They get a request they can approve in one tap."}</p>
          <label className="block text-left text-[13px] font-medium text-ds-ink-2">What for (optional)
            <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={500}
              className="mt-1 h-10 w-full rounded-lg border border-ds-line bg-ds-paper px-3 text-[15px] text-ds-ink outline-none focus:border-ds-act" />
          </label>
          <fieldset className="flex justify-center gap-4 text-[14px] text-ds-ink-2">
            <legend className="sr-only">What to ask for</legend>
            <label className="flex items-center gap-1.5"><input type="radio" checked={level === "viewer"} onChange={() => setLevel("viewer")} />Look at it</label>
            <label className="flex items-center gap-1.5"><input type="radio" checked={level === "editor"} onChange={() => setLevel("editor")} />Change it</label>
          </fieldset>
          <button type="button" className={btn("primary")} disabled={ask.isPending} onClick={() => ask.mutate()}>
            <Busy on={ask.isPending} />Ask for access
          </button>
          {ask.isError && <Notice tone="bad">{ask.error instanceof ApiError ? ask.error.message : "The request could not be sent."}</Notice>}
        </>
      )}
    </div>
  );
}

/** The asks this person may answer: a card on Home, only when there are some. */
export function RequestsWaiting({ orgId }: { orgId: string }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["studio-access", orgId], queryFn: () => studio2.accessRequests(orgId), refetchInterval: 60_000 });
  const decide = useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) => studio2.decideAccess(orgId, id, approve),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-access", orgId] }),
  });
  const waiting = data?.waiting ?? [];
  if (!waiting.length) return null;
  return (
    <Panel title={`${waiting.length} ${waiting.length === 1 ? "person is" : "people are"} waiting for access`}>
      <ul className="divide-y divide-ds-line">
        {waiting.map((r) => (
          <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
            <div className="min-w-0">
              <p className="text-[14px] text-ds-ink"><strong className="font-semibold">{r.who}</strong> wants to {r.level === "editor" ? "change" : "see"} <strong className="font-semibold">{r.item_name}</strong></p>
              {r.note && <p className="text-[13px] text-ds-ink-2">“{r.note}”</p>}
            </div>
            <div className="flex gap-2">
              <button type="button" className={btn("secondary", "sm")} disabled={decide.isPending} onClick={() => decide.mutate({ id: r.id, approve: false })}><X className="h-3.5 w-3.5" aria-hidden="true" />Decline</button>
              <button type="button" className={btn("primary", "sm")} disabled={decide.isPending} onClick={() => decide.mutate({ id: r.id, approve: true })}><Check className="h-3.5 w-3.5" aria-hidden="true" />Approve</button>
            </div>
          </li>
        ))}
      </ul>
      {decide.isError && <Notice tone="bad">{decide.error instanceof ApiError ? decide.error.message : "That could not be saved."}</Notice>}
    </Panel>
  );
}
