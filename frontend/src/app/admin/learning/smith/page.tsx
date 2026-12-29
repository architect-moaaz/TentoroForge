"use client";

// How Smith is doing after the build: its turns by outcome and by part of the app, and what it has learned.
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { LearningTabs } from "@/components/admin/LearningTabs";
import { Counts, LessonList, Window } from "@/components/admin/LearningBits";
import { COMPONENT_SAID, ITERATION_SAID, type Lesson } from "@/lib/learning";

interface SmithView {
  turns: number;
  by_outcome: Record<string, number>;
  by_component: Record<string, { turns: number; accepted: number; failed: number }>;
  by_kind: Record<string, number>;
  corrections: number;
  fix_rate: number | null;
  lessons: Lesson[];
}

const OUTCOME_SAID: Record<string, string> = { accepted: "Changed the app", asked: "Asked first", failed: "Could not", open: "Still open" };

export default function LearningSmithPage() {
  const [days, setDays] = useState(30);
  const view = useQuery({
    queryKey: ["admin", "learning", "smith", days],
    queryFn: () => api.get<SmithView>(`/api/admin/learning/smith?days=${days}`),
  });
  const v = view.data;
  return (
    <div className="max-w-6xl space-y-6 p-6">
      <LearningTabs />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Smith</h1>
          <p className="text-sm text-slate-500">What people asked of Smith after the build, how it went, and the lessons Smith reads.</p>
        </div>
        <Window days={days} setDays={setDays} />
      </div>
      {v && (
        <>
          <div className="grid gap-3 sm:grid-cols-4">
            <Tile label="Turns" value={String(v.turns)} />
            <Tile label="Fix rate" value={v.fix_rate == null ? "—" : `${v.fix_rate}%`}
              hint="Changed the app, and no one said next it did not work" />
            <Tile label="Said it did not work" value={String(v.corrections)} />
            <Tile label="Lessons Smith reads" value={String(v.lessons.length)} />
          </div>
          <div className="grid gap-6 md:grid-cols-2">
            <Counts title="How turns ended" rows={v.by_outcome} said={OUTCOME_SAID} />
            <Counts title="What kind of change" rows={v.by_kind} said={ITERATION_SAID} />
          </div>
          <section>
            <h2 className="mb-2 font-medium">By part of the app</h2>
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-slate-500">
                <tr><th className="py-1">Part</th><th className="text-right">Turns</th><th className="text-right">Changed</th><th className="text-right">Could not</th></tr>
              </thead>
              <tbody className="divide-y">
                {Object.entries(v.by_component).sort((a, b) => b[1].turns - a[1].turns).map(([c, r]) => (
                  <tr key={c}>
                    <td className="py-1">{COMPONENT_SAID[c] ?? c}</td>
                    <td className="text-right tabular-nums">{r.turns}</td>
                    <td className="text-right tabular-nums">{r.accepted}</td>
                    <td className="text-right tabular-nums">{r.failed}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          <LessonList lessons={v.lessons} empty="No lesson is for Smith yet." />
        </>
      )}
    </div>
  );
}

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border p-3">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="text-2xl font-semibold tabular-nums">{value}</div>
      {hint && <div className="mt-1 text-xs text-slate-500">{hint}</div>}
    </div>
  );
}
