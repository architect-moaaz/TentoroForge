"use client";

// What Forge does differently now, and why: every lesson, its versions, the reviewer's calls on it.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { LearningTabs } from "@/components/admin/LearningTabs";
import {
  COMPONENT_SAID, DECISION_SAID, LESSON_STATUS_SAID, RUNG_SAID, scopeSaid,
  type Lesson, type Pattern, type Review,
} from "@/lib/learning";

const STATUSES = ["", "in_force", "approved", "proving", "paused", "rejected", "retired"];

interface Detail {
  lesson: Lesson;
  versions: (Lesson & { created_at: string | null })[];
  reviews: Review[];
  pattern: Pattern | null;
  pr: string | null;
  uses: { apps: number; by_agent: Record<string, number> };
}

export default function LearningLessonsPage() {
  const qc = useQueryClient();
  const [status, setStatus] = useState("");
  const [component, setComponent] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const lessons = useQuery({
    queryKey: ["admin", "learning", "lessons", status, component],
    queryFn: () => api.get<{ lessons: Lesson[]; by_status: Record<string, number> }>(
      `/api/admin/learning/lessons?${status ? `status=${status}&` : ""}${component ? `component=${component}` : ""}`),
  });
  const propose = useMutation({
    mutationFn: () => api.post<{ proposed: number; release: number | null }>("/api/admin/learning/propose", { limit: 5 }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin", "learning"] }),
  });
  const counts = lessons.data?.by_status ?? {};

  return (
    <div className="max-w-6xl space-y-4 p-6">
      <LearningTabs />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Lessons</h1>
          <p className="text-sm text-slate-500">
            Each one changes how every later build or Smith turn works. The reviewer decides them; you can pause, retire or overrule any.
          </p>
        </div>
        <button type="button" onClick={() => propose.mutate()} disabled={propose.isPending}
          className="rounded-md border px-3 py-1.5 text-sm disabled:opacity-50">
          {propose.isPending ? "Working…" : "Run today's pass now"}
        </button>
      </div>
      {propose.data && (
        <p className="text-sm text-slate-600">
          {propose.data.proposed} proposed{propose.data.release ? ` · release #${propose.data.release} made` : " · no new release"}.
        </p>
      )}

      <div className="flex flex-wrap gap-2">
        <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}
          className="rounded-md border bg-transparent px-2 py-1.5 text-sm">
          {STATUSES.map((s) => (
            <option key={s} value={s}>{s ? `${LESSON_STATUS_SAID[s]} (${counts[s] ?? 0})` : "Any status"}</option>
          ))}
        </select>
        <select aria-label="Component" value={component} onChange={(e) => setComponent(e.target.value)}
          className="rounded-md border bg-transparent px-2 py-1.5 text-sm">
          <option value="">Every component</option>
          {Object.entries(COMPONENT_SAID).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </div>

      <ul className="divide-y rounded-lg border">
        {(lessons.data?.lessons ?? []).map((l) => (
          <li key={l.id}>
            <button type="button" onClick={() => setOpen(open === l.id ? null : l.id)}
              className="grid w-full grid-cols-[1fr_auto] gap-3 px-4 py-3 text-left hover:bg-slate-50 dark:hover:bg-slate-900">
              <span>
                <span className="font-medium">{l.statement}</span>
                <span className="mt-0.5 block text-xs text-slate-500">
                  {l.id} v{l.version} · {RUNG_SAID[l.rung] ?? l.rung} · {scopeSaid(l.scope)}
                  {l.components.length ? ` · ${l.components.map((c) => COMPONENT_SAID[c] ?? c).join(", ")}` : ""}
                </span>
              </span>
              <span className="text-right text-sm">
                <span className="block">{LESSON_STATUS_SAID[l.status] ?? l.status}</span>
                <span className="block text-xs text-slate-500 tabular-nums">
                  {l.evidence.apps ?? 0} apps · {l.evidence.events ?? 0} events
                </span>
              </span>
            </button>
            {open === l.id && <LessonDetail id={l.id} />}
          </li>
        ))}
        {lessons.data && lessons.data.lessons.length === 0 && (
          <li className="px-4 py-3 text-sm text-slate-500">No lessons here yet. A pattern becomes one once it is a candidate.</li>
        )}
      </ul>
    </div>
  );
}

function LessonDetail({ id }: { id: string }) {
  const qc = useQueryClient();
  const detail = useQuery({
    queryKey: ["admin", "learning", "lesson", id],
    queryFn: () => api.get<Detail>(`/api/admin/learning/lessons/${id}`),
  });
  const change = useMutation({
    mutationFn: (status: string) => api.post(`/api/admin/learning/lessons/${id}/status`, { status }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin", "learning"] }),
  });
  const d = detail.data;
  if (!d) return <div className="border-t px-4 py-3 text-sm text-slate-500">Loading…</div>;
  const l = d.lesson;
  return (
    <div className="space-y-4 border-t bg-slate-50 px-4 py-3 text-sm dark:bg-slate-900">
      <div className="flex flex-wrap items-center gap-2">
        {l.status === "in_force" && <Action label="Pause" onClick={() => change.mutate("paused")} busy={change.isPending} />}
        {l.status === "paused" && <Action label="Resume" onClick={() => change.mutate("in_force")} busy={change.isPending} />}
        {["in_force", "paused"].includes(l.status) && <Action label="Retire" onClick={() => change.mutate("retired")} busy={change.isPending} />}
        <span className="text-xs text-slate-500">
          Handed to agents in {d.uses.apps} apps
          {Object.keys(d.uses.by_agent).length ? ` (${Object.entries(d.uses.by_agent).map(([a, n]) => `${a} ${n}`).join(", ")})` : ""}
        </span>
        {change.error && <span className="text-xs text-red-600">{String((change.error as Error).message)}</span>}
      </div>

      <section>
        <h3 className="text-xs font-semibold uppercase text-slate-500">Cause, walked upstream</h3>
        <p className="mt-1">{l.cause || "—"}</p>
        {l.evidence.walked && l.evidence.walked.length > 0 && (
          <ol className="mt-1 list-decimal pl-5 text-xs text-slate-600">
            {l.evidence.walked.map((w, i) => <li key={i}><b>{COMPONENT_SAID[w.component] ?? w.component}</b>: {w.finding}</li>)}
          </ol>
        )}
        <p className="mt-1 text-xs text-slate-500">Found by {l.evidence.cause_by === "model" ? "the proposer's model" : "rules"}. The reviewer is not shown this.</p>
      </section>

      <section>
        <h3 className="text-xs font-semibold uppercase text-slate-500">Proof</h3>
        <ul className="mt-1 text-xs">
          {(l.proof.checks ?? []).map((c) => <li key={c.check}>{c.passed ? "✓" : "✗"} {c.check}</li>)}
        </ul>
        {l.proof.pr && <p className="mt-1 text-xs">{l.proof.pr.ok ? `Pull request drafted: ${l.proof.pr.title}` : `Pull request refused: ${l.proof.pr.why}`}</p>}
        {d.pr && <pre className="mt-2 max-h-60 overflow-auto whitespace-pre-wrap rounded border bg-white p-2 text-xs dark:bg-slate-950">{d.pr}</pre>}
      </section>

      <section>
        <h3 className="text-xs font-semibold uppercase text-slate-500">The reviewer's calls</h3>
        <ul className="mt-1 space-y-2">
          {d.reviews.map((r) => (
            <li key={r.id} className="rounded border bg-white p-2 dark:bg-slate-950">
              <div className="text-xs text-slate-500">
                {r.at ? new Date(r.at).toLocaleString() : ""} · v{r.version} · {DECISION_SAID[r.decision] ?? r.decision}
                {r.confidence != null ? ` · ${Math.round(r.confidence * 100)}% sure` : ""}
                {r.model ? ` · ${r.model}` : r.stage === "overrule" ? " · by you" : " · by rules"}
              </div>
              <p className="mt-1">{r.reasons}</p>
            </li>
          ))}
        </ul>
      </section>

      {d.versions.length > 1 && (
        <section>
          <h3 className="text-xs font-semibold uppercase text-slate-500">Versions</h3>
          <ol className="mt-1 space-y-1 text-xs">
            {d.versions.map((v) => (
              <li key={v.version}>v{v.version} · {RUNG_SAID[v.rung] ?? v.rung} · {scopeSaid(v.scope)} — {v.statement}</li>
            ))}
          </ol>
        </section>
      )}
      {d.pattern && <p className="text-xs text-slate-500">From the pattern “{d.pattern.title}” ({d.pattern.apps} apps).</p>}
    </div>
  );
}

function Action({ label, onClick, busy }: { label: string; onClick: () => void; busy: boolean }) {
  return (
    <button type="button" onClick={onClick} disabled={busy} className="rounded border px-2 py-1 text-xs disabled:opacity-50">
      {label}
    </button>
  );
}
