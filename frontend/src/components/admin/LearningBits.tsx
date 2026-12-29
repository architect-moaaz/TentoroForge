"use client";

// Small pieces the Learning pages share.
import { RUNG_SAID, scopeSaid, type Lesson } from "@/lib/learning";

export function LessonList({ lessons, empty }: { lessons: Lesson[]; empty: string }) {
  return (
    <section>
      <h2 className="mb-2 font-medium">Lessons</h2>
      <ul className="divide-y rounded-lg border">
        {lessons.map((l) => (
          <li key={l.id} className="px-4 py-2 text-sm">
            {l.statement}
            <span className="block text-xs text-slate-500">{l.id} · {RUNG_SAID[l.rung] ?? l.rung} · {scopeSaid(l.scope)}</span>
          </li>
        ))}
        {lessons.length === 0 && <li className="px-4 py-2 text-sm text-slate-500">{empty}</li>}
      </ul>
    </section>
  );
}

export function Counts({ title, rows, said }: { title: string; rows: Record<string, number>; said: Record<string, string> }) {
  const total = Object.values(rows).reduce((a, b) => a + b, 0) || 1;
  return (
    <section>
      <h2 className="mb-2 font-medium">{title}</h2>
      <ul className="space-y-1 text-sm">
        {Object.entries(rows).sort((a, b) => b[1] - a[1]).map(([k, n]) => (
          <li key={k} className="grid grid-cols-[10rem_1fr_3rem] items-center gap-2">
            <span>{said[k] ?? k}</span>
            <span className="h-2 rounded bg-slate-100 dark:bg-slate-800">
              <span className="block h-2 rounded bg-slate-500" style={{ width: `${(100 * n) / total}%` }} />
            </span>
            <span className="text-right tabular-nums">{n}</span>
          </li>
        ))}
        {Object.keys(rows).length === 0 && <li className="text-slate-500">None yet.</li>}
      </ul>
    </section>
  );
}

export function Window({ days, setDays }: { days: number; setDays: (d: number) => void }) {
  return (
    <div className="flex gap-1">
      {[7, 30, 90].map((d) => (
        <button key={d} type="button" onClick={() => setDays(d)}
          className={`rounded-md border px-2 py-1 text-sm ${days === d ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900" : ""}`}>
          {d} days
        </button>
      ))}
    </div>
  );
}
