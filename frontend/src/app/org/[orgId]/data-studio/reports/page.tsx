"use client";
// Data Studio — Reports.

import { use } from "react";
import Link from "next/link";
import { BarChart3, Plus } from "lucide-react";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { ItemList } from "@/components/data-studio/ItemList";
import { btn, Empty, PageHead, StudioPage } from "@/components/data-studio/kit";

function Reports({ orgId }: { orgId: string }) {
  const { data } = useOverview(orgId);
  const root = `/org/${orgId}/data-studio`;
  return (
    <StudioPage orgId={orgId}>
      <PageHead title="Reports" lead="A report is one question kept up to date. Open one to change what it shows, share it or export it."
        actions={data?.me?.can_create && <Link href={`${root}/reports/new`} className={btn("primary")}><Plus className="h-4 w-4" aria-hidden="true" />New report</Link>} />
      <ItemList orgId={orgId} kind="report" hrefOf={(i) => `${root}/reports/${i.id}`}
        empty={(
          <Empty icon={<BarChart3 className="h-5 w-5" />} title="No reports yet"
            body="The quickest way to make one: ask a question, then press Save as report.">
            <Link href={root} className={btn("secondary")}>Ask a question</Link>
            {data?.me?.can_create && <Link href={`${root}/reports/new`} className={btn("quiet")}>Build one by hand</Link>}
          </Empty>
        )} />
    </StudioPage>
  );
}

export default function ReportsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Reports orgId={orgId} />;
}
