"use client";
// Export a report or board — PDF, PNG, Excel, CSV, PowerPoint — and send it on a schedule (spec §10).

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, FileImage, FileSpreadsheet, FileText, Presentation, Sheet } from "lucide-react";
import { ApiError } from "@/lib/api";
import { download, FORMATS, studio2 } from "@/lib/data-studio";
import { btn, Busy, Dialog, field, Notice, pick } from "@/components/data-studio/kit";

const ICON: Record<string, typeof FileText> = { pdf: FileText, paged: FileText, xlsx: FileSpreadsheet, csv: Sheet, png: FileImage, pptx: Presentation };

export function ExportMenu({ orgId, itemId, name, filters, period, params, switches, canSchedule, onClose }: {
  orgId: string; itemId: string; name: string; filters?: { label: string; value: unknown }[] | null; period?: string | null;
  /** The viewer's what-if values and switch picks: the file shows what the screen shows. */
  params?: Record<string, number>; switches?: Record<string, number>;
  canSchedule: boolean; onClose: () => void;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const go = async (format: string) => {
    setBusy(format); setError(null); setDone(null);
    try {
      await download(`/api/orgs/${orgId}/studio/items/${itemId}/export`, { format, filters, period, params, switches }, `${name}.${format === "paged" ? "pdf" : format}`);
      setDone(format);
    } catch (e) { setError((e as Error).message); } finally { setBusy(null); }
  };
  return (
    <Dialog title={`Export “${name}”`} onClose={onClose} width="max-w-xl">
      <div className="grid gap-2 sm:grid-cols-2">
        {FORMATS.map((f) => {
          const Icon = ICON[f.id] ?? FileText;
          return (
            <button key={f.id} type="button" onClick={() => go(f.id)} disabled={!!busy}
              className="flex items-start gap-3 rounded-xl border border-ds-line p-3.5 text-left transition-colors hover:border-ds-act disabled:opacity-60">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-ds-act-soft text-ds-act">
                <Busy on={busy === f.id}><Icon className="h-4 w-4" aria-hidden="true" /></Busy>
              </span>
              <span className="min-w-0">
                <span className="block text-sm font-semibold text-ds-ink">{f.name}{done === f.id && <span className="ml-2 text-xs font-medium text-ds-good">Downloaded</span>}</span>
                <span className="block text-[13px] leading-snug text-ds-ink-2">{f.about}</span>
              </span>
            </button>
          );
        })}
      </div>
      {error && <Notice tone="bad">{error}</Notice>}
      <p className="text-[13px] text-ds-ink-3">Every file says who exported it, when, and how fresh the data was.</p>
      {canSchedule && <Schedules orgId={orgId} itemId={itemId} />}
    </Dialog>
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
    onSuccess: () => { setEmails(""); setGroup(""); qc.invalidateQueries({ queryKey: ["studio-schedules", orgId, itemId] }); },
  });
  const remove = useMutation({
    mutationFn: (id: string) => studio2.removeSchedule(orgId, itemId, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-schedules", orgId, itemId] }),
  });
  const groups = [...(people?.levels ?? []), ...(people?.roles ?? []), ...(people?.teams ?? [])];
  return (
    <div className="space-y-4 rounded-xl bg-ds-wash p-4">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-ds-ink"><CalendarClock className="h-4 w-4 text-ds-act" aria-hidden="true" />Send it by email on a schedule</h3>
      {(data ?? []).length > 0 && (
        <ul className="space-y-1.5">
          {(data ?? []).map((s) => (
            <li key={s.id} className="flex items-center justify-between gap-3 rounded-lg bg-ds-paper px-3 py-2 text-sm ring-1 ring-ds-line">
              <span className="min-w-0">
                <span className="text-ds-ink">{s.words}, as {s.format.toUpperCase()}</span>
                {s.last_result && <span className="block text-xs text-ds-ink-3">Last time: {s.last_result}</span>}
              </span>
              <button type="button" onClick={() => remove.mutate(s.id)} className={btn("danger", "sm")}>Stop</button>
            </li>
          ))}
        </ul>
      )}
      <p className="flex flex-wrap items-center gap-2 text-sm text-ds-ink-2">
        <select aria-label="How often" value={kind} onChange={(e) => setKind(e.target.value)} className={pick}>
          <option value="daily">Every day</option><option value="weekly">Every week</option><option value="monthly">Every month</option>
        </select>
        {kind === "weekly" && <select aria-label="Day" value={weekday} onChange={(e) => setWeekday(Number(e.target.value))} className={pick}>{DAYS.map((d, i) => <option key={d} value={i}>on {d}</option>)}</select>}
        <select aria-label="Time" value={hour} onChange={(e) => setHour(Number(e.target.value))} className={pick}>{Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>at {String(h).padStart(2, "0")}:00</option>)}</select>
        <select aria-label="Format" value={format} onChange={(e) => setFormat(e.target.value)} className={pick}>{FORMATS.map((f) => <option key={f.id} value={f.id}>as {f.name}</option>)}</select>
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label="Send to a group" value={group} onChange={(e) => setGroup(e.target.value)} className={pick}>
          <option value="">To a group…</option>{groups.map((g) => <option key={`${g.kind}:${g.id}`} value={`${g.kind}:${g.id}`}>{g.name}</option>)}
        </select>
        <input aria-label="Email addresses" value={emails} onChange={(e) => setEmails(e.target.value)} placeholder="and/or email addresses"
          className={`${field} h-[34px] min-w-0 flex-1 py-1`} />
        <button type="button" onClick={() => add.mutate()} disabled={add.isPending || (!group && !emails.includes("@"))} className={btn("primary", "sm")}>
          <Busy on={add.isPending} />Schedule it
        </button>
      </div>
      {add.isError && <Notice tone="bad">{add.error instanceof ApiError ? add.error.message : "The schedule could not be saved."}</Notice>}
    </div>
  );
}
