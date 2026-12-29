"use client";

// Every knowledge release: what went in, out or changed, and which one new builds pin.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { LearningTabs } from "@/components/admin/LearningTabs";
import { LESSON_STATUS_SAID, RUNG_SAID, scopeSaid, type Lesson, type Release } from "@/lib/learning";

export default function LearningChangelogPage() {
  const qc = useQueryClient();
  const [days, setDays] = useState(14);
  const releases = useQuery({
    queryKey: ["admin", "learning", "releases"],
    queryFn: () => api.get<{ current: number; releases: Release[] }>("/api/admin/learning/releases"),
  });
  const recent = useQuery({
    queryKey: ["admin", "learning", "recent", days],
    queryFn: () => api.get<{ since: string; changes: Lesson[] }>(`/api/admin/learning/recent?days=${days}`),
  });
  const back = useMutation({
    mutationFn: (id: number) => api.post(`/api/admin/learning/releases/${id}/rollback`, {
      reason: "Rolled back by the super admin",
    }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin", "learning"] }),
  });

  return (
    <div className="max-w-6xl space-y-6 p-6">
      <LearningTabs />
      <div>
        <h1 className="text-xl font-semibold">Changelog</h1>
        <p className="text-sm text-slate-500">
          A build pins the release current when it starts and reads only that one, so a change never lands mid-build.
          Rolling back changes what builds started from now read; running builds keep theirs.
        </p>
      </div>

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="font-medium">Recent changes</h2>
          <div className="flex gap-1">
            {[7, 14, 90].map((d) => (
              <button key={d} type="button" onClick={() => setDays(d)}
                className={`rounded-md border px-2 py-1 text-sm ${days === d ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900" : ""}`}>
                {d} days
              </button>
            ))}
          </div>
        </div>
        <ul className="divide-y rounded-lg border">
          {(recent.data?.changes ?? []).map((l) => (
            <li key={l.id} className="px-4 py-2 text-sm">
              <span className="font-medium">{l.statement}</span>
              <span className="block text-xs text-slate-500">
                {l.id} v{l.version} · {LESSON_STATUS_SAID[l.status] ?? l.status} · {RUNG_SAID[l.rung] ?? l.rung} · {scopeSaid(l.scope)}
                {l.in_force_at ? ` · in force ${new Date(l.in_force_at).toLocaleDateString()}` : ""}
              </span>
            </li>
          ))}
          {recent.data && recent.data.changes.length === 0 && (
            <li className="px-4 py-2 text-sm text-slate-500">Nothing changed in this window.</li>
          )}
        </ul>
      </section>

      <section className="space-y-2">
        <h2 className="font-medium">Releases</h2>
        <ul className="divide-y rounded-lg border">
          {(releases.data?.releases ?? []).map((r) => (
            <li key={r.id} className="flex flex-wrap items-center gap-3 px-4 py-2 text-sm">
              <span className="font-medium tabular-nums">#{r.id}</span>
              <span className="flex-1">
                {r.note ?? "—"}
                <span className="block text-xs text-slate-500">
                  {r.entries.length} lessons{r.created_at ? ` · ${new Date(r.created_at).toLocaleString()}` : ""}
                  {r.forge_commit ? ` · Forge ${r.forge_commit}` : ""}
                  {r.rollout === "rolled_back" ? ` · rolled back${r.stopped_reason ? `: ${r.stopped_reason}` : ""}` : ""}
                </span>
              </span>
              {r.current ? (
                <span className="rounded bg-emerald-100 px-2 py-0.5 text-xs text-emerald-800">New builds pin this</span>
              ) : (
                <button type="button" className="rounded border px-2 py-1 text-xs" disabled={back.isPending}
                  onClick={() => back.mutate(r.id)}>Make current</button>
              )}
            </li>
          ))}
          {releases.data && releases.data.releases.length === 0 && (
            <li className="px-4 py-2 text-sm text-slate-500">Release #1 holds no lessons; none made since.</li>
          )}
        </ul>
      </section>
    </div>
  );
}
