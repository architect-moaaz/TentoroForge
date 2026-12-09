"use client";

/**
 * "This skill says the same kind of thing as one already in use." Two skills on one subject can
 * disagree, so the person removes the ones they do not want and only then is the new one added.
 * Every clashing skill has to go for the new one to come in (any left would still clash), so this
 * is one decision: replace them, or keep things as they are.
 */
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { ClashRef } from "@/lib/skills";

export function ReplaceDialog({
  skillName, clashes, where, busy, onConfirm, onCancel,
}: {
  skillName: string;
  clashes: ClashRef[];
  /** "this app" or "every app". */
  where: string;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const many = clashes.length > 1;
  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onCancel(); }}>
      <DialogContent data-testid="replace-dialog">
        <DialogHeader>
          <DialogTitle>{skillName} overlaps {many ? "skills" : "a skill"} already in use</DialogTitle>
          <DialogDescription>
            Two skills on the same subject can disagree, and the builders would follow neither well. To use{" "}
            <b>{skillName}</b> in {where}, {many ? "these have" : "this has"} to be removed from it:
          </DialogDescription>
        </DialogHeader>
        <ul className="space-y-2" data-testid="replace-list">
          {clashes.map((c) => (
            <li key={c.ref} className="rounded-lg border p-3 text-sm">
              <p className="font-medium">{c.name}</p>
              <p className="text-xs text-muted-foreground">{c.why}</p>
            </li>
          ))}
        </ul>
        <DialogFooter>
          <Button variant="outline" onClick={onCancel} disabled={busy} data-testid="replace-cancel">Keep what I have</Button>
          <Button onClick={onConfirm} disabled={busy} data-testid="replace-confirm">
            {busy && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}Remove {many ? "them" : "it"} and use {skillName}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
