"use client";

// Kinds of app × industries: how many apps in each cell and how many lessons hold there.
// A cell opens to what was learned for it, and whether later apps there needed fewer corrections.
import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { LearningTabs } from "@/components/admin/LearningTabs";
import { RUNG_SAID, SCOPE_SAID, words, type CellDetail, type KnowledgeMap } from "@/lib/learning";

function Curve({ points }: { points: CellDetail["curve"] }) {
  if (points.length < 2) return null;
  const w = 320;
  const h = 96;
  const max = Math.max(1, ...points.map((p) => p.rounds));
  const x = (i: number) => 8 + (i * (w - 16)) / (points.length - 1);
  const y = (r: number) => h - 14 - (r / max) * (h - 28);
  const line = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.rounds).toFixed(1)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="h-24 w-full max-w-sm" role="img"
      aria-label={`Rounds of corrections by build order: ${points.map((p) => p.rounds).join(", ")}`}>
      <line x1={8} x2={w - 8} y1={h - 14} y2={h - 14} className="stroke-slate-200 dark:stroke-slate-700" />
      <path d={line} fill="none" strokeWidth={2} className="stroke-slate-800 dark:stroke-slate-200" />
      {points.map((p, i) => (
        <circle key={p.n} cx={x(i)} cy={y(p.rounds)} r={3} className="fill-slate-800 dark:fill-slate-200">
          <title>{`App ${p.n}: ${p.rounds} rounds`}</title>
        </circle>
      ))}
      <text x={8} y={h - 2} className="fill-slate-500 text-[9px]">first app</text>
      <text x={w - 8} y={h - 2} textAnchor="end" className="fill-slate-500 text-[9px]">latest</text>
    </svg>
  );
}

