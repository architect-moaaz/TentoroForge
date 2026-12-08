"use client";
// Export a report or board — PDF, PNG, Excel, CSV, PowerPoint — and send it on a schedule (spec §10).

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Loader2, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { download, FORMATS, studio2 } from "@/lib/data-studio";

export function ExportMenu({ orgId, itemId, name, filters, period, canSchedule, onClose }: {
  orgId: string; itemId: string; name: string; filters?: { label: string; value: unknown }[] | null; period?: string | null;
  canSchedule: boolean; onClose: () => void;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const go = async (format: string) => {
    setBusy(format); setError(null);
    try {
      await download(`/api/orgs/${orgId}/studio/items/${itemId}/export`, { format, filters, period }, `${name}.${format}`);
    } catch (e) { setError((e as Error).message); } finally { setBusy(null); }
  };
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/30 p-4 sm:p-10" onClick={onClose}>
      <section role="dialog" aria-modal="true" aria-label={`Export ${name}`} onClick={(e) => e.stopPropagation()}
        className="w-full max-w-lg space-y-4 rounded-2xl bg-white p-6 shadow-2xl dark:bg-slate-900">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold">Export “{name}”</h2>
          <button type="button" aria-label="Close" onClick={onClose}><X className="h-4 w-4" /></button>
        </div>
        <ul className="space-y-1">
          {FORMATS.map((f) => (
            <li key={f.id}>
              <button type="button" onClick={() => go(f.id)} disabled={!!busy}
                className="flex w-full items-start gap-3 rounded-lg px-3 py-2.5 text-left hover:bg-slate-50 disabled:opacity-60 dark:hover:bg-slate-800">
                {busy === f.id ? <Loader2 className="mt-0.5 h-4 w-4 animate-spin" /> : <Download className="mt-0.5 h-4 w-4 text-slate-500" />}
                <span><b className="text-sm">{f.name}</b><br /><span className="text-xs text-slate-500">{f.about}</span></span>
              </button>
            </li>
          ))}
        </ul>
        {error && <p className="text-sm text-red-700">{error}</p>}
        <p className="text-xs text-slate-500">Every file says who exported it, when, and how fresh the data was.</p>
        {canSchedule && <Schedules orgId={orgId} itemId={itemId} />}
      </section>
    </div>
  );
}

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

function Schedules({ orgId, itemId }: { orgId: string; itemId: string }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["studio-schedules", orgId, itemId], queryFn: () => studio2.schedules(orgId, itemId) });
  const { data: people } = useQuery({ queryKey: ["studio-people", orgId], queryFn: () => studio2.people(orgId) });
  const [kind, setKind] = useState("weekly");
  const [weekday, setWeekday] = useState(0);
  const [hour, setHour] = useState(9);
  const [format, setFormat] = useState("pdf");
  const [emails, setEmails] = useState("");
  const [group, setGroup] = useState("");
  const add = useMutation({
    mutationFn: () => {
      const [k, id] = group ? group.split(":") : ["", ""];
      return studio2.addSchedule(orgId, itemId, {
        every: { kind, weekday, hour, tz: Intl.DateTimeFormat().resolvedOptions().timeZone }, format,
        recipients: emails.split(/[,\s]+/).filter((e) => e.includes("@")),
        share_with: group ? [{ principal_kind: k, principal_id: id }] : [],
      });
    },
    onSuccess: () => { setEmails(""); qc.invalidateQueries({ queryKey: ["studio-schedules", orgId, itemId] }); },
  });
  const remove = useMutation({
    mutationFn: (id: string) => studio2.removeSchedule(orgId, itemId, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-schedules", orgId, itemId] }),
  });
  const groups = [...(people?.levels ?? []), ...(people?.roles ?? []), ...(people?.teams ?? [])];
  const sel = "rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900";
  return (
    <div className="space-y-3 border-t border-slate-100 pt-4 dark:border-slate-800">
      <h3 className="text-sm font-semibold">Send it on a schedule</h3>
      {(data ?? []).map((s) => (
        <div key={s.id} className="flex items-center justify-between gap-2 text-sm">
          <span>{s.words} · {s.format.toUpperCase()}{s.last_result ? <span className="ml-2 text-xs text-slate-500">({s.last_result})</span> : null}</span>
          <button type="button" onClick={() => remove.mutate(s.id)} className="text-xs font-medium text-red-700 hover:underline">Stop</button>
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <select aria-label="How often" value={kind} onChange={(e) => setKind(e.target.value)} className={sel}>
          <option value="daily">Every day</option><option value="weekly">Every week</option><option value="monthly">Every month</option>
        </select>
        {kind === "weekly" && <select aria-label="Day" value={weekday} onChange={(e) => setWeekday(Number(e.target.value))} className={sel}>{DAYS.map((d, i) => <option key={d} value={i}>on {d}</option>)}</select>}
        <select aria-label="Time" value={hour} onChange={(e) => setHour(Number(e.target.value))} className={sel}>{Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>at {String(h).padStart(2, "0")}:00</option>)}</select>
        <select aria-label="Format" value={format} onChange={(e) => setFormat(e.target.value)} className={sel}>{FORMATS.map((f) => <option key={f.id} value={f.id}>as {f.name}</option>)}</select>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label="To a group" value={group} onChange={(e) => setGroup(e.target.value)} className={sel}>
          <option value="">to…</option>{groups.map((g) => <option key={`${g.kind}:${g.id}`} value={`${g.kind}:${g.id}`}>{g.name}</option>)}
        </select>
        <input aria-label="Email addresses" value={emails} onChange={(e) => setEmails(e.target.value)} placeholder="and/or email addresses"
          className="min-w-0 flex-1 rounded-md border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900" />
        <button type="button" onClick={() => add.mutate()} disabled={add.isPending || (!group && !emails.includes("@"))}
          className="rounded-md bg-blue-600 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50">Schedule</button>
      </div>
      {add.isError && <p className="text-sm text-red-700">{add.error instanceof ApiError ? add.error.message : "Could not schedule it."}</p>}
    </div>
  );
}
