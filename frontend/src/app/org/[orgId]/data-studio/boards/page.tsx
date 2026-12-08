"use client";
// Data Studio — Boards, and "Make a board for…".

import { use, useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation } from "@tanstack/react-query";
import { Loader2, Plus, Sparkles } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2 } from "@/lib/data-studio";
import { StudioHeader, useOverview } from "@/components/data-studio/StudioHeader";
import { ItemList } from "@/components/data-studio/ItemList";

function Boards({ orgId }: { orgId: string }) {
  const router = useRouter();
  const { data } = useOverview(orgId);
  const [forWhom, setForWhom] = useState("");
  const draft = useMutation({
    mutationFn: () => studio2.draft(orgId, forWhom),
    onSuccess: (b) => router.push(`/org/${orgId}/data-studio/boards/${b.id}`),
  });
  const blank = useMutation({
    mutationFn: () => studio2.create(orgId, { kind: "board", name: "New board", body: { tiles: [] } }),
    onSuccess: (b) => router.push(`/org/${orgId}/data-studio/boards/${b.id}?edit=1`),
  });
  return (
    <div className="flex min-h-full flex-col">
      <StudioHeader orgId={orgId} />
      <div className="mx-auto w-full max-w-4xl space-y-6 px-6 py-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-3xl font-semibold tracking-tight text-slate-900 dark:text-white">Boards</h1>
          {data?.me?.can_create && (
            <button type="button" onClick={() => blank.mutate()} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold hover:bg-slate-50 dark:border-slate-700">
              <Plus className="h-4 w-4" />Blank board
            </button>
          )}
        </div>
        {data?.me?.can_create && (
          <form onSubmit={(e) => { e.preventDefault(); if (forWhom.trim()) draft.mutate(); }}
            className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
            <label htmlFor="for-whom" className="flex items-center gap-2 text-sm font-semibold"><Sparkles className="h-4 w-4 text-blue-600" />Make a board for…</label>
            <div className="flex flex-wrap gap-2">
              <input id="for-whom" value={forWhom} onChange={(e) => setForWhom(e.target.value)} placeholder="e.g. the claims manager, every Monday"
                className="min-w-0 flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950" />
              <button type="submit" disabled={draft.isPending || !forWhom.trim()} className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">
                {draft.isPending && <Loader2 className="h-4 w-4 animate-spin" />}Draft it
              </button>
            </div>
            <p className="text-xs text-slate-500">I pick the reports that person would look at, from your data. Keep, remove or move any of them.</p>
            {draft.isError && <p className="text-sm text-red-700">{draft.error instanceof ApiError ? draft.error.message : "Could not draft a board."}</p>}
          </form>
        )}
        <ItemList orgId={orgId} kind="board" hrefOf={(i) => `/org/${orgId}/data-studio/boards/${i.id}`} empty="No boards yet." />
      </div>
    </div>
  );
}

export default function BoardsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Boards orgId={orgId} />;
}
