"use client";
// Data Studio — Tools, for data owners: the organisation's Power BI workspace (plan 2026-12-22 §6.2). Its reports and
// semantic models; which models refresh after each Data Studio copy; refresh one now; put a report on a board.
// The connection itself (tenant, app, secret, workspace) is made and tested in Connections.

import { use, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BarChart3 } from "lucide-react";
import { ago, studio2, type PowerBIConnection } from "@/lib/data-studio";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { Badge, btn, Busy, Dialog, Empty, field, Label, Notice, PageHead, Panel, Spinner, StudioPage } from "@/components/data-studio/kit";

function ToBoard({ orgId, conn, report, onClose }: { orgId: string; conn: string; report: { id: string; name: string }; onClose: () => void }) {
  const { data: boards } = useQuery({ queryKey: ["studio-items", orgId, "board"], queryFn: () => studio2.items(orgId, "board") });
  const [board, setBoard] = useState("");
  const put = useMutation({ mutationFn: () => studio2.powerbiToBoard(orgId, conn, { board_id: board, report_id: report.id, title: report.name }) });
  return (
    <Dialog title={`Put “${report.name}” on a board`} onClose={onClose}
      footer={put.isSuccess ? (
        <>
          <Link className={btn("secondary")} href={`/org/${orgId}/data-studio/boards/${put.data.board_id}`}>Open the board</Link>
          <button type="button" className={btn("primary")} onClick={onClose}>Done</button>
        </>
      ) : (
        <>
          <button type="button" className={btn("quiet")} onClick={onClose}>Cancel</button>
          <button type="button" className={btn("primary")} disabled={!board || put.isPending} onClick={() => put.mutate()}><Busy on={put.isPending}>Put it there</Busy></button>
        </>
      )}>
      <Label text="Board">
        <select className={field} value={board} onChange={(e) => setBoard(e.target.value)}>
          <option value="">Pick a board</option>
          {(boards ?? []).map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
        </select>
      </Label>
      <p className="text-[13px] text-ds-ink-2">Power BI shows it inside the board to people who sign in to Power BI and may see it there, with Power BI’s own permissions.</p>
      {put.isError && <Notice tone="bad">{(put.error as any)?.message}</Notice>}
    </Dialog>
  );
}

function Workspace({ orgId, c }: { orgId: string; c: PowerBIConnection }) {
  const qc = useQueryClient();
  const [chosen, setChosen] = useState<string[]>(c.refresh_after_copy);
  const [boarding, setBoarding] = useState<{ id: string; name: string } | null>(null);
  const save = useMutation({
    mutationFn: () => studio2.chooseRefresh(orgId, c.id, (c.models ?? []).filter((m) => chosen.includes(m.id)).map((m) => ({ id: m.id, name: m.name }))),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-tools", orgId] }),
  });
  const now = useMutation({
    mutationFn: (m: { id: string; name: string }) => studio2.refreshModel(orgId, c.id, m.id, m.name),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-tools", orgId] }),
  });
  const runOf = (id: string) => c.runs.find((r) => r.model === id);
  const dirty = chosen.slice().sort().join() !== c.refresh_after_copy.slice().sort().join();
  if (c.error) return <Panel title={c.label}><Notice tone="bad">{c.error}</Notice></Panel>;
  return (
    <Panel title={`${c.label} · ${c.workspace?.name ?? ""}`}>
      <div className="space-y-5">
        <section className="space-y-2">
          <h3 className="text-[13px] font-medium text-ds-ink-2">Semantic models</h3>
          <ul className="divide-y divide-ds-line text-sm">
            {(c.models ?? []).map((m) => {
              const run = runOf(m.id);
              return (
                <li key={m.id} className="flex flex-wrap items-center justify-between gap-3 py-2">
                  <label className="flex min-w-0 items-center gap-2">
                    <input type="checkbox" disabled={!m.refreshable} checked={chosen.includes(m.id)}
                      onChange={(e) => setChosen(e.target.checked ? [...chosen, m.id] : chosen.filter((x) => x !== m.id))} />
                    <span className="font-medium text-ds-ink">{m.name}</span>
                    {m.set_up_by && <span className="text-[13px] text-ds-ink-3">set up by {m.set_up_by}</span>}
                  </label>
                  <span className="flex items-center gap-2 text-[13px] text-ds-ink-2">
                    {!m.refreshable ? <span className="text-ds-ink-3">Live connection — nothing to refresh</span> : (
                      <>
                        {m.last_refresh && <Badge tone={m.last_refresh.status === "Failed" ? "bad" : m.last_refresh.status === "Completed" ? "good" : "plain"}>{m.last_refresh.status}</Badge>}
                        {run && <span title={run.said ?? ""}>From Data Studio {ago(run.ended_at ?? run.started_at)}{run.status === "failed" ? ": failed" : ""}</span>}
                        <button type="button" className={btn("quiet", "sm")} disabled={now.isPending} onClick={() => now.mutate({ id: m.id, name: m.name })}>Refresh now</button>
                      </>
                    )}
                  </span>
                </li>
              );
            })}
          </ul>
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className={btn("primary", "sm")} disabled={!dirty || save.isPending} onClick={() => save.mutate()}><Busy on={save.isPending}>Save</Busy></button>
            <span className="text-[13px] text-ds-ink-2">Ticked models refresh after each Data Studio copy. If one fails, whoever ticked it is told and Health shows it.</span>
          </div>
          {now.isError && <Notice tone="bad">{(now.error as any)?.message}</Notice>}
        </section>
        <section className="space-y-2">
          <h3 className="text-[13px] font-medium text-ds-ink-2">Reports</h3>
          <ul className="divide-y divide-ds-line text-sm">
            {(c.reports ?? []).map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span className="font-medium text-ds-ink">{r.name}</span>
                <span className="flex items-center gap-2">
                  {r.web_url && <a className={btn("quiet", "sm")} href={r.web_url} target="_blank" rel="noreferrer">Open in Power BI</a>}
                  <button type="button" className={btn("secondary", "sm")} onClick={() => setBoarding({ id: r.id, name: r.name })}>Put on a board</button>
                </span>
              </li>
            ))}
          </ul>
        </section>
      </div>
      {boarding && <ToBoard orgId={orgId} conn={c.id} report={boarding} onClose={() => setBoarding(null)} />}
    </Panel>
  );
}

