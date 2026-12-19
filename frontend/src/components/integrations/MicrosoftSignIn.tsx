"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, Copy, Loader2, Mail } from "lucide-react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";

export interface MicrosoftSignInStatus {
  redirect_uri: string;
  missing: string[];
  signed_in: boolean;
  signed_in_at: string | null;
}

/** The words under the button, from what the server says. Exported for the tests. */
export function signInLine(status: MicrosoftSignInStatus): string {
  if (status.missing.length) return `Set ${status.missing.join(", ")} above and save first: the sign-in goes through your own Entra application.`;
  if (!status.signed_in) return "No mailbox is signed in: the apps sign in as the application itself (application permission Mail.Send).";
  const at = status.signed_in_at ? new Date(status.signed_in_at) : null;
  const when = at && !Number.isNaN(at.getTime()) ? ` on ${at.toLocaleString()}` : "";
  return `A mailbox is signed in${when}. The apps send as it. Publish each app again for it to take a new sign-in.`;
}

/**
 * Sign in with Microsoft, on the Microsoft 365 (Outlook API) card.
 *
 * A Microsoft 365 resold by GoDaddy keeps Global Administrator for the reseller, so the application
 * permission Mail.Send can never be consented to there. Signing in one mailbox (delegated Mail.Send,
 * which its owner consents to) lets the apps send as it instead. The server keeps the refresh token
 * sealed and never shows it; this only starts the sign-in and says whether it is there.
 */
export function MicrosoftSignIn({ orgId, onSignedIn }: { orgId: string; onSignedIn?: () => void }) {
  const [status, setStatus] = useState<MicrosoftSignInStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [said, setSaid] = useState("");
  const poll = useRef<ReturnType<typeof setInterval> | null>(null);
  const before = useRef<string | null>(null);
  const told = useRef(onSignedIn);
  told.current = onSignedIn;
  const path = `/api/orgs/${orgId}/integrations/msgraph/sign-in`;

  const refresh = useCallback(async (): Promise<MicrosoftSignInStatus | null> => {
    try {
      const body = await api.get<MicrosoftSignInStatus>(path);
      setStatus(body);
      return body;
    } catch {
      return null;
    }
  }, [path]);

  const stopPolling = () => {
    if (poll.current) clearInterval(poll.current);
    poll.current = null;
  };

  useEffect(() => {
    void refresh();
    const onMessage = (e: MessageEvent) => {
      const data = e.data as { source?: string; msgraph?: string; reason?: string; mailbox?: string; note?: string } | null;
      if (!data || data.source !== "forge-msgraph") return;
      stopPolling();
      setBusy(false);
      if (data.msgraph === "connected") {
        setSaid(`Signed in as ${data.mailbox || "the mailbox you chose"}.${data.note ? ` ${data.note}` : ""}`);
        void refresh();
        told.current?.();
      } else setError(data.reason || "Microsoft 365 was not signed in.");
    };
    window.addEventListener("message", onMessage);
    return () => {
      window.removeEventListener("message", onMessage);
      stopPolling();
    };
  }, [refresh]);

  const signIn = async () => {
    setError("");
    setSaid("");
    setBusy(true);
    before.current = status?.signed_in_at ?? null;
    // Opened inside the click so the browser lets it open; pointed at Microsoft once the address is known.
    const popup = window.open("", "forge-msgraph-sign-in", "width=520,height=720");
    try {
      const body = await api.post<{ url: string }>(path, { return_to: window.location.href, popup: Boolean(popup) });
      if (!popup) {
        window.location.href = body.url;
        return;
      }
      popup.location.href = body.url;
      const started = Date.now();
      stopPolling();
      // Microsoft's pages may cut the window off from this one, so the status is asked for too.
      poll.current = setInterval(async () => {
        const now = await refresh();
        const changed = Boolean(now?.signed_in_at && now.signed_in_at !== before.current);
        if (changed || popup.closed || Date.now() - started > 5 * 60_000) {
          stopPolling();
          setBusy(false);
          if (changed) told.current?.();
          else if (popup.closed) setError("The Microsoft window was closed before the sign-in finished.");
        }
      }, 2000);
    } catch (err) {
      popup?.close();
      setBusy(false);
      setError(err instanceof Error ? err.message : "Could not start the sign-in. Try again.");
    }
  };

  if (!status) return null;
  return (
    <div className="space-y-2 rounded-md border p-3" data-testid="msgraph-sign-in">
      <p className="text-sm font-medium">Or send as one signed-in mailbox</p>
      <p className="text-xs text-muted-foreground">
        For a Microsoft 365 bought through GoDaddy or another reseller, where no one in your organisation can grant
        admin consent: add the delegated permission Mail.Send instead, add this address to the Entra app as a Web
        redirect URI, then sign in as the mailbox the apps send from.
      </p>
      <div className="flex items-center gap-2">
        <code className="min-w-0 flex-1 truncate rounded bg-muted px-2 py-1 text-xs" title={status.redirect_uri}>{status.redirect_uri}</code>
        <Button type="button" variant="outline" size="icon" title="Copy the redirect URI"
                onClick={() => void navigator.clipboard?.writeText(status.redirect_uri)}>
          <Copy className="h-4 w-4" />
        </Button>
      </div>
      <Button type="button" variant="outline" onClick={() => void signIn()} disabled={busy || status.missing.length > 0}>
        {busy ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Mail className="mr-2 h-4 w-4" />}
        {status.signed_in ? "Sign in again with Microsoft" : "Sign in with Microsoft"}
      </Button>
      <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
        {status.signed_in && <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />}
        <span>{signInLine(status)}</span>
      </p>
      {said && <p className="text-xs text-emerald-700 dark:text-emerald-300">{said}</p>}
      {error && <p className="text-xs text-red-600">{error}</p>}
      <p className="text-xs text-muted-foreground">
        A password change or a revoked session ends the sign-in: the apps then say so on each message, and someone signs in here again.
      </p>
    </div>
  );
}
