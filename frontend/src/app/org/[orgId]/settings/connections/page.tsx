"use client";

/** /org/[orgId]/settings/connections — the organisation's connections (`ConnectionsHome`). */
import { use } from "react";

import { ConnectionsHome } from "@/components/connections/ConnectionsHome";

export default function ConnectionsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <ConnectionsHome orgId={orgId} />;
}
