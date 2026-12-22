"use client";
// Data Studio — one of an app's own charts, open in the Studio builder. Saving writes it back through the app editor's
// widget service; anything the app can't run as a chart is said before it is saved, with what to do instead.

import { use, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft } from "lucide-react";
import { studio2 } from "@/lib/data-studio";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { ReportBuilder, useDebounced, type Query } from "@/components/data-studio/ReportBuilder";
import { btn, Busy, Notice, Spinner, StudioPage } from "@/components/data-studio/kit";

function Editor({ orgId, app, widgetId }: { orgId: string; app: string; widgetId: string }) {
  const router = useRouter();
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const { data } = useQuery({ queryKey: ["studio-app-charts", orgId], queryFn: () => studio2.appCharts(orgId) });
  const chart = data?.apps.find((a) => a.short_id === app)?.charts.find((c) => c.id === widgetId);
  const [query, setQuery] = useState<Query | null>(null);
  const [label, setLabel] = useState("");
  useEffect(() => {
    if (chart && !query && chart.report) { setQuery(chart.report as Query); setLabel(chart.label); }
  }, [chart, query]);
  const settled = useDebounced(query, 400);
  const check = useQuery({
    queryKey: ["studio-app-chart-check", orgId, app, widgetId, JSON.stringify(settled)], enabled: !!settled,
    queryFn: () => studio2.checkAppChart(orgId, app, widgetId, { query: settled as Record<string, unknown>, label }),
  });
  const save = useMutation({
    mutationFn: () => studio2.saveAppChart(orgId, app, widgetId, { query: query as Record<string, unknown>, label }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["studio-app-charts", orgId] }); router.push(`/org/${orgId}/data-studio/app-charts`); },
  });
  if (!data || !overview) return <Spinner label="Opening the chart" />;
  if (!chart) return <Notice tone="bad">That chart is not part of the app any more.</Notice>;
  if (!chart.report) return <Notice tone="warn">{chart.cannot}</Notice>;
  const cannot = check.data && !check.data.ok ? check.data.cannot : null;
  return (
    <>
      <div className="space-y-3">
        <Link href={`/org/${orgId}/data-studio/app-charts`} className="inline-flex items-center gap-1 text-[13px] font-medium text-ds-ink-2 hover:text-ds-ink">
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />App charts
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="min-w-0 flex-1">
            <label htmlFor="chart-name" className="sr-only">Chart title</label>
            <input id="chart-name" value={label} onChange={(e) => setLabel(e.target.value)}
              className="w-full rounded-lg border border-transparent bg-transparent px-1.5 py-0.5 text-[28px] font-semibold tracking-[-0.015em] text-ds-ink hover:border-ds-line focus:border-ds-act focus:bg-ds-paper focus:outline-none" />
            <p className="px-1.5 text-[13px] text-ds-ink-2">On {chart.page.name} in {chart.app_name}. Saving puts the change in the app’s Preview; publish the app to put it on Test and Production.</p>
          </div>
          <button type="button" className={btn("primary")} disabled={!query || !!cannot || save.isPending || !label.trim()} onClick={() => save.mutate()}>
            <Busy on={save.isPending}>Save to the app</Busy>
          </button>
        </div>
      </div>
      {cannot && <Notice tone="warn">{cannot}</Notice>}
      {save.isError && <Notice tone="bad">{(save.error as any)?.message ?? "The chart could not be saved."}</Notice>}
      {query && <ReportBuilder orgId={orgId} overview={overview} query={query} onQuery={setQuery} />}
    </>
  );
}

export default function AppChartPage({ params }: { params: Promise<{ orgId: string; app: string; widgetId: string }> }) {
  const { orgId, app, widgetId } = use(params);
  return <StudioPage orgId={orgId} wide><Editor orgId={orgId} app={app} widgetId={widgetId} /></StudioPage>;
}
