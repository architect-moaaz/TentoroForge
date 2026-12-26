"use client";

// Forge's status page: open to anyone, no sign-in. Each part's state now, its uptime by day for ninety days, and
// what is being done when something is wrong (backend services/status_page.py).
import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, CircleHelp, XCircle } from "lucide-react";
import { api } from "@/lib/api";
import { NOTICE_SAID, OVERALL_SAID, PART_SAID, dayTone, pct, type StatusView } from "@/lib/status";
import { cn } from "@/lib/utils";

const BANNER = {
  operational: "border-emerald-200 bg-emerald-50 text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200",
  degraded: "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200",
  down: "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200",
  unknown: "border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300",
} as const;

const ICON = { operational: CheckCircle2, degraded: AlertTriangle, down: XCircle, unknown: CircleHelp } as const;

export default function StatusPage() {
  const [view, setView] = useState<StatusView | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let live = true;
    const load = () => api.get<StatusView>("/api/status")
      .then((v) => { if (live) { setView(v); setFailed(false); } })
      .catch(() => { if (live) setFailed(true); });
    load();
    const t = setInterval(load, 60_000);
    return () => { live = false; clearInterval(t); };
  }, []);

  const overall = failed ? "down" : view?.overall ?? "unknown";
  const Icon = ICON[overall];

  return (
    <main className="mx-auto max-w-3xl px-6 py-12">
      <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-white">Forge status</h1>

      <div className={cn("mt-6 flex items-center gap-3 rounded-xl border px-5 py-4", BANNER[overall])} data-status-overall={overall}>
        <Icon className="h-5 w-5 shrink-0" />
        <p className="font-medium">{failed ? "Forge can't be reached right now" : view ? OVERALL_SAID[view.overall] : "Reading…"}</p>
      </div>
      {view?.checked_at && (
        <p className="mt-2 text-xs text-slate-500">Last checked {new Date(view.checked_at * 1000).toLocaleTimeString()}</p>
      )}

      {view && view.notices.length > 0 && (
        <section className="mt-8 space-y-4">
          {view.notices.map((n) => (
            <article key={n.id} className="rounded-xl border p-5">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="font-semibold text-slate-900 dark:text-white">{n.title}</h2>
                <span className={cn("rounded px-2 py-0.5 text-xs", n.state === "resolved"
                  ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
                  : "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300")}>{NOTICE_SAID[n.state]}</span>
              </div>
              <ol className="mt-3 space-y-2 text-sm">
                {[...n.updates].reverse().map((u, i) => (
                  <li key={i}>
                    <span className="font-medium">{NOTICE_SAID[u.state]}</span>
                    <span className="ml-2 text-xs text-slate-500">{new Date(u.at).toLocaleString()}</span>
                    {u.body && <p className="mt-0.5 text-slate-600 dark:text-slate-400">{u.body}</p>}
                  </li>
                ))}
              </ol>
            </article>
          ))}
        </section>
      )}

      <section className="mt-8 divide-y rounded-xl border">
        {(view?.components ?? []).map((c) => (
          <div key={c.id} className="space-y-2 px-5 py-4" data-status-part={c.id}>
            <div className="flex items-baseline justify-between gap-2">
              <h3 className="font-medium text-slate-900 dark:text-white">{c.name}</h3>
              <span className={cn("text-sm", c.state === "operational" ? "text-emerald-700 dark:text-emerald-400"
                : c.state === "down" ? "text-red-700 dark:text-red-400" : "text-slate-500")}>{PART_SAID[c.state]}</span>
            </div>
            <div className="flex h-8 gap-px" role="img" aria-label={`${c.name}: ${pct(c.uptime)} up over ${c.days.length} days`}>
              {c.days.map((d) => (
                <span key={d.date} className={cn("flex-1 rounded-[1px]", dayTone(d.uptime))}
                  title={`${d.date}: ${d.uptime == null ? "no checks" : pct(d.uptime) + " up"}`} />
              ))}
            </div>
            <div className="flex justify-between text-xs text-slate-500">
              <span>{c.days.length} days ago</span>
              <span>{pct(c.uptime)} up</span>
              <span>Today</span>
            </div>
          </div>
        ))}
      </section>
    </main>
  );
}