export default function ToolsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  const { data: overview } = useOverview(orgId);
  const owner = !!(overview?.me?.is_data_owner ?? overview?.me?.is_admin);
  const { data, isLoading, error } = useQuery({ queryKey: ["studio-tools", orgId], queryFn: () => studio2.tools(orgId), enabled: owner });
  return (
    <StudioPage orgId={orgId}>
      <PageHead title="Outside BI tools"
        lead="Power BI reads Data Studio’s numbers through a key (Keys). Here Data Studio keeps its reports fresh after each copy and shows them on boards." />
      {!owner ? <Notice>Outside BI tools are managed by the organisation’s data owners.</Notice> : isLoading ? <Spinner /> : error ? (
        <Notice tone="bad">{(error as any)?.message}</Notice>
      ) : !data?.powerbi.length ? (
        <Empty icon={<BarChart3 className="h-6 w-6" aria-hidden="true" />} title="No Power BI workspace connected"
          body="Add a Power BI connection in Settings → Connections: the Microsoft Entra app’s tenant, client ID and secret, and the workspace’s id. Then press Test there." />
      ) : (
        <div className="space-y-6">
          <Notice tone="info">{data.untried}</Notice>
          {data.powerbi.map((c) => <Workspace key={c.id} orgId={orgId} c={c} />)}
        </div>
      )}
    </StudioPage>
  );
}
