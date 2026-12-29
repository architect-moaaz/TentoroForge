"use client";

// One setting (a step's or an agent's model or effort) tried on a share of builds; the better arm is kept.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { LearningTabs } from "@/components/admin/LearningTabs";
import { EXPERIMENT_SAID, type Experiment } from "@/lib/learning";

const MEASURE_SAID: Record<Experiment["measure"], string> = {
  repairs: "repairs per build",
  failed: "failed steps per build",
  cost: "cost per build",
};

export default function ExperimentsPage() {
  const qc = useQueryClient();
  const list = useQuery({
    queryKey: ["admin", "learning", "experiments"],
    queryFn: () => api.get<{ experiments: Experiment[] }>("/api/admin/learning/experiments"),
  });
  const [form, setForm] = useState({ setting: "node:page_design.model", today: "", trial: "", share: "0.1", measure: "repairs", budget: "20", minRuns: "10" });
  const [error, setError] = useState<string | null>(null);
  const start = useMutation({
    mutationFn: () => api.post("/api/admin/learning/experiments", {
      setting: form.setting.trim(),
      arms: [{ name: "today", value: form.today.trim() }, { name: "trial", value: form.trial.trim() }],
      share: Number(form.share), measure: form.measure, budget_usd: Number(form.budget), min_runs: Number(form.minRuns),
    }),
    onSuccess: () => { setError(null); void qc.invalidateQueries({ queryKey: ["admin", "learning", "experiments"] }); },
    onError: (e) => setError(e instanceof Error ? e.message : String(e)),
  });
  const stop = useMutation({
    mutationFn: (id: string) => api.post(`/api/admin/learning/experiments/${id}/stop`, {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin", "learning", "experiments"] }),
  });
  const field = (k: keyof typeof form, label: string, extra?: string) => (
    <label className="flex flex-col gap-0.5 text-xs">
      <span className="text-slate-500">{label}</span>
      <input aria-label={label} value={form[k]} onChange={(e) => setForm((f) => ({ ...f, [k]: e.target.value }))}
        className={`rounded border bg-transparent px-2 py-1 text-sm ${extra ?? ""}`} />
    </label>
  );

  return (
    <div className="max-w-6xl space-y-6 p-6">
      <LearningTabs />
      <div>
        <h1 className="text-xl font-semibold">Experiments</h1>
        <p className="text-sm text-slate-500">
          A build falls into one arm by its run, so every step of a build is in the same arm. When each arm has its builds,
          the arm clearly better than today&apos;s setting is kept for every build after. An experiment stops when its budget is spent.
        </p>
      </div>

      <section className="space-y-2 rounded-lg border p-4">
        <h2 className="font-medium">Try a setting</h2>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
          {field("setting", "Setting (node:<step>.model, agent:<agent>.effort…)", "font-mono")}
          {field("today", "Today's value")}
          {field("trial", "Value to try")}
          {field("share", "Share of builds (0–0.5)")}
          <label className="flex flex-col gap-0.5 text-xs">
            <span className="text-slate-500">Measured by</span>
            <select aria-label="Measured by" value={form.measure} onChange={(e) => setForm((f) => ({ ...f, measure: e.target.value }))}
              className="rounded border bg-transparent px-2 py-1 text-sm">
              {Object.entries(MEASURE_SAID).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          {field("budget", "Budget (USD)")}
          {field("minRuns", "Builds per arm before deciding")}
        </div>
        {error && <p className="text-sm text-rose-600">{error}</p>}
        <button type="button" onClick={() => start.mutate()} disabled={start.isPending || !form.today || !form.trial}
          className="rounded-md border px-3 py-1 text-sm disabled:opacity-60">Start</button>
      </section>

      <ul className="divide-y rounded-lg border">
        {(list.data?.experiments ?? []).map((x) => (
          <li key={x.id} className="space-y-1 px-4 py-2 text-sm">
            <div className="flex flex-wrap items-baseline gap-2">
              <span className="font-mono text-xs">{x.id}</span>
              <span className="font-medium">{x.setting}</span>
              <span>{EXPERIMENT_SAID[x.status]}</span>
              <span className="text-xs text-slate-500">
                {Math.round(x.share * 100)}% of builds · {MEASURE_SAID[x.measure]} · ${x.spent_usd.toFixed(2)} of ${x.budget_usd.toFixed(0)}
              </span>
              {x.status === "running" || x.status === "won" ? (
                <button type="button" onClick={() => stop.mutate(x.id)} className="ml-auto rounded border px-2 py-0.5 text-xs">Stop</button>
              ) : null}
            </div>
            <ul className="text-xs text-slate-500">
              {x.arms.map((a) => {
                const m = x.result.arms?.[a.name];
                return (
                  <li key={a.name}>
                    {x.result.winner === a.name ? "★ " : ""}{a.name}: {a.value}
                    {m && ` · ${m.builds} builds, ${m.repairs} repairs, ${m.failed} failed, $${m.cost.toFixed(2)}`}
                  </li>
                );
              })}
            </ul>
            {x.result.why && <p className="text-xs text-slate-500">{x.result.why}</p>}
          </li>
        ))}
        {list.data && list.data.experiments.length === 0 && <li className="px-4 py-2 text-sm text-slate-500">No experiment yet.</li>}
      </ul>
    </div>
  );
}
