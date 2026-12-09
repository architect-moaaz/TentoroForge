"use client";
// Data Studio — Boards, and "Make a board for…".

import { use, useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation } from "@tanstack/react-query";
import { LayoutGrid, Plus, Sparkles } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2 } from "@/lib/data-studio";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { ItemList } from "@/components/data-studio/ItemList";
import { btn, Busy, Empty, Notice, PageHead, StudioPage } from "@/components/data-studio/kit";

const FOR_WHOM = ["the operations manager, every Monday", "the finance team at month end", "me, to check every morning"];

function Boards({ orgId }: { orgId: string }) {
  const router = useRouter();
  const { data } = useOverview(orgId);
  const [forWhom, setForWhom] = useState("");
  const draft = useMutation({
    mutationFn: (who: string) => studio2.draft(orgId, who),
    onSuccess: (b) => router.push(`/org/${orgId}/data-studio/boards/${b.id}`),
  });
  const blank = useMutation({
    mutationFn: () => studio2.create(orgId, { kind: "board", name: "New board", body: { tiles: [] } }),
    onSuccess: (b) => router.push(`/org/${orgId}/data-studio/boards/${b.id}?edit=1`),
  });
  const go = (who: string) => { if (who.trim() && !draft.isPending) { setForWhom(who); draft.mutate(who); } };
  return (
    <StudioPage orgId={orgId}>
      <PageHead title="Boards" lead="A board puts the numbers someone checks often on one page, under one set of filters."
        actions={data?.me?.can_create && (
          <button type="button" onClick={() => blank.mutate()} disabled={blank.isPending} className={btn("secondary")}>
            <Busy on={blank.isPending}><Plus className="h-4 w-4" aria-hidden="true" /></Busy>Blank board
          </button>
        )} />
      {data?.me?.can_create && (
        <form onSubmit={(e) => { e.preventDefault(); go(forWhom); }} className="space-y-3 rounded-2xl border border-ds-line bg-ds-paper p-6">
          <label htmlFor="for-whom" className="flex items-center gap-2 text-base font-semibold text-ds-ink">
            <Sparkles className="h-4 w-4 text-ds-act" aria-hidden="true" />Make a board for…
          </label>
          <div className="flex flex-wrap gap-2">
            <input id="for-whom" value={forWhom} onChange={(e) => setForWhom(e.target.value)} autoComplete="off"
              placeholder="Who is it for, and when do they look?"
              className="h-11 min-w-0 flex-1 rounded-[10px] border border-ds-line bg-ds-paper px-3.5 text-[15px] text-ds-ink placeholder:text-ds-ink-3 focus:border-ds-act focus:outline-none focus:ring-2 focus:ring-ds-act/20" />
            <button type="submit" disabled={draft.isPending || !forWhom.trim()} className={`${btn("primary")} h-11`}>
              <Busy on={draft.isPending} />{draft.isPending ? "Drafting" : "Draft it"}
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[13px] text-ds-ink-3">For example</span>
            {FOR_WHOM.map((w) => (
              <button key={w} type="button" onClick={() => go(w)} disabled={draft.isPending}
                className="rounded-full border border-ds-line px-3 py-1 text-[13px] text-ds-ink-2 hover:border-ds-act hover:text-ds-ink">{w}</button>
            ))}
          </div>
          <p className="text-[13px] text-ds-ink-2">I pick the reports that person would look at, from your data. Keep, move or remove any of them after.</p>
          {draft.isError && <Notice tone="bad">{draft.error instanceof ApiError ? draft.error.message : "The board could not be drafted. Try saying who it is for another way."}</Notice>}
        </form>
      )}
      <ItemList orgId={orgId} kind="board" hrefOf={(i) => `/org/${orgId}/data-studio/boards/${i.id}`}
        empty={<Empty icon={<LayoutGrid className="h-5 w-5" />} title="No boards yet" body="Say who a board is for above, and I’ll draft one you can change." />} />
    </StudioPage>
  );
}

export default function BoardsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Boards orgId={orgId} />;
}
