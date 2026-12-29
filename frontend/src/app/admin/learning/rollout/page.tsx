"use client";

// A release with new lessons goes to the canary, then a tenth of organisations, then everyone.
// A clear regression stops it on its own; otherwise the reviewer calls each stage. The same page
// shows the Forge code PRs the reviewer merged, deployed in stages, or sent to you.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { LearningTabs } from "@/components/admin/LearningTabs";
import { DECISION_SAID, STAGE_SAID, WHY_SENT_SAID, type RolloutView, type StageCall } from "@/lib/learning";

function Call({ c }: { c: StageCall }) {
  const pr = c.relied_on?.pr as number | undefined;
  const bad = c.decision === "roll_back" || c.sent_to_owner;
  return (
    <li className="space-y-1 px-4 py-2 text-sm">
      <div className="flex flex-wrap items-baseline gap-2">
        <span className={`h-2 w-2 rounded-full ${bad ? "bg-rose-500" : c.decision === "hold" || c.decision === "waiting" ? "bg-amber-500" : "bg-emerald-500"}`} />
        <span className="font-medium">{STAGE_SAID[c.stage] ?? c.stage}</span>
        <span>{DECISION_SAID[c.decision] ?? c.decision}</span>
        {pr != null && <span className="text-xs text-slate-500">PR {pr}</span>}
        {c.release != null && <span className="text-xs text-slate-500">release {c.release}</span>}
        <span className="text-xs text-slate-500">by {c.by === "watcher" ? "the watcher, on its own" : c.by ?? "the reviewer"}</span>
        {c.at && <span className="ml-auto text-xs text-slate-500">{new Date(c.at).toLocaleString()}</span>}
      </div>
      <p>{c.reasons}</p>
      {c.sent_to_owner && c.why_sent && <p className="text-xs text-rose-600">Sent to you: {WHY_SENT_SAID[c.why_sent] ?? c.why_sent}.</p>}
      {c.checked.length > 0 && (
        <ul className="flex flex-wrap gap-x-4 gap-y-0.5 text-xs text-slate-500">
          {c.checked.map((k) => (
            <li key={k.item}>{k.passed ? "✓" : "✗"} {k.item}{k.detail ? ` (${k.detail})` : ""}</li>
          ))}
        </ul>
      )}
    </li>
  );
}

export default function RolloutPage() {
  const qc = useQueryClient();
  const view = useQuery({ queryKey: ["admin", "learning", "rollout"], queryFn: () => api.get<RolloutView>("/api/admin/learning/rollout") });
  const advance = useMutation({
    mutationFn: () => api.post("/api/admin/learning/rollout/advance", {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin", "learning", "rollout"] }),
  });
  const back = useMutation({
    mutationFn: (b: { id: number; reason: string }) => api.post(`/api/admin/learning/releases/${b.id}/rollback`, { reason: b.reason }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin", "learning", "rollout"] }),
  });
  const v = view.data;
  const s = v?.staged;

  return (
    <div className="max-w-6xl space-y-6 p-6">
      <LearningTabs />
      <div>
        <h1 className="text-xl font-semibold">Rollout</h1>
        <p className="text-sm text-slate-500">
          New lessons reach the canary first (your test organisations and about one new build in twenty), then a tenth of
          organisations, then everyone. Builds on the new release are compared with builds on the stable one over the same
          hours. A clear regression rolls it back on its own; otherwise the reviewer calls each stage after 48 hours and
          20 builds.
        </p>
      </div>

      <section className="space-y-2 rounded-lg border p-4">
        {s ? (
          <>
            <p className="text-sm">
              <span className="font-medium">Release {s.id}</span> is at <span className="font-medium">{STAGE_SAID[s.rollout] ?? s.rollout}</span>.
              Every other app builds with release {s.stable}.
            </p>
            {s.note && <p className="text-xs text-slate-500">{s.note}</p>}
            <div className="flex gap-2">
              <button type="button" onClick={() => advance.mutate()} disabled={advance.isPending}
                className="rounded-md border px-3 py-1 text-sm disabled:opacity-60">Look at it now</button>
              <button type="button" onClick={() => back.mutate({ id: s.stable, reason: "Stopped by the super admin." })}
                disabled={back.isPending} className="rounded-md border px-3 py-1 text-sm text-rose-700 disabled:opacity-60">
                Stop and roll back to {s.stable}
              </button>
            </div>
            {advance.data != null && (
              <p className="text-xs text-slate-500">
                {DECISION_SAID[(advance.data as { decision?: string }).decision ?? ""] ?? (advance.data as { decision?: string }).decision}
              </p>
            )}
          </>
        ) : (
          <p className="text-sm text-slate-500">Nothing is being staged. Every app builds with release {v?.stable ?? "–"}.</p>
        )}
      </section>

      <section className="space-y-2">
        <h2 className="font-medium">Stage calls</h2>
        <ul className="divide-y rounded-lg border">
          {(v?.stages ?? []).map((c) => <Call key={c.id} c={c} />)}
          {v && v.stages.length === 0 && <li className="px-4 py-2 text-sm text-slate-500">No stage has been called yet.</li>}
        </ul>
      </section>

      <section className="space-y-2">
        <h2 className="font-medium">Forge code the reviewer merged</h2>
        <p className="text-sm text-slate-500">
          Only pull requests learning opened, never one touching sign-in and permissions, tenancy, payments, Forge&apos;s own
          migrations or secrets. Merged only after full CI, the replay library, a second review and the public-repository
          scan; deployed to the canary, then everyone; reverted if a stage is not healthy.
        </p>
        <ul className="divide-y rounded-lg border">
          {(v?.code ?? []).map((c) => <Call key={c.id} c={c} />)}
          {v && v.code.length === 0 && <li className="px-4 py-2 text-sm text-slate-500">No learning pull request yet.</li>}
        </ul>
      </section>
    </div>
  );
}
