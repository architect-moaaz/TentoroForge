"use client";

// One app's build as learning shaped it: what Forge took it to be, the lessons it was given by scope,
// the reference patterns, the questions added, the needs its own words settled, and who was handed what.
// A lesson can be turned off for this app's next build only.
import { useMemo, useState } from "react";
import { useParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { LearningTabs } from "@/components/admin/LearningTabs";
import { RUNG_SAID, SCOPE_SAID, scopeSaid, words, type AppLessonsUsed } from "@/lib/learning";

export default function AppLessonsUsedPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const qc = useQueryClient();
  const key = ["admin", "learning", "app", projectId];
  const q = useQuery({ queryKey: key, queryFn: () => api.get<AppLessonsUsed>(`/api/admin/learning/apps/${projectId}/lessons-used`) });
  const toggle = useMutation({
    mutationFn: (b: { lesson: string; off: boolean }) => api.post(`/api/admin/learning/apps/${projectId}/lessons/${b.lesson}/off`, { off: b.off }),
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
  });
  const [filter, setFilter] = useState("");
  const [scope, setScope] = useState("");
  const a = q.data;
  const shown = useMemo(() => (a?.lessons ?? []).filter((l) =>
    (!scope || (l.scope?.level ?? "platform") === scope) &&
    (!filter || `${l.lesson} ${l.statement} ${l.handed_to.join(" ")}`.toLowerCase().includes(filter.toLowerCase()))), [a, filter, scope]);

  return (
    <div className="max-w-6xl space-y-6 p-6">
      <LearningTabs />
      {!a ? (
        <p className="text-sm text-slate-500">{q.isError ? "Could not read this app." : "Reading…"}</p>
      ) : (
        <>
          <div>
            <h1 className="text-xl font-semibold">{a.name || a.app}</h1>
            <p className="text-sm text-slate-500">
              <span className="font-mono">{a.app}</span> · release {a.release ?? "–"}
            </p>
          </div>

          <section className="space-y-1 rounded-lg border p-4 text-sm">
            <p>
              Forge reads this as <span className="font-medium">{a.profile_said || "an app it could not place"}</span>
              {a.confirmed ? " (the person said so)." : "."}
            </p>
            <p className="text-xs text-slate-500">
              {(["type", "domain", "users", "traits"] as const).map((k) => `${k}: ${(a.profile[k] ?? []).map(words).join(", ") || "–"}`).join(" · ")}
            </p>
            {a.without_guidance && <p className="text-amber-700">Built without learned guidance.</p>}
            {!a.without_guidance && a.low_confidence && (
              <p className="text-amber-700">Low confidence in what kind of app this is: only lessons for every app and its organisation were given.</p>
            )}
          </section>

          <section className="flex flex-wrap gap-2 text-sm">
            {Object.entries(a.by_scope).map(([k, n]) => (
              <span key={k} className="rounded-full border px-3 py-0.5">{SCOPE_SAID[k] ?? k}: {n}</span>
            ))}
          </section>

          {(a.questions.length > 0 || a.defaults.length > 0 || a.settled.length > 0) && (
            <section className="space-y-1">
              <h2 className="font-medium">At the review before the build</h2>
              <ul className="list-disc pl-5 text-sm">
                {a.questions.map((x) => <li key={x.lesson}>Asked: {x.text}</li>)}
                {a.defaults.map((x) => <li key={x.lesson}>Proposed: {x.text}</li>)}
                {a.settled.map((x) => <li key={x.lesson} className="text-slate-500">Not asked, the requirements already say it: {x.text}</li>)}
              </ul>
            </section>
          )}

          {a.references.length > 0 && (
            <section className="space-y-1">
              <h2 className="font-medium">Reference patterns offered</h2>
              <ul className="list-disc pl-5 text-sm">
                {a.references.map((r) => <li key={r.key}>{r.title} <span className="text-xs text-slate-500">· {r.orgs} organisations</span></li>)}
              </ul>
            </section>
          )}

          <section className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="font-medium">Lessons given ({a.lessons.length})</h2>
              <input aria-label="Filter lessons" placeholder="Filter" value={filter} onChange={(e) => setFilter(e.target.value)}
                className="ml-auto rounded border bg-transparent px-2 py-1 text-sm" />
              <select aria-label="Scope" value={scope} onChange={(e) => setScope(e.target.value)} className="rounded border bg-transparent px-2 py-1 text-sm">
                <option value="">Every scope</option>
                {Object.keys(a.by_scope).map((k) => <option key={k} value={k}>{SCOPE_SAID[k] ?? k}</option>)}
              </select>
            </div>
            <ul className="divide-y rounded-lg border">
              {shown.map((l) => (
                <li key={l.lesson} className={`flex items-start gap-3 px-4 py-2 text-sm ${l.off ? "opacity-60" : ""}`}>
                  <span className="min-w-0 flex-1">
                    <span className={l.off ? "line-through" : "font-medium"}>{l.statement}</span>
                    <span className="block text-xs text-slate-500">
                      {l.lesson} · {scopeSaid(l.scope)} · {RUNG_SAID[l.rung] ?? l.rung}
                      {l.handed_to.length > 0 ? ` · handed to ${l.handed_to.join(", ")}` : " · not handed to anyone yet"}
                    </span>
                  </span>
                  <button type="button" disabled={toggle.isPending} onClick={() => toggle.mutate({ lesson: l.lesson, off: !l.off })}
                    className="shrink-0 rounded border px-2 py-0.5 text-xs disabled:opacity-60">
                    {l.off ? "Turn back on" : "Turn off for this app"}
                  </button>
                </li>
              ))}
              {shown.length === 0 && <li className="px-4 py-2 text-sm text-slate-500">No lesson matches.</li>}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}
