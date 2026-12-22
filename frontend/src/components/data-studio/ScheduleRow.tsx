"use client";
// One schedule — an alert, an export or a feed — with its state, what it said last, and its controls: pause, turn
// back on, snooze, check now, its checks, remove. Shared by Alerts and Health.

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ago, studio2, type Alert } from "@/lib/data-studio";
import { Badge, btn, Busy, Facts, MenuItem, More, Notice, Spinner } from "@/components/data-studio/kit";

export function StateBadge({ a }: { a: Alert }) {
  if (!a.enabled) return <Badge tone="warn" title={a.stopped_why ?? undefined}>{a.stopped_why ? "Stopped" : "Paused"}</Badge>;
  if (a.what !== "alert") return <Badge>On</Badge>;
  if (a.snoozed_until && new Date(a.snoozed_until) > new Date()) return <Badge>Snoozed</Badge>;
  if (a.state === "firing") return <Badge tone="bad">Firing</Badge>;
  if (a.state === "ok") return <Badge tone="good">OK</Badge>;
  return <Badge>Not checked yet</Badge>;
}

function History({ orgId, id }: { orgId: string; id: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["studio-alert-history", orgId, id], queryFn: () => studio2.alertHistory(orgId, id) });
  if (isLoading) return <Spinner />;
  if (!data?.length) return <p className="text-sm text-ds-ink-3">No checks yet.</p>;
  return (
    <ol className="space-y-1 text-[13px]">
      {data.slice(0, 12).map((h, i) => (
        <li key={i} className="flex gap-3">
          <span className="w-28 shrink-0 text-ds-ink-3">{ago(h.at)}</span>
          <span className={h.state === "firing" ? "text-ds-bad" : "text-ds-ink-2"}>{h.said}{h.told ? ` — told ${h.told}` : ""}{h.snoozed ? " (snoozed)" : ""}</span>
        </li>
      ))}
    </ol>
  );
}

export function ScheduleRow({ orgId, a }: { orgId: string; a: Alert }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const done = () => { qc.invalidateQueries({ queryKey: ["studio-alerts", orgId] }); qc.invalidateQueries({ queryKey: ["studio-health", orgId] }); };
  const change = useMutation({ mutationFn: (body: Record<string, unknown>) => studio2.changeSchedule(orgId, a.id, body), onSuccess: done });
  const remove = useMutation({ mutationFn: () => studio2.deleteSchedule(orgId, a.id), onSuccess: done });
  const now = useMutation({ mutationFn: () => studio2.checkAlert(orgId, a.id) });
  const where = a.item ? (a.item.kind === "term" ? `/org/${orgId}/data-studio/terms?term=${a.item.id}` : `/org/${orgId}/data-studio/${a.item.kind}s/${a.item.id}`) : null;
  const snoozed = !!a.snoozed_until && new Date(a.snoozed_until) > new Date();
  return (
    <li className="space-y-2 py-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-ds-ink">{a.what === "alert" ? a.name : `${a.what === "feed" ? "Feed" : "Export"}: ${a.item?.name ?? "deleted"}`}</span>
            <StateBadge a={a} />
          </div>
          <Facts items={[a.words && `Tells ${a.words}`, a.check, where && <Link href={where} className="text-ds-act hover:underline">{a.item?.name}</Link>,
                          a.last_at && `Checked ${ago(a.last_at)}`]} />
          {a.last_result && <p className="text-[13px] text-ds-ink-2">{a.last_result}</p>}
          {now.data && <p className="text-[13px] text-ds-ink">Now: {now.data.said}</p>}
        </div>
        <div className="flex items-center gap-1">
          {a.enabled
            ? <button type="button" className={btn("secondary", "sm")} onClick={() => change.mutate({ enabled: false })}>Pause</button>
            : <button type="button" className={btn("secondary", "sm")} onClick={() => change.mutate({ enabled: true })}><Busy on={change.isPending}>Turn back on</Busy></button>}
          <More>
            {(close) => (
              <>
                {a.what === "alert" && <MenuItem onClick={() => { close(); now.mutate(); }}>Check now (tells nobody)</MenuItem>}
                {a.what === "alert" && !snoozed && <MenuItem onClick={() => { close(); change.mutate({ snooze: "day" }); }}>Snooze for a day</MenuItem>}
                {a.what === "alert" && !snoozed && <MenuItem onClick={() => { close(); change.mutate({ snooze: "week" }); }}>Snooze for a week</MenuItem>}
                {a.what === "alert" && snoozed && <MenuItem onClick={() => { close(); change.mutate({ snooze: "off" }); }}>Stop snoozing</MenuItem>}
                {a.what === "alert" && <MenuItem onClick={() => { close(); setOpen(!open); }}>{open ? "Hide checks" : "Show checks"}</MenuItem>}
                <MenuItem danger onClick={() => { close(); remove.mutate(); }}>Remove</MenuItem>
              </>
            )}
          </More>
        </div>
      </div>
      {change.isError && <Notice tone="bad">{(change.error as any)?.message}</Notice>}
      {open && <History orgId={orgId} id={a.id} />}
    </li>
  );
}

