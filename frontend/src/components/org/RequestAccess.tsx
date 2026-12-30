"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Clock, Lock } from "lucide-react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { FormError } from "./FormError";

/** What the server says of an app this person may not open. */
export interface ClosedApp {
  /** Names the app for a request; it is not the app's id. */
  app: string;
  name: string;
  request: string | null;
  reason?: string;
}

/** The app behind a refused request, or null when it was refused for something else. */
export function closedAppOf(error: unknown): ClosedApp | null {
  const d = (error as { detail?: unknown } | null)?.detail as (ClosedApp & { code?: string }) | undefined;
  return d && typeof d === "object" && d.code === "APP_ACCESS_REQUIRED" ? d : null;
}

/** "Request access", or where the request stands. */
export function RequestAccess({ orgId, app, size = "sm" }: { orgId: string; app: ClosedApp; size?: "sm" | "default" }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const [sent, setSent] = useState(false);
  const ask = useMutation({
    mutationFn: () => api.post(`/api/orgs/${orgId}/app-access/requests`, { app: app.app, note }),
    onSuccess: () => {
      setSent(true);
      setOpen(false);
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "projects"] });
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "portal"] });
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "app-access"] });
    },
  });
  if (app.reason === "inactive") return <p className="text-xs text-muted-foreground">Your entry in People is inactive</p>;
  if (sent || app.request === "pending") {
    return (
      <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
        <Clock className="h-3.5 w-3.5" /> Waiting for an admin
      </span>
    );
  }
  return (
    <>
      <Button size={size} variant="outline" onClick={() => { ask.reset(); setOpen(true); }}>
        {app.request === "rejected" ? "Ask again" : "Request access"}
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-md">
          <form onSubmit={(e) => { e.preventDefault(); ask.mutate(); }}>
            <DialogHeader>
              <DialogTitle>Request access to {app.name}</DialogTitle>
              <DialogDescription>
                {app.request === "rejected" ? "An admin turned down your last request." : "This app is for another department."} An admin will decide.
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-2 py-4">
              <Label htmlFor="access-note">Why you need it (optional)</Label>
              <Textarea id="access-note" value={note} maxLength={500} rows={3} onChange={(e) => setNote(e.target.value)} />
              <FormError error={ask.error} />
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
              <Button type="submit" disabled={ask.isPending}>{ask.isPending ? "Sending..." : "Send request"}</Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}

/** In place of an app somebody may not open. */
export function ClosedAppPanel({ orgId, app }: { orgId: string; app: ClosedApp }) {
  return (
    <div className="flex h-full min-h-[60vh] flex-col items-center justify-center p-8 text-center">
      <span className="mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-muted"><Lock className="h-5 w-5 text-muted-foreground" /></span>
      <h1 className="text-xl font-semibold text-foreground">You can&apos;t open {app.name} yet</h1>
      <p className="mb-5 mt-1 max-w-sm text-sm text-muted-foreground">It is for another department. An admin can let you in.</p>
      <RequestAccess orgId={orgId} app={app} size="default" />
    </div>
  );
}
