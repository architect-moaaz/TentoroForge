"use client";

import { use, useState } from "react";
import { UploadList, type ListKind } from "@/components/org/UploadList";
import { useMyPlace } from "@/components/org/useMyPlace";
import { Button } from "@/components/ui/button";

const KINDS: { kind: ListKind; label: string }[] = [
  { kind: "people", label: "People" }, { kind: "departments", label: "Departments" }, { kind: "teams", label: "Teams" },
  { kind: "roles", label: "Roles" }, { kind: "groups", label: "Groups" },
];

function ImportPage({ orgId }: { orgId: string }) {
  const { isAdmin, known } = useMyPlace(orgId);
  const [kind, setKind] = useState<ListKind>("people");
  return (
    <div className="mx-auto max-w-3xl p-8">
      <h1 className="text-2xl font-semibold text-foreground">Import</h1>
      <p className="mb-6 mt-1 text-sm text-muted-foreground">Upload a list, check every row, then approve it. Nothing is saved before that.</p>
      {known && !isAdmin ? (
        <p className="rounded-md border border-dashed px-4 py-10 text-center text-sm text-muted-foreground">Only an admin can import</p>
      ) : known && (
        <>
          <div role="group" aria-label="What is in the file" className="mb-4 flex flex-wrap gap-2">
            {KINDS.map((k) => (
              <Button key={k.kind} size="sm" variant={k.kind === kind ? "secondary" : "ghost"} aria-pressed={k.kind === kind} onClick={() => setKind(k.kind)}>{k.label}</Button>
            ))}
          </div>
          <UploadList key={kind} orgId={orgId} kind={kind} big />
        </>
      )}
    </div>
  );
}

export default function ImportPageWrapper({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <ImportPage orgId={orgId} />;
}
