"use client";
// An item's saved versions, any of which can be put back.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ago, studio2, type Item } from "@/lib/data-studio";
import { Badge, btn, Busy, Dialog, Spinner } from "@/components/data-studio/kit";

export function Versions({ orgId, itemId, canEdit, onRestored, onClose }: {
  orgId: string; itemId: string; canEdit: boolean; onRestored: (item: Item) => void; onClose: () => void;
}) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["studio-versions", orgId, itemId], queryFn: () => studio2.versions(orgId, itemId) });
  const restore = useMutation({
    mutationFn: (v: number) => studio2.restore(orgId, itemId, v),
    onSuccess: (saved) => { qc.setQueryData(["studio-item", orgId, itemId], saved); onRestored(saved); },
  });
  return (
    <Dialog title="Earlier versions" onClose={onClose} width="max-w-md">
      <p className="text-sm text-ds-ink-2">Every save is kept. Putting one back saves it again as the newest.</p>
      {!data ? <Spinner /> : (
        <ol className="relative space-y-1 border-l border-ds-line pl-5">
          {data.map((v, i) => (
            <li key={v.version} className="relative flex items-center justify-between gap-3 rounded-lg py-2 pr-1">
              <span aria-hidden="true" className={`absolute -left-[25px] top-1/2 h-2.5 w-2.5 -translate-y-1/2 rounded-full ring-4 ring-ds-paper ${i === 0 ? "bg-ds-act" : "bg-ds-line"}`} />
              <span className="min-w-0">
                <span className="flex items-center gap-2 text-sm font-medium text-ds-ink">Version {v.version}{i === 0 && <Badge tone="info">Now</Badge>}</span>
                <span className="block truncate text-[13px] text-ds-ink-2">{v.name}{v.saved_at ? `, saved ${ago(v.saved_at)}` : ""}</span>
              </span>
              {i > 0 && canEdit && (
                <button type="button" onClick={() => restore.mutate(v.version)} disabled={restore.isPending} className={btn("secondary", "sm")}>
                  <Busy on={restore.isPending && restore.variables === v.version} />Put this back
                </button>
              )}
            </li>
          ))}
        </ol>
      )}
    </Dialog>
  );
}
