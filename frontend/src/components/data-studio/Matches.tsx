"use client";
// Data Studio — cross-app links (docs/plans/2026-12-09-data-studio.md §3.3): "Customer in Shop and Guest in Stay look
// like the same person — matched on email for 92% of rows. Same thing?" Yes / No / Not sure. For owners and admins.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2, type MatchProposal } from "@/lib/data-studio";
import { Badge, btn, Busy, Notice, Panel } from "@/components/data-studio/kit";

export function Matches({ orgId }: { orgId: string }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["studio-matches", orgId], queryFn: () => studio2.matches(orgId), staleTime: 60_000 });
  const done = () => { qc.invalidateQueries({ queryKey: ["studio-matches", orgId] }); qc.invalidateQueries({ queryKey: ["studio", orgId] }); };
  const answer = useMutation({
    mutationFn: ({ p, a }: { p: MatchProposal; a: "yes" | "no" | "unsure" }) => studio2.answerMatch(orgId, p.a, p.b, a),
    onSuccess: done,
  });
  const remove = useMutation({ mutationFn: (id: string) => studio2.removeMatch(orgId, id), onSuccess: done });
  const proposals = data?.proposals ?? [];
  const inUse = (data?.answered ?? []).filter((m) => m.status === "yes");
  if (!proposals.length && !inUse.length) return null;
  const error = (answer.error ?? remove.error) as unknown;
  return (
    <Panel title="Same thing in two apps?">
      <div className="space-y-4">
        {proposals.map((p) => (
          <div key={`${p.a.record}.${p.a.field}|${p.b.record}.${p.b.field}`} className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-ds-wash p-3.5">
            <div className="min-w-0 max-w-xl">
              <p className="text-[14px] leading-relaxed text-ds-ink">{p.say}</p>
              <p className="text-[13px] text-ds-ink-2">Say Yes and any report can group by the other app’s names. Each person still sees only the rows they may read.</p>
            </div>
            <div className="flex gap-2">
              {(["yes", "no", "unsure"] as const).map((a) => (
                <button key={a} type="button" disabled={answer.isPending} onClick={() => answer.mutate({ p, a })} className={btn(a === "yes" ? "primary" : "secondary", "sm")}>
                  <Busy on={answer.isPending && answer.variables?.p === p && answer.variables?.a === a} />{a === "yes" ? "Yes" : a === "no" ? "No" : "Not sure"}
                </button>
              ))}
            </div>
          </div>
        ))}
        {inUse.length > 0 && (
          <ul className="divide-y divide-ds-line text-[13px] text-ds-ink-2">
            {inUse.map((m) => (
              <li key={m.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span className="flex items-center gap-2"><Link2 className="h-4 w-4 text-ds-act" aria-hidden="true" />{m.a.label} <Badge tone="good">linked</Badge> {m.b.label}, matched on {(m.matched_on ?? "").toLowerCase()}</span>
                <button type="button" disabled={remove.isPending} onClick={() => { if (confirm("Take this link away? Reports that use it will say so until it is made again.")) remove.mutate(m.id); }} className="font-medium text-ds-bad hover:underline">Remove</button>
              </li>
            ))}
          </ul>
        )}
        {error ? <Notice tone="bad">{error instanceof ApiError ? error.message : "That could not be saved."}</Notice> : null}
      </div>
    </Panel>
  );
}
