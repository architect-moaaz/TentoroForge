"use client";
// Data Studio — Feeds.

import { use, useMemo } from "react";
import Link from "next/link";
import { ArrowLeftRight, Plus } from "lucide-react";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { ItemList } from "@/components/data-studio/ItemList";
import { btn, Empty, PageHead, StudioPage } from "@/components/data-studio/kit";

function Feeds({ orgId }: { orgId: string }) {
  const { data } = useOverview(orgId);
  const root = `/org/${orgId}/data-studio`;
  const names = useMemo(() => new Map((data?.apps ?? []).flatMap((a) => a.records.map((r) => [r.key, r.name] as const))), [data]);
  return (
    <StudioPage orgId={orgId}>
      <PageHead title="Feeds"
        lead="A feed moves rows from a source into one of your apps, or into a new dataset, tidying them on the way. You see exactly what will change before anything is written."
        actions={data?.me?.can_create && <Link href={`${root}/feeds/new`} className={btn("primary")}><Plus className="h-4 w-4" aria-hidden="true" />New feed</Link>} />
      <ItemList orgId={orgId} kind="feed" hrefOf={(i) => `${root}/feeds/${i.id}`} nameOf={(k) => (k && names.get(k)) || "A record type"}
        empty={(
          <Empty icon={<ArrowLeftRight className="h-5 w-5" />} title="No feeds yet"
            body="Connect a source first, such as a spreadsheet a partner sends every week. Then make a feed to bring its rows into an app.">
            <Link href={`${root}/sources`} className={btn("secondary")}>Go to Sources</Link>
          </Empty>
        )} />
    </StudioPage>
  );
}

export default function FeedsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Feeds orgId={orgId} />;
}
