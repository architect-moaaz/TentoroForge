"use client";

/**
 * What learning brings to the review before a build (services/learning/knowledge.gate_view):
 * what Forge took the app to be, with a way to correct it, and the questions and
 * defaults learned from apps like it, each with "Add this". A need the person's own
 * requirements already cover is shown as settled and never asked.
 */

import { useState } from "react";
import { Check, Pencil, Plus, Sparkles } from "lucide-react";
import { authFetch } from "@/lib/api";
import { cn } from "@/lib/utils";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:6500";

export type Facet = "type" | "domain" | "users" | "traits";
export const FACETS: { key: Facet; label: string }[] = [
  { key: "type", label: "Kind of app" },
  { key: "domain", label: "Industry" },
  { key: "users", label: "Used by" },
  { key: "traits", label: "Traits" },
];

export interface LearnedAsk {
  lesson: string;
  need: string | null;
  text: string;
  add?: string;
  why?: string;
  scope?: { level?: string };
}

export interface GateLearningView {
  profile: Record<Facet, string[]>;
  profile_said: string;
  confirmed: boolean;
  low_confidence: boolean;
  questions: LearnedAsk[];
  defaults: LearnedAsk[];
  settled: LearnedAsk[];
  release?: number | null;
  without_guidance: boolean;
  lessons_used?: { by_scope: Record<string, number>; count: number; references: number };
}

const words = (v: string) => v.replace(/_/g, " ");

export function GateLearning({
  projectId,
  view,
  onAdd,
  onChanged,
  className,
}: {
  projectId: string | null | undefined;
  view: GateLearningView;
  onAdd: (requirement: string) => void;
  onChanged: () => void;
  className?: string;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Record<Facet, string>>(() => ({
    type: view.profile.type.map(words).join(", "),
    domain: view.profile.domain.map(words).join(", "),
    users: view.profile.users.map(words).join(", "),
    traits: view.profile.traits.map(words).join(", "),
  }));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [added, setAdded] = useState<Set<string>>(new Set());

  const save = async () => {
    if (!projectId) return;
    setSaving(true);
    setError(null);
    const body = Object.fromEntries(
      FACETS.map(({ key }) => [key, draft[key].split(",").map((s) => s.trim()).filter(Boolean)]),
    );
    try {
      const res = await authFetch(`${API_BASE}/api/projects/${projectId}/profile`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error((await res.json().catch(() => ({})))?.detail ?? `HTTP ${res.status}`);
      setEditing(false);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  const asks = [
    ...view.questions.map((q) => ({ ...q, kind: "question" as const })),
    ...view.defaults.map((q) => ({ ...q, kind: "default" as const })),
  ];

  return (
    <section className={cn("overflow-hidden rounded-lg border bg-background", className)} aria-label="What Forge learned">
      <header className="flex items-center gap-2 border-b px-3 py-1.5">
        <Sparkles className="h-3.5 w-3.5 text-primary" />
        <span className="text-xs font-semibold">From apps like this</span>
        {view.lessons_used && (
          <span className="ml-auto font-mono text-[11px] text-muted-foreground tabular-nums">
            {view.lessons_used.count} lessons · release {view.release ?? "–"}
          </span>
        )}
      </header>
      <div className="space-y-2 p-3 text-xs">
        {!editing ? (
          <div className="flex items-start gap-2">
            <p className="flex-1">
              {view.profile_said ? (
                <>
                  Forge reads this as <span className="font-medium">{view.profile_said}</span>.
                  {view.confirmed && <span className="text-muted-foreground"> You said so.</span>}
                </>
              ) : (
                <span className="text-muted-foreground">Forge has not yet read what kind of app this is.</span>
              )}
            </p>
            <button
              type="button"
              onClick={() => setEditing(true)}
              className="inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] hover:bg-muted"
            >
              <Pencil className="h-3 w-3" /> Correct
            </button>
          </div>
        ) : (
          <div className="space-y-1.5">
            {FACETS.map(({ key, label }) => (
              <label key={key} className="flex items-center gap-2">
                <span className="w-20 shrink-0 text-muted-foreground">{label}</span>
                <input
                  aria-label={label}
                  value={draft[key]}
                  onChange={(e) => setDraft((d) => ({ ...d, [key]: e.target.value }))}
                  className="min-w-0 flex-1 rounded border bg-background px-2 py-1"
                />
              </label>
            ))}
            {error && <p className="text-rose-600">{error}</p>}
            <div className="flex justify-end gap-1.5">
              <button type="button" onClick={() => setEditing(false)} className="rounded border px-2 py-0.5">
                Cancel
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => void save()}
                className="rounded bg-primary px-2 py-0.5 text-primary-foreground disabled:opacity-50"
              >
                {saving ? "Saving…" : "Save"}
              </button>
            </div>
          </div>
        )}

        {view.without_guidance ? (
          <p className="text-muted-foreground">Built without learned guidance: nothing learned applies yet.</p>
        ) : view.low_confidence ? (
          <p className="text-amber-700 dark:text-amber-300">
            Forge is not sure what kind of app this is, so it uses only what holds for every app and for your
            organisation. Correct it to use what was learned from apps like this one.
          </p>
        ) : null}

        {asks.length > 0 && (
          <ul className="divide-y rounded border">
            {asks.map((q) => {
              const done = added.has(q.lesson);
              return (
                <li key={q.lesson} className="flex items-start gap-2 px-2 py-1.5">
                  <p className="flex-1">
                    {q.text}
                    <span className="ml-1 text-muted-foreground">
                      {q.kind === "default" ? "· usually included" : "· often asked for later"}
                    </span>
                  </p>
                  <button
                    type="button"
                    disabled={done || !q.add}
                    onClick={() => {
                      if (!q.add) return;
                      setAdded((s) => new Set(s).add(q.lesson));
                      onAdd(q.add);
                    }}
                    className="inline-flex shrink-0 items-center gap-1 rounded border px-2 py-0.5 text-[11px] hover:bg-muted disabled:opacity-60"
                  >
                    {done ? <Check className="h-3 w-3" /> : <Plus className="h-3 w-3" />}
                    {done ? "Asked" : "Add this"}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
        {view.settled.length > 0 && (
          <p className="text-muted-foreground">
            Already in your requirements: {view.settled.map((s) => s.need?.replace(/_/g, " ") ?? s.text).join(", ")}.
          </p>
        )}
      </div>
    </section>
  );
}
