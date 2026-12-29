"use client";

// How well Forge hears what is asked: the changes after a build, by kind and by part, and the requirement ladder.
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Counts, LessonList, Window } from "@/components/admin/LearningBits";
import { LearningTabs } from "@/components/admin/LearningTabs";
import { COMPONENT_SAID, ITERATION_SAID, type Lesson } from "@/lib/learning";

interface RequirementsView {
  by_kind: Record<string, number>;
  by_component: Record<string, Record<string, number>>;
  gate_answers: number;
  commits: number;
  lessons: Lesson[];
}

const KINDS = ["misread", "unsaid", "taste", "changed_mind"];

export default function LearningRequirementsPage() {
  const [days, setDays] = useState(90);
  const view = useQuery({
    queryKey: ["admin", "learning", "requirements", days],
    queryFn: () => api.get<RequirementsView>(`/api/admin/learning/requirements?days=${days}`),
  });
  const v = view.data;
  return (
    <div className="max-w-6xl space-y-6 p-6">
      <LearningTabs />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Requirements</h1>
          <p className="text-sm text-slate-500">
            A misread or an unsaid need is Forge&apos;s to learn from; taste and a changed mind are the person&apos;s own.
            {v ? ` ${v.gate_answers} questions answered at the gates; ${v.commits} changes to app definitions.` : ""}
          </p>
        </div>
        <Window days={days} setDays={setDays} />
      </div>
      {v && (
        <>
          <Counts title="Changes after the build" rows={v.by_kind} said={ITERATION_SAID} />
          <section>
            <h2 className="mb-2 font-medium">By part of the app</h2>
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-slate-500">
                <tr><th className="py-1">Part</th>{KINDS.map((k) => <th key={k} className="text-right">{ITERATION_SAID[k]}</th>)}</tr>
              </thead>
              <tbody className="divide-y">
                {Object.entries(v.by_component).map(([c, row]) => (
                  <tr key={c}>
                    <td className="py-1">{COMPONENT_SAID[c] ?? c}</td>
                    {KINDS.map((k) => <td key={k} className="text-right tabular-nums">{row[k] ?? 0}</td>)}
                  </tr>
                ))}
                {Object.keys(v.by_component).length === 0 && (
                  <tr><td className="py-1 text-slate-500" colSpan={5}>None sorted yet.</td></tr>
                )}
              </tbody>
            </table>
          </section>
          <LessonList lessons={v.lessons} empty="No lesson on the requirement ladder yet." />
        </>
      )}
    </div>
  );
}
