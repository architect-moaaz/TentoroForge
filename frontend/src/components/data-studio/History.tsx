"use client";
// History in Explore (plan 2026-12-27, part 3): the records as they were at the end of a past day, what changed
// since a day, and one record's story across the days Data Studio kept.

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, History as Clock } from "lucide-react";
import { ApiError } from "@/lib/api";
import { daysAgo, show, studio2, type FieldMove, type StudioRecord } from "@/lib/data-studio";
import { Badge, btn, Busy, Dialog, Notice, Spinner } from "@/components/data-studio/kit";

const day = (d: string) => new Date(`${d}T12:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
const box = "h-8 rounded-md border border-ds-line bg-ds-paper px-2 text-sm tabular-nums text-ds-ink focus:outline-none focus-visible:ring-2 focus-visible:ring-ds-act";

export function useKept(orgId: string, record: StudioRecord) {
  return useQuery({ queryKey: ["studio-history", orgId, record.key], queryFn: () => studio2.historyDays(orgId, record.key),
    enabled: !record.combined, retry: false, staleTime: 60_000 });
}

function Moves({ fields }: { fields: FieldMove[] }) {
  return (
    <span className="flex flex-wrap gap-x-4 gap-y-1">
      {fields.map((c) => (
        <span key={c.field} className="inline-flex items-center gap-1.5">
          <span className="text-ds-ink-3">{c.label}</span>
          {"before" in c && <span className="line-through decoration-ds-ink-3/60">{show(c.before, undefined)}</span>}
          {"before" in c && <ArrowRight className="h-3 w-3 text-ds-ink-3" aria-label="became" />}
          <span className="font-medium text-ds-ink">{show(c.after, undefined)}</span>
        </span>
      ))}
    </span>
  );
}

/** Above the rows: "As at" a past day, and "What changed since". */
export function HistoryBar({ orgId, record, asAt, onAsAt }: {
  orgId: string; record: StudioRecord; asAt: string | null; onAsAt: (d: string | null) => void;
}) {
  const { data: kept } = useKept(orgId, record);
  const [since, setSince] = useState<string | null>(null);
  if (!kept?.first) return null;
  const earliest = kept.first;
  const latest = daysAgo(1);
  const can = earliest <= latest;
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-b border-ds-line px-4 py-2.5 text-[13px] text-ds-ink-2">
      <span className="inline-flex items-center gap-1.5"><Clock className="h-3.5 w-3.5" aria-hidden="true" />
        {can ? <>Kept every day since {day(earliest)}</> : <>Data Studio started keeping a copy each day today; from tomorrow you can look back.</>}
      </span>
      {can && (
        <>
          <label className="inline-flex items-center gap-2">Show it as at
            <input type="date" value={asAt ?? ""} min={earliest} max={latest} onChange={(e) => onAsAt(e.target.value || null)} className={box} aria-label="Show the records as at the end of" />
            {asAt && <button type="button" onClick={() => onAsAt(null)} className="font-medium text-ds-act hover:underline">Back to now</button>}
          </label>
          <button type="button" onClick={() => setSince(asAt ?? (daysAgo(7) < earliest ? earliest : daysAgo(7)))} className="font-medium text-ds-act hover:underline">What changed since…</button>
        </>
      )}
      {since && <Changes orgId={orgId} record={record} since={since} earliest={earliest} onSince={setSince} onClose={() => setSince(null)} />}
    </div>
  );
}

function Changes({ orgId, record, since, earliest, onSince, onClose }: {
  orgId: string; record: StudioRecord; since: string; earliest: string; onSince: (d: string) => void; onClose: () => void;
}) {
  const { data, isFetching, error } = useQuery({ queryKey: ["studio-history-changes", orgId, record.key, since],
    queryFn: () => studio2.historyChanges(orgId, record.key, since), retry: false });
  return (
    <Dialog title={`What changed in ${record.name.toLowerCase()} records`} onClose={onClose} width="max-w-3xl"
      footer={<button type="button" onClick={onClose} className={btn("secondary")}>Close</button>}>
      <label className="flex items-center gap-2 text-sm text-ds-ink-2">Since the end of
        <input type="date" value={since} min={earliest} max={daysAgo(1)} onChange={(e) => e.target.value && onSince(e.target.value)} className={box} />
        <Busy on={isFetching} />
      </label>
      {error && <Notice tone="bad">{error instanceof ApiError ? error.message : "It could not be worked out."}</Notice>}
      {!data && !error && <Spinner label="Comparing the two days" />}
      {data && (
        <div className="space-y-5">
          <p className="text-[15px] text-ds-ink">{data.words}</p>
          <div className="grid grid-cols-3 gap-3">
            {([["Added", data.added, "good"], ["Removed", data.removed, "bad"], ["Changed", data.changed, "warn"]] as const).map(([w, n, t]) => (
              <div key={w} className="rounded-xl border border-ds-line px-4 py-3">
                <p className="text-[13px] text-ds-ink-2">{w}</p>
                <p className={`text-2xl font-semibold tabular-nums ${n ? (t === "good" ? "text-ds-good" : t === "bad" ? "text-ds-bad" : "text-ds-ink") : "text-ds-ink-3"}`}>{n.toLocaleString()}</p>
              </div>
            ))}
          </div>
          {data.fields.length > 0 && (
            <div className="space-y-1.5">
              <p className="text-[13px] font-medium text-ds-ink-2">Which fields changed</p>
              {data.fields.map((f) => (
                <div key={f.field} className="flex items-center gap-3 text-sm">
                  <span className="w-36 truncate text-ds-ink">{f.label}</span>
                  <span className="h-2 flex-1 overflow-hidden rounded-full bg-ds-wash"><span className="block h-full rounded-full bg-ds-act" style={{ width: `${Math.max(4, (100 * f.count) / Math.max(1, data.changed))}%` }} /></span>
                  <span className="w-12 text-right tabular-nums text-ds-ink-2">{f.count.toLocaleString()}</span>
                </div>
              ))}
            </div>
          )}
          {data.sample.length > 0 && (
            <div className="max-h-64 overflow-auto rounded-xl border border-ds-line">
              <table className="w-full text-sm">
                <thead className="sticky top-0 bg-ds-wash text-left text-xs text-ds-ink-2"><tr><th className="px-3 py-2 font-semibold">Record</th><th className="px-3 py-2 font-semibold">What changed</th></tr></thead>
                <tbody className="divide-y divide-ds-line">
                  {data.sample.map((x) => (
                    <tr key={x.id}><td className="whitespace-nowrap px-3 py-2 font-medium text-ds-ink">{x.name || x.id}</td><td className="px-3 py-2 text-ds-ink-2"><Moves fields={x.fields} /></td></tr>
                  ))}
                </tbody>
              </table>
              {data.changed > data.sample.length && <p className="border-t border-ds-line px-3 py-2 text-xs text-ds-ink-3">The first {data.sample.length} of {data.changed.toLocaleString()} changed</p>}
            </div>
          )}
          {(data.added_sample.length > 0 || data.removed_sample.length > 0) && (
            <div className="grid gap-4 sm:grid-cols-2 text-sm">
              {data.added_sample.length > 0 && <div><p className="mb-1 text-[13px] font-medium text-ds-ink-2">Added</p><p className="text-ds-ink">{data.added_sample.map((x) => x.name || x.id).join(", ")}{data.added > data.added_sample.length ? "…" : ""}</p></div>}
              {data.removed_sample.length > 0 && <div><p className="mb-1 text-[13px] font-medium text-ds-ink-2">Removed</p><p className="text-ds-ink">{data.removed_sample.map((x) => x.name || x.id).join(", ")}{data.removed > data.removed_sample.length ? "…" : ""}</p></div>}
            </div>
          )}
          {data.read_since && data.read_since !== since && <p className="text-[13px] text-ds-ink-3">Data Studio kept no copy on that exact day, so this starts from {day(data.read_since)}.</p>}
        </div>
      )}
    </Dialog>
  );
}

/** One record across the days kept. */
export function Story({ orgId, record, id, name, onClose }: { orgId: string; record: StudioRecord; id: string; name: string; onClose: () => void }) {
  const { data, error } = useQuery({ queryKey: ["studio-story", orgId, record.key, id], queryFn: () => studio2.historyRecord(orgId, record.key, id), retry: false });
  return (
    <Dialog title={`${name}: its history`} onClose={onClose} width="max-w-2xl" footer={<button type="button" onClick={onClose} className={btn("secondary")}>Close</button>}>
      {error && <Notice tone="warn">{error instanceof ApiError ? error.message : "Its history could not be read."}</Notice>}
      {!data && !error && <Spinner />}
      {data && (
        <ol className="relative space-y-4 border-l border-ds-line pl-5">
          {[...data.steps].reverse().map((s, i) => (
            <li key={i} className="relative">
              <span className="absolute -left-[26px] top-1 h-3 w-3 rounded-full border-2 border-ds-paper bg-ds-act" aria-hidden="true" />
              <p className="flex items-center gap-2 text-[13px] text-ds-ink-2">
                <span className="font-medium text-ds-ink">{s.day === "now" ? "Now" : `By the end of ${day(s.day)}`}</span>
                {s.first && <Badge>As first kept</Badge>}{s.added && <Badge tone="good">Added</Badge>}{s.removed && <Badge tone="bad">Removed</Badge>}
              </p>
              {s.fields.length > 0 && <div className="mt-1 text-sm text-ds-ink-2"><Moves fields={s.fields} /></div>}
            </li>
          ))}
        </ol>
      )}
    </Dialog>
  );
}
