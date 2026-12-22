"use client";
// "Why did it change?" (plan 2026-12-22-data-studio-beyond.md part D): a number against its earlier period, split by
// each kind of thing in its record, the groups that moved it most first. Worked out by code over the person's rows.

import { useMutation } from "@tanstack/react-query";
import { HelpCircle } from "lucide-react";
import { ApiError } from "@/lib/api";
import { show, studio2, type Explanation } from "@/lib/data-studio";
import { btn, Busy, Notice } from "@/components/data-studio/kit";

/** Offered when a report counts or totals something over a period: there is an earlier one to set it beside. */
export function canExplain(q: { measures?: { aggregation?: string; as?: string | null; term?: string }[]; period?: { window?: string | null; range?: unknown } | null; columns?: string[] }): boolean {
  const m = q.measures?.[0];
  const p = q.period;
  return !!m && !q.columns?.length && !m.as && (m.aggregation === "count" || m.aggregation === "sum" || !!m.term)
    && !!p && ((!!p.window && p.window !== "all") || !!p.range);
}

export function Why({ orgId, query }: { orgId: string; query: Record<string, unknown> }) {
  const why = useMutation({ mutationFn: () => studio2.explain(orgId, query) });
  if (!why.data && !why.isError) {
    return (
      <button type="button" onClick={() => why.mutate()} disabled={why.isPending} className={btn("secondary", "sm")}>
        <Busy on={why.isPending}><HelpCircle className="h-3.5 w-3.5" aria-hidden="true" /></Busy>Why did it change?
      </button>
    );
  }
  if (why.isError) return <Notice tone="warn">{why.error instanceof ApiError ? why.error.message : "That can’t be worked out just now."}</Notice>;
  return <Explained e={why.data!} />;
}

function Explained({ e }: { e: Explanation }) {
  const sign = (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${show(Math.abs(v), e.kind)}`;
  return (
    <section aria-label="Why it changed" className="space-y-3 rounded-xl border border-ds-line bg-ds-wash/60 p-4">
      <p className="text-sm font-medium leading-relaxed text-ds-ink">{e.said}</p>
      {e.splits.filter((s) => s.groups.length).slice(0, 3).map((s) => {
        const big = Math.max(1, ...s.groups.map((g) => Math.abs(g.change)));
        return (
          <div key={s.label} className="space-y-1.5">
            <h4 className="text-xs font-semibold text-ds-ink-2">By {s.label.toLowerCase()}{s.share >= 0.5 ? ` · ${Math.round(Math.min(1, s.share) * 100)}% of the change from the top ${s.top.length > 1 ? "two" : "one"}` : ""}</h4>
            {s.groups.slice(0, 5).map((g) => (
              <div key={String(g.group)} className="grid grid-cols-[minmax(0,160px)_minmax(0,1fr)_auto] items-center gap-3 text-[13px]">
                <span className="truncate text-ds-ink-2">{show(g.group, "choice")}</span>
                <span className="relative h-3 rounded bg-ds-paper">
                  <span className="absolute inset-y-0 rounded" style={{ width: `${(Math.abs(g.change) / big) * 50}%`,
                    [g.change >= 0 ? "left" : "right"]: "50%", background: g.change >= 0 ? "var(--ds-good)" : "var(--ds-bad)" }} />
                  <span aria-hidden="true" className="absolute inset-y-0 left-1/2 w-px bg-ds-line" />
                </span>
                <span className="w-36 text-right tabular-nums text-ds-ink">{sign(g.change)} <span className="text-ds-ink-3">({show(g.before, e.kind)} → {show(g.now, e.kind)})</span></span>
              </div>
            ))}
          </div>
        );
      })}
    </section>
  );
}
