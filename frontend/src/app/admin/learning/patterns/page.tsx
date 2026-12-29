"use client";

// The same fault seen again, across apps: what to learn from first.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { LearningTabs } from "@/components/admin/LearningTabs";
import {
  COMPONENT_SAID, KIND_SAID, PATTERN_STATUS_SAID, TREND_SAID,
  type LearningEvent, type Pattern,
} from "@/lib/learning";

const STATUSES = ["", "candidate", "no_lesson", "in_force", "recurring_despite_lesson", "not_a_fault"];
const SORTS = [{ id: "apps", label: "Most apps" }, { id: "events", label: "Most events" }, { id: "recent", label: "Latest" }];

export default function LearningPatternsPage() {
  const qc = useQueryClient();
  const [component, setComponent] = useState("");
  const [status, setStatus] = useState("");
  const [sort, setSort] = useState("apps");
  const [open, setOpen] = useState<string | null>(null);
  const key = ["admin", "learning", "patterns", component, status, sort];
  const patterns = useQuery({
    queryKey: key,
    queryFn: () => api.get<{ patterns: Pattern[]; total: number }>(
      `/api/admin/learning/patterns?sort=${sort}${component ? `&component=${component}` : ""}${status ? `&status=${status}` : ""}`),
  });
  const recount = useMutation({
    mutationFn: () => api.post<{ patterns: number; candidates: number }>("/api/admin/learning/patterns/rebuild", {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin", "learning", "patterns"] }),
  });

  return (
    <div className="max-w-6xl space-y-4 p-6">
      <LearningTabs />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Patterns</h1>
          <p className="text-sm text-slate-500">
            The same fault, seen again. Three apps (or one runtime error with a stack trace) make it a candidate for a lesson.
          </p>
        </div>
        <button type="button" onClick={() => recount.mutate()} disabled={recount.isPending}
          className="rounded-md border px-3 py-1.5 text-sm disabled:opacity-50">
          {recount.isPending ? "Counting…" : "Count again now"}
        </button>
      </div>

      <div className="flex flex-wrap gap-2">
        <select aria-label="Component" value={component} onChange={(e) => setComponent(e.target.value)}
          className="rounded-md border bg-transparent px-2 py-1.5 text-sm">
          <option value="">Every component</option>
          {Object.entries(COMPONENT_SAID).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}
          className="rounded-md border bg-transparent px-2 py-1.5 text-sm">
          {STATUSES.map((s) => <option key={s} value={s}>{s ? PATTERN_STATUS_SAID[s] : "Any status"}</option>)}
        </select>
        <select aria-label="Sort" value={sort} onChange={(e) => setSort(e.target.value)}
          className="rounded-md border bg-transparent px-2 py-1.5 text-sm">
          {SORTS.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
        </select>
        {patterns.data && <span className="self-center text-sm text-slate-500">{patterns.data.total} patterns</span>}
      </div>

      <ul className="divide-y rounded-lg border">
        {(patterns.data?.patterns ?? []).map((p) => (
          <li key={p.id}>
            <button type="button" onClick={() => setOpen(open === p.id ? null : p.id)}
              className="grid w-full grid-cols-[1fr_auto] gap-2 px-4 py-3 text-left hover:bg-slate-50 dark:hover:bg-slate-900">
              <span>
                <span className="font-medium">{p.title || KIND_SAID[p.kind] || p.kind}</span>
                <span className="mt-0.5 block text-xs text-slate-500">
                  {KIND_SAID[p.kind] ?? p.kind}
                  {p.component ? ` · ${COMPONENT_SAID[p.component] ?? p.component}` : ""}
                  {p.node ? ` · ${p.node}` : ""}
                  {` · ${TREND_SAID[p.trend] ?? p.trend}`}
                  {p.last_seen ? ` · last ${new Date(p.last_seen).toLocaleDateString()}` : ""}
                </span>
              </span>
              <span className="text-right text-sm tabular-nums">
                <span className="block">{p.apps} apps · {p.orgs} orgs</span>
                <span className="block text-xs text-slate-500">{p.events} events · {PATTERN_STATUS_SAID[p.status] ?? p.status}</span>
              </span>
            </button>
            {open === p.id && <PatternDetail id={p.id} />}
          </li>
        ))}
        {patterns.data && patterns.data.patterns.length === 0 && (
          <li className="px-4 py-3 text-sm text-slate-500">No patterns here yet.</li>
        )}
      </ul>
    </div>
  );
}

function PatternDetail({ id }: { id: string }) {
  const qc = useQueryClient();
  const detail = useQuery({
    queryKey: ["admin", "learning", "pattern", id],
    queryFn: () => api.get<{ pattern: Pattern; events: LearningEvent[] }>(`/api/admin/learning/patterns/${id}`),
  });
  const mark = useMutation({
    mutationFn: (status: string) => api.post<Pattern>(`/api/admin/learning/patterns/${id}/status`, { status }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["admin", "learning", "patterns"] });
      qc.invalidateQueries({ queryKey: ["admin", "learning", "pattern", id] });
    },
  });
  const p = detail.data?.pattern;
  return (
    <div className="space-y-3 border-t bg-slate-50 px-4 py-3 text-sm dark:bg-slate-900">
      {p && (
        <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
          <span>First seen {p.first_seen ? new Date(p.first_seen).toLocaleString() : "—"}</span>
          <span>This week {p.events_week}, the week before {p.events_week_before}</span>
          <span>{p.contributing_orgs} of {p.orgs} organisations contribute</span>
          {p.has_stack && <span>Has a stack trace</span>}
          <span className="font-mono">{p.signature}</span>
          <span className="ml-auto flex gap-2">
            {p.status !== "not_a_fault" ? (
              <button type="button" className="rounded border px-2 py-1" disabled={mark.isPending}
                onClick={() => mark.mutate("not_a_fault")}>Not a fault</button>
            ) : (
              <button type="button" className="rounded border px-2 py-1" disabled={mark.isPending}
                onClick={() => mark.mutate("no_lesson")}>It is a fault</button>
            )}
          </span>
        </div>
      )}
      <ul className="space-y-2">
        {(detail.data?.events ?? []).map((e) => {
          const words = (e.payload.reason ?? e.payload.message ?? e.payload.critic ?? e.payload.error ?? "") as string;
          return (
            <li key={e.id} className="rounded border bg-white p-2 dark:bg-slate-950">
              <div className="text-xs text-slate-500">
                {e.at ? new Date(e.at).toLocaleString() : ""} · {e.app ?? "—"}{e.node ? ` · ${e.node}` : ""}
                {e.release ? ` · release #${e.release}` : ""}
              </div>
              {words && <p className="mt-1 whitespace-pre-wrap text-slate-700 dark:text-slate-300">{words}</p>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
