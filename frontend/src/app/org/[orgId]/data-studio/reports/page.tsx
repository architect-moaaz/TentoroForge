"use client";
// Data Studio — Reports.

import { use } from "react";
import Link from "next/link";
import { Plus } from "lucide-react";
import { StudioHeader, useOverview } from "@/components/data-studio/StudioHeader";
import { ItemList } from "@/components/data-studio/ItemList";

function Reports({ orgId }: { orgId: string }) {
  const { data } = useOverview(orgId);
  return (
    <div className="flex min-h-full flex-col">
      <StudioHeader orgId={orgId} />
      <div className="mx-auto w-full max-w-4xl space-y-6 px-6 py-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-3xl font-semibold tracking-tight text-slate-900 dark:text-white">Reports</h1>
          {data?.me?.can_create && (
            <Link href={`/org/${orgId}/data-studio/reports/new`} className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700">
              <Plus className="h-4 w-4" />New report
            </Link>
          )}
        </div>
        <ItemList orgId={orgId} kind="report" hrefOf={(i) => `/org/${orgId}/data-studio/reports/${i.id}`}
          empty="No reports yet. Ask a question on Home and save the answer, or start a new one." />
      </div>
    </div>
  );
}

export default function ReportsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Reports orgId={orgId} />;
}
