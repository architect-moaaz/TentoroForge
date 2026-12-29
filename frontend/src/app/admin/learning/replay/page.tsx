"use client";

// The proof behind learning: every lesson in force run against the cases it came from,
// runtime fixes proven on a copy and watched once live, and fixes ready for other apps.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { LearningTabs } from "@/components/admin/LearningTabs";
import { Counts } from "@/components/admin/LearningBits";
import { CASE_SOURCE_SAID, RUNG_SAID, WATCH_SAID, type ReplayResult, type ReplayView } from "@/lib/learning";

function replaySaid(r: ReplayResult): string {
  if (!r.at) return "Not run yet";
  const own = r.cases ? `${r.passed ?? 0} of ${r.cases} of its own cases pass` : "no case of its own could run";
  const lib = r.library?.run ? `, ${r.library.regressions} of ${r.library.run} clean cases flagged` : "";
  return `${own}${lib} · ${new Date(r.at).toLocaleDateString()}`;
}

function healthy(r: ReplayResult): boolean | null {
  if (!r.at || !r.cases) return null;
  return r.passed === r.cases && !(r.library?.regressions);
}

export default function LearningReplayPage() {
  const qc = useQueryClient();
  const view = useQuery({
    queryKey: ["admin", "learning", "replay"],
    queryFn: () => api.get<ReplayView>("/api/admin/learning/replay"),
  });
  const runNow = useMutation({
    mutationFn: () => api.post("/api/admin/learning/replay/run", { use_model: true }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin", "learning", "replay"] }),
  });
  const v = view.data;
  const watching = (v?.watches ?? []).filter((w) => w.status === "watching");
  const ended = (v?.watches ?? []).filter((w) => w.status !== "watching");

  return (
    <div className="max-w-6xl space-y-6 p-6">
      <LearningTabs />
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">Replay</h1>
          <p className="text-sm text-slate-500">
            A lesson must catch the fault where it was seen and stay quiet where it was not. A runtime fix must make the
            error happen on a copy of the app, then stop it, before it goes live; once live it is watched for 24 hours or
            200 sessions, whichever comes later.
          </p>
        </div>
        <button type="button" onClick={() => runNow.mutate()} disabled={runNow.isPending}
          className="shrink-0 rounded-md border px-3 py-1.5 text-sm font-medium hover:bg-slate-50 disabled:opacity-60 dark:hover:bg-slate-900">
          {runNow.isPending ? "Running…" : "Run every lesson now"}
        </button>
      </div>
      {runNow.isSuccess && (
        <p className="text-sm text-slate-500">Ran {(runNow.data as { run?: number })?.run ?? 0} lessons. Review cases ask a model, which costs a little each time.</p>
      )}

      <section className="space-y-2">
        <h2 className="font-medium">Lessons in force</h2>
        <ul className="divide-y rounded-lg border">
          {(v?.lessons ?? []).map((l) => {
            const ok = healthy(l.replay);
            return (
              <li key={l.id} className="flex items-start gap-3 px-4 py-2 text-sm">
                <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${ok == null ? "bg-slate-300" : ok ? "bg-emerald-500" : "bg-rose-500"}`} />
                <span className="min-w-0">
                  <span className="font-medium">{l.statement}</span>
                  <span className="block text-xs text-slate-500">
                    {l.id} · {RUNG_SAID[l.rung] ?? l.rung} · {replaySaid(l.replay)}
                  </span>
                </span>
              </li>
            );
          })}
          {v && v.lessons.length === 0 && <li className="px-4 py-2 text-sm text-slate-500">No lesson is in force yet.</li>}
        </ul>
      </section>

      <section className="space-y-2">
        <h2 className="font-medium">Runtime fixes being watched</h2>
        <ul className="divide-y rounded-lg border">
          {watching.map((w) => (
            <li key={w.id} className="px-4 py-2 text-sm">
              <span className="font-medium">{w.app ?? "An app"}</span>{" "}
              <code className="font-mono text-xs text-slate-500">{w.commit.slice(0, 8)}</code>
              <span className="block text-xs text-slate-500">
                {w.files.slice(0, 3).join(", ")}{w.files.length > 3 ? ` +${w.files.length - 3}` : ""}
                {w.until_at ? ` · until ${new Date(w.until_at).toLocaleString()}` : ""}
                {` · ${w.sessions_seen} of ${w.sessions_needed} sessions`}
              </span>
            </li>
          ))}
          {v && watching.length === 0 && <li className="px-4 py-2 text-sm text-slate-500">No fix is being watched now.</li>}
        </ul>
      </section>

      {ended.length > 0 && (
        <section className="space-y-2">
          <h2 className="font-medium">Watches that ended</h2>
          <ul className="divide-y rounded-lg border">
            {ended.map((w) => (
              <li key={w.id} className="px-4 py-2 text-sm">
                <span className="font-medium">{WATCH_SAID[w.status] ?? w.status}</span>
                <span className="text-slate-500"> · {w.app ?? "An app"} · <code className="font-mono text-xs">{w.commit.slice(0, 8)}</code></span>
                {w.reason && <span className="block text-xs text-slate-500">{w.reason}</span>}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="space-y-2">
        <h2 className="font-medium">Fixes ready for other apps</h2>
        <p className="text-sm text-slate-500">
          A fix kept in two or more apps that changes only files every app has the same. An app with the same error tries
          it on a copy before Smith is asked.
        </p>
        <ul className="divide-y rounded-lg border">
          {(v?.heals ?? []).map((h) => (
            <li key={h.signature} className="px-4 py-2 text-sm">
              <span className="font-medium">{h.why || "A fix"}</span>
              <span className="block text-xs text-slate-500">Kept in {h.apps} apps · {h.files.join(", ")}</span>
            </li>
          ))}
          {v && v.heals.length === 0 && <li className="px-4 py-2 text-sm text-slate-500">None yet.</li>}
        </ul>
      </section>

      {v && <Counts title="Replay cases" rows={v.by_source} said={CASE_SOURCE_SAID} />}
    </div>
  );
}
