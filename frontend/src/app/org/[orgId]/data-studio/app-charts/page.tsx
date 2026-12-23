"use client";
// Data Studio — App charts: every chart inside the organisation's apps, drawn from the Studio copy, with where it is
// live. Open one in the Studio builder to change it; the change is in the app's Preview at once and reaches Test and
// Production when the app is published on its own page.

import { use } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, BarChart3, ExternalLink } from "lucide-react";
import { ago, studio2, type AppChart, type AppWithCharts } from "@/lib/data-studio";
import { AnswerChart } from "@/components/data-studio/AnswerChart";
import { Badge, btn, Busy, Empty, Facts, Notice, PageHead, Panel, Spinner, StudioPage } from "@/components/data-studio/kit";

function Drawn({ orgId, report }: { orgId: string; report: Record<string, any> }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["studio-app-chart-run", orgId, JSON.stringify(report)],
    queryFn: () => studio2.query(orgId, report),
    staleTime: 60_000,
  });
  if (isLoading) return <Spinner label="Drawing it from the copy" />;
  if (error || !data) return <p className="text-sm text-ds-ink-3">{(error as any)?.message ?? "It can’t be drawn from the copy."}</p>;
  return <AnswerChart chart={data.chart} columns={data.columns} rows={data.rows} compact />;
}

function Live({ app, chart }: { app: AppWithCharts; chart: AppChart }) {
  return (
    <Facts items={[
      "In the app’s Preview now",
      app.live.test ? (chart.not_on_test ? <span className="text-ds-warn">Changed here, not yet on Test</span> : `On Test since ${ago(app.live.test.at)}`) : "Not on Test",
      app.live.production ? (chart.not_on_production ? <span className="text-ds-warn">Not yet on Production</span> : `On Production since ${ago(app.live.production.at)}`) : "Not on Production",
    ]} />
  );
}

function Chart({ orgId, app, chart, canChange }: { orgId: string; app: AppWithCharts; chart: AppChart; canChange: boolean }) {
  const qc = useQueryClient();
  const update = useMutation({
    mutationFn: () => studio2.saveAppChart(orgId, app.short_id, chart.id, {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-app-charts", orgId] }),
  });
  return (
    <li className="space-y-3 rounded-xl border border-ds-line bg-ds-paper p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2 text-[15px] font-semibold text-ds-ink">
            {chart.label}
            {chart.by_studio && <Badge>From Data Studio</Badge>}
          </p>
          {chart.description && <p className="text-sm text-ds-ink-2">{chart.description}</p>}
          <Facts items={[chart.terms.length > 0 && `Uses ${chart.terms.join(", ")}`, `Seen by ${chart.page.access === "public" ? "anyone" : "people signed in to the page"}`]} />
        </div>
        {canChange && chart.report && (
          <Link href={`/org/${orgId}/data-studio/app-charts/${app.short_id}/${chart.id}`} className={btn("secondary", "sm")}>Open in builder</Link>
        )}
      </div>
      {chart.older_terms.length > 0 && (
        <Notice tone="warn" action={canChange && chart.by_studio && !chart.older_terms.some((t) => t.gone) ? (
          <button type="button" className={btn("secondary", "sm")} disabled={update.isPending} onClick={() => update.mutate()}>
            <Busy on={update.isPending}>Update</Busy>
          </button>) : undefined}>
          {chart.older_terms.map((t) => t.gone ? `“${t.name}” is no longer agreed` : `Uses an older “${t.name}”`).join("; ")}. The app keeps showing the old meaning until this chart is updated — that changes what the app’s users see.
        </Notice>
      )}
      {update.isError && <Notice tone="bad">{(update.error as any)?.message ?? "It could not be updated."}</Notice>}
      {chart.report ? <Drawn orgId={orgId} report={chart.report} /> : <p className="text-sm text-ds-ink-3">{chart.cannot}</p>}
      <Live app={app} chart={chart} />
    </li>
  );
}

function AppCharts({ orgId }: { orgId: string }) {
  const { data, isLoading, error } = useQuery({ queryKey: ["studio-app-charts", orgId], queryFn: () => studio2.appCharts(orgId) });
  const apps = (data?.apps ?? []).filter((a) => a.charts.length);
  return (
    <StudioPage orgId={orgId}>
      <PageHead title="App charts" lead="Every chart and number tile inside your apps, drawn here from Data Studio’s copy. Change one in the builder, or put a report on an app page from the report itself. Changes reach the app’s Preview at once; Test and Production get them when the app is published." />
      {error && <Notice tone="bad">{(error as any)?.message ?? "The apps’ charts could not be read."}</Notice>}
      {isLoading ? <Spinner /> : !apps.length ? (
        <Empty icon={<BarChart3 className="h-5 w-5" />} title="No charts in your apps yet"
          body="Build a report, then use “Put on an app page” to show it inside one of your apps." />
      ) : apps.map((app) => {
        const byPage = new Map<string, AppChart[]>();
        for (const c of app.charts) byPage.set(c.page.name || "No page", [...(byPage.get(c.page.name || "No page") ?? []), c]);
        return (
          <Panel key={app.short_id} title={app.name}
            aside={<Link href={`/org/${orgId}/projects/${app.project_id}`} className="inline-flex items-center gap-1 text-[13px] text-ds-ink-2 hover:text-ds-ink">Publish on the app’s page<ExternalLink className="h-3.5 w-3.5" aria-hidden="true" /></Link>}>
            {[...byPage.entries()].map(([page, charts]) => (
              <div key={page} className="space-y-2">
                <p className="text-sm font-semibold text-ds-ink-2">{page}</p>
                <ul className="grid gap-3 lg:grid-cols-2">
                  {charts.map((c) => <Chart key={c.id} orgId={orgId} app={app} chart={c} canChange={!!data?.can_change} />)}
                </ul>
              </div>
            ))}
            {app.charts.some((c) => c.not_on_test) && (
              <p className="flex items-center gap-1.5 text-[13px] text-ds-ink-2"><AlertTriangle className="h-3.5 w-3.5 text-ds-warn" aria-hidden="true" />Some changes are only in the app’s Preview until it is published.</p>
            )}
          </Panel>
        );
      })}
    </StudioPage>
  );
}

export default function AppChartsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <AppCharts orgId={orgId} />;
}
