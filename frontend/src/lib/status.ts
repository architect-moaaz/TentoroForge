// Forge's status page (backend services/status_page.py): what /api/status answers, and the words it is shown in.

export type PartState = "operational" | "down" | "unknown";
export type Overall = "operational" | "degraded" | "down" | "unknown";
export type NoticeState = "investigating" | "identified" | "monitoring" | "resolved";

export interface StatusDay { date: string; uptime: number | null }
export interface StatusPart { id: string; name: string; state: PartState; uptime: number | null; days: StatusDay[] }
export interface NoticeUpdate { at: string; state: NoticeState; body: string }
export interface Notice { id: string; title: string; state: NoticeState; at: string; resolved_at: string | null; updates: NoticeUpdate[] }
export interface StatusView { overall: Overall; components: StatusPart[]; notices: Notice[]; checked_at: number | null; since: number | null }

export const OVERALL_SAID: Record<Overall, string> = {
  operational: "Everything is working",
  degraded: "Some things are not working as they should",
  down: "Forge is not working right now",
  unknown: "Checks have not started yet",
};

export const PART_SAID: Record<PartState, string> = { operational: "Working", down: "Not working", unknown: "No recent check" };

export const NOTICE_SAID: Record<NoticeState, string> = {
  investigating: "Investigating", identified: "Cause found", monitoring: "Fixed, watching", resolved: "Resolved",
};

/** A day's bar colour: green from 99.9%, amber from 95%, red below, grey with no checks. */
export function dayTone(uptime: number | null): string {
  if (uptime == null) return "bg-slate-200 dark:bg-slate-800";
  if (uptime >= 99.9) return "bg-emerald-500";
  if (uptime >= 95) return "bg-amber-400";
  return "bg-red-500";
}

export const pct = (x: number | null) => (x == null ? "—" : `${x.toFixed(x >= 99.99 || x === 0 ? 0 : 2)}%`);
