"use client";
// Data Studio — Health, for data owners: each app's copy, each source and feed, every schedule and alert (paused,
// stopped and why), what Ask cost this month, and which boards are used.

import { use } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ago, studio2 } from "@/lib/data-studio";
import { Badge, Notice, PageHead, Panel, Spinner, StudioPage } from "@/components/data-studio/kit";
import { ScheduleRow } from "@/components/data-studio/ScheduleRow";

export default function HealthPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  const { data, isLoading, error } = useQuery({ queryKey: ["studio-health", orgId], queryFn: () => studio2.health(orgId) });
  return (
    <StudioPage orgId={orgId}>
      <PageHead title="Health" lead="Whether Data Studio’s copy, sources, feeds, schedules and alerts are working, and what is used." />
      {isLoading ? <Spinner /> : error || !data ? <Notice tone="bad">{(error as any)?.message ?? "Health could not be read."}</Notice> : (
        <div className="space-y-6">
          {data.copy.old && <Notice tone="warn">The copy is older than twice its refresh time ({data.copy.refresh_minutes} minutes).</Notice>}
          <Panel title="The apps’ copy" aside={<span className="text-[13px] text-ds-ink-3">Refreshed every {data.copy.refresh_minutes} minutes · last {ago(data.copy.finished_at)}</span>}>
            <table className="w-full text-sm">
              <thead className="text-left text-[12px] uppercase tracking-wide text-ds-ink-3"><tr><th className="py-1.5">App</th><th>Copied</th><th>From</th><th className="text-right">Rows</th><th>Problems</th></tr></thead>
              <tbody className="divide-y divide-ds-line">
                {data.apps.map((a) => (
                  <tr key={a.short_id}>
                    <td className="py-2 font-medium text-ds-ink">{a.name}</td><td>{ago(a.copied_at)}</td><td>{a.from ?? "—"}</td>
                    <td className="text-right tabular-nums">{a.rows.toLocaleString()}</td>
                    <td className="text-ds-bad">{a.error ?? (a.failed.length ? a.failed.map((f) => `${f.table}: ${f.said}`).join("; ") : <span className="text-ds-ink-3">None</span>)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Panel>
          {data.feeds.length > 0 && (
            <Panel title="Sources and feeds">
              <ul className="divide-y divide-ds-line text-sm">
                {data.feeds.map((f) => (
                  <li key={f.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                    <span className="font-medium text-ds-ink">{f.name} <span className="text-ds-ink-3">({f.kind})</span></span>
                    {f.last ? (
                      <span className="flex items-center gap-2">
                        <Badge tone={f.last.status === "failed" ? "bad" : "plain"}>{f.last.status}</Badge>
                        {ago(f.last.at)} · {f.last.rows_in.toLocaleString()} rows{f.last.set_aside ? `, ${f.last.set_aside} set aside` : ""}
                      </span>
                    ) : <span className="text-ds-ink-3">Never run</span>}
                  </li>
                ))}
              </ul>
            </Panel>
          )}
          {!!data.tools?.length && (
            <Panel title="Power BI refreshes">
              <ul className="divide-y divide-ds-line text-sm">
                {data.tools.map((t) => (
                  <li key={`${t.connection}-${t.model}`} className="flex flex-wrap items-center justify-between gap-2 py-2">
                    <span className="font-medium text-ds-ink">{t.name ?? t.model}</span>
                    <span className="flex min-w-0 items-center gap-2">
                      <Badge tone={t.status === "failed" ? "bad" : t.status === "done" ? "good" : "plain"}>{t.status === "running" ? "refreshing" : t.status}</Badge>
                      <span className="text-ds-ink-2">{ago(t.ended_at ?? t.started_at)}</span>
                      {t.status === "failed" && t.said && <span className="truncate text-ds-ink-3" title={t.said}>{t.said}</span>}
                    </span>
                  </li>
                ))}
              </ul>
            </Panel>
          )}
          <Panel title="Schedules and alerts">
            {data.schedules.length ? <ul className="divide-y divide-ds-line">{data.schedules.map((s) => <ScheduleRow key={s.id} orgId={orgId} a={s} />)}</ul>
              : <p className="text-sm text-ds-ink-3">Nothing is scheduled.</p>}
          </Panel>
          <div className="grid gap-6 md:grid-cols-2">
            <Panel title="Ask this month">
              <p className="text-sm text-ds-ink">{data.ask.calls} questions and drafts, about ${data.ask.usd.toFixed(2)}.</p>
            </Panel>
            <Panel title="Boards">
              <p className="mb-1 text-[13px] font-medium text-ds-ink-2">Most opened in 30 days</p>
              <ul className="mb-3 text-sm">{data.boards.most.filter((b) => b.opens_30d).map((b) => <li key={b.id}><Link className="text-ds-act hover:underline" href={`/org/${orgId}/data-studio/boards/${b.id}`}>{b.name}</Link> — {b.opens_30d}</li>)}</ul>
              {data.boards.unused.length > 0 && <>
                <p className="mb-1 text-[13px] font-medium text-ds-ink-2">Not opened in 30 days</p>
                <ul className="text-sm">{data.boards.unused.map((b) => <li key={b.id}><Link className="text-ds-act hover:underline" href={`/org/${orgId}/data-studio/boards/${b.id}`}>{b.name}</Link></li>)}</ul>
              </>}
            </Panel>
          </div>
        </div>
      )}
    </StudioPage>
  );
}
