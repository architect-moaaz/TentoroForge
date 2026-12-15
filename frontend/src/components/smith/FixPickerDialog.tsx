"use client";

/**
 * "Fix these": the things the last Verify & fix found broken, with tick boxes. The cost is shown first, because a fix is model
 * calls. Pressing the button sends `Fix only: web:move-a-task; page:/boards` (read by `journey_fix.parse_choice`); what is not
 * ticked stays on the list for later. Nothing is spent until then.
 */

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

/** The chip that opens this dialog (the platform's `_FIX_OPTIONS[0]`); typing it still fixes everything. */
export const FIX_PICK_CHIP = "Fix these";

export interface FixChoices {
  failures: { key: string; target: "web" | "phone" | "page"; name: string; problem: string }[];
  each_usd: number;
  most_each_usd: number;
}

/** The message for the ticked boxes, in the words the backend reads. "" when nothing is ticked. */
export function fixMessage(keys: string[]): string {
  return keys.length ? `Fix only: ${keys.join("; ")}` : "";
}

const WHERE = { web: "Website", phone: "Phone app", page: "Page" } as const;

export function FixPickerDialog({ projectId, onClose, onPick }: {
  projectId: string;
  onClose: () => void;
  onPick: (message: string) => void;
}) {
  const list = useQuery({
    queryKey: ["verifyFailures", projectId],
    queryFn: () => api.get<FixChoices>(`/api/projects/${projectId}/verify-failures`),
    retry: 0,
    gcTime: 0,
  });
  const [keys, setKeys] = useState<string[]>([]);
  const data = list.data;
  const toggle = (k: string) => setKeys((cur) => (cur.includes(k) ? cur.filter((x) => x !== k) : [...cur, k]));
  const money = (n: number) => `$${n.toFixed(2)}`;
  const n = keys.length;

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg" data-fix-picker="">
        <DialogHeader>
          <DialogTitle>Pick what to fix</DialogTitle>
          <DialogDescription>
            {data
              ? <>Fixing uses the model, so it costs money: about {money(data.each_usd)} for each one, and up to {money(data.most_each_usd)} if it needs all three tries.
                  What you do not tick stays on the list.</>
              : "These are the things the last check found broken."}
          </DialogDescription>
        </DialogHeader>

        {list.isLoading && <p className="flex items-center gap-2 text-sm"><Loader2 className="h-4 w-4 animate-spin" /> Loading…</p>}
        {list.isError && <p className="text-sm text-destructive">I could not load the list. Say “fix these” to fix everything.</p>}
        {data && data.failures.length === 0 && <p className="text-sm text-muted-foreground">Nothing is broken from the last check.</p>}

        {data && data.failures.length > 0 && (
          <div className="space-y-1 text-sm">
            {data.failures.map((f) => (
              <label key={f.key} className="flex cursor-pointer items-start gap-2 py-1">
                <input type="checkbox" className="mt-1" checked={keys.includes(f.key)} onChange={() => toggle(f.key)} />
                <span>
                  {f.name} <span className="text-muted-foreground">· {WHERE[f.target] ?? f.target}</span>
                  <span className="block text-xs text-muted-foreground">{f.problem}</span>
                </span>
              </label>
            ))}
          </div>
        )}

        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          {data && data.failures.length > 1 && (
            <Button variant="outline" onClick={() => setKeys(data.failures.map((f) => f.key))}>Tick all</Button>
          )}
          <Button disabled={!n} onClick={() => { onPick(fixMessage(keys)); onClose(); }} data-fix-picker-run="">
            {n && data ? `Fix ${n} (up to ${money(n * data.most_each_usd)})` : "Fix chosen"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