function Cell({ type, domain }: { type: string; domain: string }) {
  const q = useQuery({
    queryKey: ["admin", "learning", "map", type, domain],
    queryFn: () =>
      api.get<CellDetail>(`/api/admin/learning/map/cell?type=${encodeURIComponent(type)}&domain=${encodeURIComponent(domain)}`),
  });
  const c = q.data;
  if (!c) return <p className="text-sm text-slate-500">{q.isError ? "Could not read this cell." : "Reading…"}</p>;
  const scoped = Object.entries(c.lessons);
  return (
    <div className="space-y-4">
      <div>
        <h2 className="font-medium">{c.said}</h2>
        <p className="text-sm text-slate-500">
          {c.apps} apps from {c.orgs} organisations · {c.platform_lessons} lessons for every app also apply
        </p>
      </div>
      <section className="space-y-1">
        <h3 className="text-sm font-medium">Learning curve</h3>
        <Curve points={c.curve} />
        <p className="text-xs text-slate-500">{c.curve_said}</p>
      </section>
      <section className="space-y-1">
        <h3 className="text-sm font-medium">Lessons for apps like these</h3>
        {scoped.length === 0 && <p className="text-sm text-slate-500">None yet beyond the ones for every app.</p>}
        {scoped.map(([level, rows]) => (
          <div key={level}>
            <p className="text-xs font-medium text-slate-500">{SCOPE_SAID[level] ?? level}</p>
            <ul className="list-disc pl-5 text-sm">
              {rows.map((l) => (
                <li key={l.lesson}>
                  {l.statement} <span className="text-xs text-slate-500">· {l.lesson} · {RUNG_SAID[l.rung] ?? l.rung}</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </section>
      {c.questions.length > 0 && (
        <section className="space-y-1">
          <h3 className="text-sm font-medium">Asked at the review before a build</h3>
          <ul className="list-disc pl-5 text-sm">
            {c.questions.map((x) => <li key={x.lesson}>{x.text}</li>)}
          </ul>
        </section>
      )}
      {c.users.length > 0 && (
        <p className="text-sm"><span className="font-medium">Used by:</span>{" "}
          {c.users.map((u) => `${words(u.value)} (${u.apps})`).join(", ")}</p>
      )}
      {c.app_list.length > 0 && (
        <section className="space-y-1">
          <h3 className="text-sm font-medium">Apps here</h3>
          <p className="flex flex-wrap gap-x-3 gap-y-1 text-sm">
            {c.app_list.map((a) => (
              <Link key={a.project_id} href={`/admin/learning/apps/${a.project_id}`} className="font-mono text-xs underline">
                {a.app ?? a.project_id.slice(0, 8)}{a.confirmed ? " ✓" : ""}
              </Link>
            ))}
          </p>
        </section>
      )}
      <section className="space-y-1">
        <h3 className="text-sm font-medium">Reference patterns</h3>
        {c.references.length === 0 && <p className="text-sm text-slate-500">None yet: a shape needs three organisations.</p>}
        <ul className="divide-y rounded-lg border text-sm">
          {c.references.map((r) => (
            <li key={r.key} className="px-3 py-1.5">
              {r.title}
              <span className="block text-xs text-slate-500">
                {words(r.component)} · {r.orgs} organisations, {r.apps} apps
                {r.accepted_rate != null && ` · kept as first built in ${Math.round(r.accepted_rate * 100)}%`}
              </span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

export default function KnowledgeMapPage() {
  const qc = useQueryClient();
  const map = useQuery({
    queryKey: ["admin", "learning", "map"],
    queryFn: () => api.get<KnowledgeMap>("/api/admin/learning/map"),
  });
  const decide = useMutation({
    mutationFn: (b: { kind: string; value: string; decision: "approved" | "refused" }) =>
      api.post("/api/admin/learning/taxonomy", b),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin", "learning", "map"] }),
  });
  const [open, setOpen] = useState<{ type: string; domain: string } | null>(null);
  const m = map.data;
  const at = new Map((m?.cells ?? []).map((c) => [`${c.type}|${c.domain}`, c]));
  const top = Math.max(1, ...(m?.cells ?? []).map((c) => c.apps));
  const types = (m?.types ?? []).slice(0, 14);
  const domains = (m?.domains ?? []).slice(0, 12);

  return (
    <div className="max-w-6xl space-y-6 p-6">
      <LearningTabs />
      <div>
        <h1 className="text-xl font-semibold">Knowledge map</h1>
        <p className="text-sm text-slate-500">
          What kind of app each one is, read from its Blueprint or said by the person. A lesson holds where the apps it
          came from had that in common; a new app of the same kind is given it. {m && `${m.apps} apps read · ${m.platform_lessons} lessons for every app.`}
        </p>
      </div>

      {m && m.cells.length === 0 && <p className="text-sm text-slate-500">No app has been read yet.</p>}
      {m && m.cells.length > 0 && (
        <div className="overflow-x-auto rounded-lg border">
          <table className="text-xs">
            <thead>
              <tr>
                <th className="sticky left-0 bg-white px-2 py-1 text-left font-medium dark:bg-slate-950">Kind of app</th>
                {domains.map((d) => <th key={d} className="px-2 py-1 text-left font-medium">{words(d)}</th>)}
              </tr>
            </thead>
            <tbody>
              {types.map((t) => (
                <tr key={t} className="border-t">
                  <th className="sticky left-0 bg-white px-2 py-1 text-left font-medium dark:bg-slate-950">{words(t)}</th>
                  {domains.map((d) => {
                    const c = at.get(`${t}|${d}`);
                    if (!c) return <td key={d} className="px-2 py-1" />;
                    const on = open?.type === t && open?.domain === d;
                    return (
                      <td key={d} className="p-0.5">
                        <button type="button" onClick={() => setOpen({ type: t, domain: d })}
                          aria-pressed={on}
                          title={`${c.apps} apps, ${c.lessons} lessons`}
                          style={{ opacity: 0.35 + (0.65 * c.apps) / top }}
                          className={`w-full rounded px-2 py-1 text-left tabular-nums ${on ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900" : "bg-slate-200 dark:bg-slate-800"}`}>
                          {c.apps}{c.lessons > 0 && <span className="ml-1 text-[10px]">· {c.lessons}L</span>}
                        </button>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="text-xs text-slate-500">Each cell: apps, and lessons that hold there (L). Click a cell to open it.</p>

      {open && <Cell type={open.type} domain={open.domain} />}

      {m && m.taxonomy.proposed.length > 0 && (
        <section className="space-y-2">
          <h2 className="font-medium">Terms Forge met and proposes</h2>
          <p className="text-sm text-slate-500">A kind of app or industry the vocabulary did not have. Keep it, or refuse it.</p>
          <ul className="divide-y rounded-lg border text-sm">
            {m.taxonomy.proposed.map((t) => (
              <li key={`${t.kind}:${t.value}`} className="flex items-center gap-3 px-3 py-1.5">
                <span className="flex-1">{t.label} <span className="text-xs text-slate-500">· {t.kind} · from {t.from} apps</span></span>
                <button type="button" className="rounded border px-2 py-0.5 text-xs"
                  onClick={() => decide.mutate({ kind: t.kind, value: t.value, decision: "approved" })}>Keep</button>
                <button type="button" className="rounded border px-2 py-0.5 text-xs"
                  onClick={() => decide.mutate({ kind: t.kind, value: t.value, decision: "refused" })}>Refuse</button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
