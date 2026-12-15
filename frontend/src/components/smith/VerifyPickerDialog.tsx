"use client";

/**
 * "Pick what to verify": run Verify & fix on PART of an app. Shows the app's paths (the flows the App Map draws) and its
 * screens with tick boxes, then sends one message the chat understands, e.g.
 *   Verify only the paths: Move a task; Edit a task. Verify only the screens: /boards
 * (the backend reads it with `services/blueprint/verify_choices.parse`). Nothing runs until the person presses the button.
 */

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

/** The chip that opens this dialog (the platform's `_VERIFY_OFFER_OPTIONS`); never sent as words. */
export const VERIFY_PICK_CHIP = "Pick what to verify";

export interface VerifyChoices {
  paths: { slug: string; name: string; role: string; screens: string[] }[];
  screens: { id: string; route: string; name: string }[];
}

/** The message for the ticked boxes, in the words the backend reads. "" when nothing is ticked. */
export function verifyMessage(paths: string[], screens: string[]): string {
  const parts: string[] = [];
  if (paths.length) parts.push(`Verify only the paths: ${paths.join("; ")}`);
  if (screens.length) parts.push(`Verify only the screens: ${screens.join("; ")}`);
  return parts.join(". ");
}

export function VerifyPickerDialog({ projectId, onClose, onPick }: {
  projectId: string;
  onClose: () => void;
  onPick: (message: string) => void;
}) {
  const choices = useQuery({
    queryKey: ["verifyChoices", projectId],
    queryFn: () => api.get<VerifyChoices>(`/api/projects/${projectId}/verify-choices`),
    retry: 0,
  });
  const [paths, setPaths] = useState<string[]>([]);
  const [screens, setScreens] = useState<string[]>([]);
  const toggle = (list: string[], set: (v: string[]) => void, v: string) =>
    set(list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  const message = verifyMessage(paths, screens);
  const data = choices.data;

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg" data-verify-picker="">
        <DialogHeader>
          <DialogTitle>Pick what to verify</DialogTitle>
          <DialogDescription>
            Tick one or more. I will try only those, on a copy of your data. A screen also runs the paths that pass through it.
          </DialogDescription>
        </DialogHeader>

        {choices.isLoading && <p className="flex items-center gap-2 text-sm"><Loader2 className="h-4 w-4 animate-spin" /> Loading…</p>}
        {choices.isError && <p className="text-sm text-destructive">I could not load the list. Say “verify” to try everything.</p>}

        {data && (
          <div className="space-y-4 text-sm">
            <section>
              <h4 className="mb-1 font-medium">Paths</h4>
              {data.paths.length === 0 && <p className="text-muted-foreground">This app has no paths yet.</p>}
              {data.paths.map((p) => (
                <label key={p.slug} className="flex cursor-pointer items-start gap-2 py-1">
                  <input type="checkbox" className="mt-1" checked={paths.includes(p.name)}
                         onChange={() => toggle(paths, setPaths, p.name)} />
                  <span>
                    {p.name}
                    {p.role && <span className="text-muted-foreground"> · {p.role}</span>}
                    {p.screens.length > 0 && <span className="block text-xs text-muted-foreground">{p.screens.join(" → ")}</span>}
                  </span>
                </label>
              ))}
            </section>
            <section>
              <h4 className="mb-1 font-medium">Screens</h4>
              {data.screens.length === 0 && <p className="text-muted-foreground">This app has no screens yet.</p>}
              {data.screens.map((s) => (
                <label key={s.id} className="flex cursor-pointer items-start gap-2 py-1">
                  <input type="checkbox" className="mt-1" checked={screens.includes(s.route)}
                         onChange={() => toggle(screens, setScreens, s.route)} />
                  <span>{s.name} <span className="text-muted-foreground">{s.route}</span></span>
                </label>
              ))}
            </section>
          </div>
        )}

        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button disabled={!message} onClick={() => { onPick(message); onClose(); }} data-verify-picker-run="">
            Verify {paths.length + screens.length || ""} chosen
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
