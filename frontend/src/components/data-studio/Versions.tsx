"use client";
// An item's saved versions, any of which can be put back.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { studio2, type Item } from "@/lib/data-studio";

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
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/30 p-6" onClick={onClose}>
      <section role="dialog" aria-modal="true" aria-label="Versions" onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md space-y-3 rounded-xl bg-white p-6 shadow-xl dark:bg-slate-900">
        <h2 className="text-lg font-semibold">Versions</h2>
        <ul className="divide-y divide-slate-100 text-sm dark:divide-slate-800">
          {(data ?? []).map((v, i) => (
            <li key={v.version} className="flex items-center justify-between py-2">
              <span>Version {v.version} · {v.name}<br /><span className="text-xs text-slate-500">{v.saved_at ? new Date(v.saved_at).toLocaleString() : ""}</span></span>
              {i > 0 && canEdit && <button type="button" onClick={() => restore.mutate(v.version)} className="text-sm font-medium text-blue-700 hover:underline">Put this back</button>}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

