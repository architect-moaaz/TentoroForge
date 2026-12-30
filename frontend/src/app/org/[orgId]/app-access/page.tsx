"use client";

import { use } from "react";
import { AppAccess } from "@/components/org/AppAccess";

export default function AppAccessPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <AppAccess orgId={orgId} />;
}
