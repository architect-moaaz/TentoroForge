"use client";

// How Forge and Smith are learning: the measures, what the stream holds, and where in the app things go wrong.
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { api } from "@/lib/api";
import { LearningTabs } from "@/components/admin/LearningTabs";
import {
  COMPONENT_SAID, ITERATION_SAID, KIND_SAID, PATTERN_STATUS_SAID, TREND_SAID, showMeasure, trend,
  type LearningEvent, type LearningOverview, type Measure,
} from "@/lib/learning";

const WINDOWS = [7, 30, 90];

export default function AdminLearningPage() {
  const [days, setDays] = useState(30);
  const [kind, setKind] = useState<string | null>(null);
  const overview = useQuery({
    queryKey: ["admin", "learning", "overview", days],
    queryFn: () => api.get<LearningOverview>(`/api/admin/learning/overview?days=${days}`),
    refetchInterval: 60_000,
  });
  const feed = useQuery({
    queryKey: ["admin", "learning", "events", kind],
    queryFn: () => api.get<{ events: LearningEvent[] }>(
      `/api/admin/learning/events?limit=40${kind ? `&kind=${encodeURIComponent(kind)}` : ""}`),
    refetchInterval: 60_000,
  });
  const o = overview.data;

  return (
    <div className="max-w-6xl space-y-6 p-6">
      <LearningTabs />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Learning</h1>
          <p className="text-sm text-slate-500">
            What Forge and Smith learn from every build, every change and every error. Counts only, no app&apos;s data.
          </p>
        </div>
        <div className="inline-flex rounded-md border p-0.5" role="group" aria-label="Window">
          {WINDOWS.map((d) => (
            <button key={d} type="button" onClick={() => setDays(d)}
              className={`rounded px-3 py-1 text-sm ${d === days ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900" : "text-slate-600"}`}>
              {d} days
            </button>
          ))}
        </div>
      </div>

      {overview.isError && <p className="text-sm text-red-700">The overview could not be read.</p>}
      {!o && overview.isLoading && <p className="text-sm text-slate-500">Reading the stream…</p>}

      {o && (
        <>
          <section className="grid grid-cols-2 gap-3 md:grid-cols-5" aria-label="Measures">
            {o.measures.measures.map((m) => <MeasureTile key={m.key} m={m} />)}
          </section>

          <section className="grid gap-3 md:grid-cols-3">
            <Fact label="Events in the window" value={o.stream.events.toLocaleString()}
              hint={`${o.stream.apps} apps · ${o.stream.orgs} organisations${o.stream.waiting ? ` · ${o.stream.waiting} waiting` : ""}`} />
            {o.lessons && (
              <Fact label="Lessons in force" value={String(o.lessons.by_status.in_force ?? 0)}
                hint={`${o.lessons.waiting_for_you} waiting for you · ${o.lessons.reviewer_calls} reviewer calls in this window`} />
            )}
            <Fact label="Knowledge release in force" value={`#${o.release.current}`}
              hint={o.release.latest ? `${o.release.latest.lessons} lessons · ${o.release.latest.note ?? o.release.latest.rollout}` : "No release recorded yet"} />
            <Fact label="Organisations contributing" value={`${o.orgs.contributing} of ${o.orgs.total}`}
              hint="Their apps can support lessons for everyone. The rest help only themselves." />
          </section>

          <section className="rounded-lg border">
            <h2 className="border-b px-4 py-2 text-sm font-medium">By component</h2>
            {o.components.length === 0 ? (
              <p className="px-4 py-3 text-sm text-slate-500">Nothing recorded in this window yet.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-left text-xs text-slate-500">
                    <tr>
                      {["Component", "Steps", "Repairs", "Per step", "Failed", "Findings", "Runtime errors", "Recurring", "Smith turns", "Changes", "Spend"].map((h) => (
                        <th key={h} className="px-4 py-2 font-medium">{h}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {o.components.map((c) => (
                      <tr key={c.component} className="border-t">
                        <td className="px-4 py-2 font-medium">{COMPONENT_SAID[c.component] ?? c.component}</td>
                        <td className="px-4 py-2 tabular-nums">{c.steps}</td>
                        <td className="px-4 py-2 tabular-nums">{c.repairs}</td>
                        <td className="px-4 py-2 tabular-nums">{c.repairs_per_step ?? "—"}</td>
                        <td className="px-4 py-2 tabular-nums">{c.failures}</td>
                        <td className="px-4 py-2 tabular-nums">{c.review_findings}</td>
                        <td className="px-4 py-2 tabular-nums">{c.runtime_errors}</td>
                        <td className="px-4 py-2 tabular-nums">{c.recurring}</td>
                        <td className="px-4 py-2 tabular-nums">{c.smith_turns}</td>
                        <td className="px-4 py-2 tabular-nums">{c.commits}</td>
                        <td className="px-4 py-2 tabular-nums">${c.cost_usd.toFixed(2)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="grid gap-4 md:grid-cols-3">
            <div className="rounded-lg border md:col-span-2">
              <div className="flex items-center justify-between border-b px-4 py-2">
                <h2 className="text-sm font-medium">Patterns to learn from first</h2>
                <Link href="/admin/learning/patterns" className="text-xs text-slate-500 hover:text-slate-800">
                  {Object.entries(o.patterns.by_status).map(([s, n]) => `${n} ${(PATTERN_STATUS_SAID[s] ?? s).toLowerCase()}`).join(" · ") || "None yet"}
                </Link>
              </div>
              <ul className="divide-y text-sm">
                {o.patterns.top.map((p) => (
                  <li key={p.id} className="flex items-baseline justify-between gap-3 px-4 py-2">
                    <span>
                      {p.title || KIND_SAID[p.kind] || p.kind}
                      <span className="ml-2 text-xs text-slate-500">
                        {p.component ? COMPONENT_SAID[p.component] ?? p.component : ""} · {TREND_SAID[p.trend] ?? p.trend}
                      </span>
                    </span>
                    <span className="shrink-0 text-xs tabular-nums text-slate-500">{p.apps} apps · {p.events} events</span>
                  </li>
                ))}
                {o.patterns.top.length === 0 && <li className="px-4 py-3 text-slate-500">No candidates yet.</li>}
              </ul>
            </div>
            <div className="space-y-4">
              <div className="rounded-lg border">
                <h2 className="border-b px-4 py-2 text-sm font-medium">Where runtime errors come from</h2>
                <ul className="text-sm">
                  {o.upstream.slice(0, 6).map((u) => (
                    <li key={`${u.written_by}-${u.showed_as}`} className="flex justify-between px-4 py-1.5">
                      <span>{COMPONENT_SAID[u.written_by] ?? u.written_by}<span className="text-xs text-slate-500"> → {u.showed_as}</span></span>
                      <span className="tabular-nums text-slate-500">{u.errors}</span>
                    </li>
                  ))}
                  {o.upstream.length === 0 && <li className="px-4 py-3 text-slate-500">No runtime errors in the window.</li>}
                </ul>
              </div>
              <div className="rounded-lg border">
                <h2 className="border-b px-4 py-2 text-sm font-medium">Changes after the build, sorted</h2>
                <ul className="text-sm">
                  {Object.entries(o.iterations.by_kind).sort((a, b) => b[1] - a[1]).map(([k, n]) => (
                    <li key={k} className="flex justify-between px-4 py-1.5">
                      <span>{ITERATION_SAID[k] ?? k}</span><span className="tabular-nums text-slate-500">{n}</span>
                    </li>
                  ))}
                  {Object.keys(o.iterations.by_kind).length === 0 && <li className="px-4 py-3 text-slate-500">None sorted yet.</li>}
                </ul>
                {Object.keys(o.iterations.by).length > 0 && (
                  <p className="border-t px-4 py-1.5 text-xs text-slate-500">
                    Sorted by {Object.entries(o.iterations.by).map(([b, n]) => `${b} ${n}`).join(", ")}
                  </p>
                )}
              </div>
            </div>
          </section>

          <section className="grid gap-4 md:grid-cols-[16rem_1fr]">
            <div className="rounded-lg border">
              <h2 className="border-b px-4 py-2 text-sm font-medium">What the stream holds</h2>
              <ul className="text-sm">
                <li>
                  <button type="button" onClick={() => setKind(null)}
                    className={`flex w-full justify-between px-4 py-1.5 text-left ${kind === null ? "bg-slate-100 dark:bg-slate-800" : ""}`}>
                    <span>Everything</span><span className="tabular-nums text-slate-500">{o.stream.events}</span>
                  </button>
                </li>
                {Object.entries(o.stream.by_kind).sort((a, b) => b[1].events - a[1].events).map(([k, v]) => (
                  <li key={k}>
                    <button type="button" onClick={() => setKind(k)}
                      className={`flex w-full justify-between px-4 py-1.5 text-left ${kind === k ? "bg-slate-100 dark:bg-slate-800" : ""}`}>
                      <span>{KIND_SAID[k] ?? k}</span><span className="tabular-nums text-slate-500">{v.events}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
            <div className="rounded-lg border">
              <h2 className="border-b px-4 py-2 text-sm font-medium">{kind ? KIND_SAID[kind] ?? kind : "Latest events"}</h2>
              <ul className="divide-y text-sm">
                {(feed.data?.events ?? []).map((e) => <EventRow key={e.id} e={e} />)}
                {feed.data && feed.data.events.length === 0 && <li className="px-4 py-3 text-slate-500">None yet.</li>}
              </ul>
            </div>
          </section>
        </>
      )}
    </div>
  );
}

function MeasureTile({ m }: { m: Measure }) {
  const t = trend(m);
  const tone = t === "better" ? "text-emerald-700" : t === "worse" ? "text-red-700" : "text-slate-500";
  return (
    <div className="rounded-lg border p-3" title={m.about}>
      <div className="text-xs text-slate-500">{m.label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">{showMeasure(m, m.value)}</div>
      <div className={`text-xs ${tone}`}>
        {t === null ? "Not enough to compare" : t === "same" ? "Same as the window before" :
          `${t === "better" ? "Better" : "Worse"} than ${showMeasure(m, m.previous)} before`}
      </div>
    </div>
  );
}

function Fact({ label, value, hint }: { label: string; value: string; hint: string }) {
  return (
    <div className="rounded-lg border p-3">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 text-lg font-semibold">{value}</div>
      <div className="text-xs text-slate-500">{hint}</div>
    </div>
  );
}

function EventRow({ e }: { e: LearningEvent }) {
  const reason = (e.payload.reason ?? e.payload.message ?? e.payload.asked ?? e.payload.critic ?? "") as string;
  return (
    <li className="px-4 py-2">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="font-medium">
          {KIND_SAID[e.kind] ?? e.kind}
          {e.component && <span className="ml-2 text-xs font-normal text-slate-500">{COMPONENT_SAID[e.component] ?? e.component}</span>}
          {e.node && <span className="ml-2 font-mono text-xs font-normal text-slate-500">{e.node}</span>}
        </span>
        <span className="text-xs text-slate-500">
          {e.outcome ?? ""}{e.release ? ` · release #${e.release}` : ""}{e.at ? ` · ${new Date(e.at).toLocaleString()}` : ""}
        </span>
      </div>
      {reason && <p className="mt-0.5 line-clamp-2 text-slate-600">{reason}</p>}
    </li>
  );
}
