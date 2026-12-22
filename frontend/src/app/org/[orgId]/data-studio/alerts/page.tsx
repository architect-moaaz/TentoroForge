"use client";
// Data Studio — Alerts: every alert you set up or are told by (a data owner sees them all), whether it is firing,
// what it said last, and its checks. Snooze, pause, turn back on, check now, or remove it.

import { use } from "react";
import { useQuery } from "@tanstack/react-query";
import { BellRing } from "lucide-react";
import { studio2 } from "@/lib/data-studio";
import { ScheduleRow } from "@/components/data-studio/ScheduleRow";
import { Empty, Notice, PageHead, Panel, Spinner, StudioPage } from "@/components/data-studio/kit";

export default function AlertsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  const { data, isLoading } = useQuery({ queryKey: ["studio-alerts", orgId], queryFn: () => studio2.alerts(orgId) });
  const firing = (data?.alerts ?? []).filter((a) => a.enabled && a.state === "firing");
  return (
    <StudioPage orgId={orgId}>
      <PageHead title="Alerts"
        lead="Numbers being watched. Each is worked out as the person who set it up, on the rows they may see. Make one with “Alert me” on a report, a board or a Term." />
      {isLoading ? <Spinner /> : !data?.alerts.length ? (
        <Empty icon={<BellRing className="h-6 w-6" aria-hidden="true" />} title="No alerts yet"
          body="Open a report or a board and choose “Alert me”." />
      ) : (
        <>
          {firing.length > 0 && <Notice tone="bad">{firing.length === 1 ? "One alert is firing." : `${firing.length} alerts are firing.`}</Notice>}
          <Panel title={data.is_data_owner ? "Every alert in the organisation" : "Your alerts"}>
            <ul className="divide-y divide-ds-line">{data.alerts.map((a) => <ScheduleRow key={a.id} orgId={orgId} a={a} />)}</ul>
          </Panel>
        </>
      )}
    </StudioPage>
  );
}
