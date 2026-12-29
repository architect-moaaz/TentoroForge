"use client";

// The learning reviewer's work, in full: its record, its bar, what it sent you, and every call it made.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { LearningTabs } from "@/components/admin/LearningTabs";
import { DECISION_SAID, WHY_SENT_SAID, type Review } from "@/lib/learning";

interface Bar {
  version: number;
  created_at: string | null;
  criteria: Record<string, unknown>;
  change: string;
  status: string;
  note: string | null;
}

interface ReviewerView {
  record: {
    decisions: number; by_decision: Record<string, number>; accepted: number; undone: number;
    accuracy: number | null; sent_to_owner: number; waiting: number;
    calibration: Record<string, { accepted: number; undone: number }>;
  };
  criteria: { version: number; criteria: Record<string, unknown> };
  criteria_versions: Bar[];
  waiting: Review[];
  calls: Review[];
  models: { reviewer: string };
}

const BAR_SAID: Record<string, string> = {
  min_confidence: "Least confidence to decide alone",
  apps_for_a_lesson: "Apps a lesson needs",
  orgs_above_one_org: "Organisations a lesson for everyone needs",
  require_proof: "A lesson needs proof",
  owner_areas: "Always yours",
};

export default function LearningReviewerPage() {
  const qc = useQueryClient();
  const [days, setDays] = useState(30);
  const view = useQuery({
    queryKey: ["admin", "learning", "reviewer", days],
    queryFn: () => api.get<ReviewerView>(`/api/admin/learning/reviewer?days=${days}`),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["admin", "learning"] });
  const decide = useMutation({
    mutationFn: ({ id, accept }: { id: string; accept: boolean }) =>
      api.post(`/api/admin/learning/reviews/${id}/owner`, { accept }),
    onSuccess: refresh,
  });
  const decideBar = useMutation({
    mutationFn: ({ version, accept }: { version: number; accept: boolean }) =>
      api.post(`/api/admin/learning/criteria/${version}/decide`, { accept }),
    onSuccess: refresh,
  });
  const v = view.data;
  const r = v?.record;
  const waitingBars = (v?.criteria_versions ?? []).filter((b) => b.status === "waiting_for_owner");

  return (
    <div className="max-w-6xl space-y-6 p-6">
      <LearningTabs />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Reviewer</h1>
          <p className="text-sm text-slate-500">
            It decides each lesson from the evidence and the proof, never from the proposer&apos;s argument.
            The hard rules come first and cannot be argued past. {v ? `Model: ${v.models.reviewer}.` : ""}
          </p>
        </div>
        <div className="flex gap-1">
          {[7, 30, 90].map((d) => (
            <button key={d} type="button" onClick={() => setDays(d)}
              className={`rounded-md border px-2 py-1 text-sm ${days === d ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900" : ""}`}>
              {d} days
            </button>
          ))}
        </div>
      </div>

      {r && (
        <div className="grid gap-3 sm:grid-cols-4">
          <Tile label="Calls" value={String(r.decisions)} hint={Object.entries(r.by_decision).map(([k, n]) => `${DECISION_SAID[k] ?? k} ${n}`).join(" · ") || "None yet"} />
          <Tile label="Right, so far" value={r.accuracy == null ? "—" : `${Math.round(r.accuracy * 100)}%`}
            hint={`${r.undone} of ${r.accepted} accepted later rolled back, reworked or overruled`} />
          <Tile label="Sent to you" value={String(r.sent_to_owner)} hint={`${r.waiting} waiting now`} />
          <Tile label="Its bar" value={`v${v?.criteria.version}`} hint="Stricter goes in alone; looser waits for you" />
        </div>
      )}

      {(v?.waiting.length ?? 0) + waitingBars.length > 0 && (
        <section className="space-y-2">
          <h2 className="font-medium">Waiting for you</h2>
          <ul className="space-y-2">
            {v!.waiting.map((w) => (
              <li key={w.id} className="rounded-lg border border-amber-300 p-3 text-sm">
                <div className="text-xs text-slate-500">
                  {w.lesson_id} v{w.version} · sent because {WHY_SENT_SAID[w.why_sent ?? ""] ?? w.why_sent}
                  {w.relied_on?.would_have ? ` · it would have said: ${DECISION_SAID[String(w.relied_on.would_have)] ?? w.relied_on.would_have}` : ""}
                </div>
                <p className="mt-1">{w.reasons}</p>
                <div className="mt-2 flex gap-2">
                  <button type="button" className="rounded border px-2 py-1 text-xs" disabled={decide.isPending}
                    onClick={() => decide.mutate({ id: w.id, accept: true })}>Put it in force</button>
                  <button type="button" className="rounded border px-2 py-1 text-xs" disabled={decide.isPending}
                    onClick={() => decide.mutate({ id: w.id, accept: false })}>Reject it</button>
                </div>
              </li>
            ))}
            {waitingBars.map((b) => (
              <li key={b.version} className="rounded-lg border border-amber-300 p-3 text-sm">
                <div className="text-xs text-slate-500">A looser bar, v{b.version}</div>
                <BarList criteria={b.criteria} />
                {b.note && <p className="mt-1 text-xs">{b.note}</p>}
                <div className="mt-2 flex gap-2">
                  <button type="button" className="rounded border px-2 py-1 text-xs" disabled={decideBar.isPending}
                    onClick={() => decideBar.mutate({ version: b.version, accept: true })}>Loosen it</button>
                  <button type="button" className="rounded border px-2 py-1 text-xs" disabled={decideBar.isPending}
                    onClick={() => decideBar.mutate({ version: b.version, accept: false })}>Keep the bar</button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {v && (
        <section className="space-y-2">
          <h2 className="font-medium">Its bar now</h2>
          <BarList criteria={v.criteria.criteria} />
        </section>
      )}

      <section className="space-y-2">
        <h2 className="font-medium">Every call</h2>
        <ul className="space-y-2">
          {(v?.calls ?? []).map((c) => <Call key={c.id} call={c} onDone={refresh} />)}
          {v && v.calls.length === 0 && <li className="text-sm text-slate-500">No calls in this window.</li>}
        </ul>
      </section>
    </div>
  );
}

function Call({ call, onDone }: { call: Review; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const overrule = useMutation({
    mutationFn: () => api.post(`/api/admin/learning/reviews/${call.id}/overrule`, {}),
    onSuccess: onDone,
  });
  const canOverrule = call.stage !== "overrule" && call.outcome !== "overruled" && ["accept", "accept_narrower", "reject"].includes(call.decision);
  return (
    <li className="rounded-lg border p-3 text-sm">
      <button type="button" onClick={() => setOpen(!open)} className="w-full text-left">
        <span className="font-medium">{DECISION_SAID[call.decision] ?? call.decision}</span>
        <span className="text-slate-500">
          {" "}· {call.lesson_id} v{call.version} · {call.stage.replace("_", " ")}
          {call.confidence != null ? ` · ${Math.round(call.confidence * 100)}% sure` : ""}
          {call.outcome ? ` · ${call.outcome.replace("_", " ")}` : ""}
          {call.at ? ` · ${new Date(call.at).toLocaleString()}` : ""}
        </span>
        <span className="mt-1 block">{call.reasons}</span>
      </button>
      {open && (
        <div className="mt-2 grid gap-3 text-xs sm:grid-cols-2">
          <div>
            <h3 className="font-semibold uppercase text-slate-500">What it checked</h3>
            <ul>{call.checked.map((c, i) => <li key={i}>{c.passed ? "✓" : "✗"} {c.item}</li>)}</ul>
          </div>
          <div>
            <h3 className="font-semibold uppercase text-slate-500">The hard rules</h3>
            <ul>{call.hard_rules.map((h) => <li key={h.rule}>{h.passed ? "✓" : "✗"} {h.rule.replaceAll("_", " ")}: {h.detail}</li>)}</ul>
          </div>
          <div className="sm:col-span-2 text-slate-500">
            Relied on {Array.isArray(call.relied_on?.evidence) ? (call.relied_on.evidence as unknown[]).length : 0} events
            and the proof · bar v{call.criteria_version ?? "—"} · {call.model ?? "rules"}
          </div>
          {canOverrule && (
            <div className="sm:col-span-2">
              <button type="button" className="rounded border px-2 py-1" disabled={overrule.isPending}
                onClick={() => overrule.mutate()}>
                {call.decision === "reject" ? "Overrule: put it in force" : "Overrule: retire it"}
              </button>
              {overrule.error && <span className="ml-2 text-red-600">{String((overrule.error as Error).message)}</span>}
            </div>
          )}
        </div>
      )}
    </li>
  );
}

function BarList({ criteria }: { criteria: Record<string, unknown> }) {
  return (
    <dl className="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-2">
      {Object.entries(criteria).map(([k, val]) => (
        <div key={k} className="flex justify-between gap-2 border-b py-1">
          <dt className="text-slate-500">{BAR_SAID[k] ?? k}</dt>
          <dd className="text-right">{Array.isArray(val) ? val.map(String).map((s) => s.replaceAll("_", " ")).join(", ") : String(val)}</dd>
        </div>
      ))}
    </dl>
  );
}

function Tile({ label, value, hint }: { label: string; value: string; hint: string }) {
  return (
    <div className="rounded-lg border p-3">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="text-2xl font-semibold tabular-nums">{value}</div>
      <div className="mt-1 text-xs text-slate-500">{hint}</div>
    </div>
  );
}
