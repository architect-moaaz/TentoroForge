"use client";

/**
 * The organisation's GitHub: the platform's GitHub App installed on its account, or a fine-grained personal
 * access token when the platform has no App. Shown on the organisation's Integrations page and, until it is
 * connected, in an app's Code & Git settings. The token is sent once and kept sealed; only its last four
 * characters ever come back.
 */
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Github, KeyRound } from "lucide-react";

import { api } from "@/lib/api";

export type GitHubConnectionView = {
  connected: boolean;
  kind?: "app" | "token";
  account?: string | null;
  accountType?: string | null;
  installationId?: string | null;
  tokenHint?: string | null;
  updatedAt?: string | null;
  appAvailable: boolean;
  appCanVerify: boolean;
};

export const githubKey = (orgId: string) => ["org-github", orgId];

export function errorText(err: unknown): string {
  const detail = (err as { detail?: unknown; message?: unknown } | null)?.detail ?? (err as { message?: unknown } | null)?.message;
  return typeof detail === "string" && detail ? detail : "That did not work. Try again.";
}

/** One line saying how the organisation is connected. Exported for the tests. */
export function connectionLine(c: GitHubConnectionView): string {
  if (!c.connected) return "Not connected.";
  const where = c.account ? `${c.account}${c.accountType === "User" ? " (a personal account)" : ""}` : "GitHub";
  return c.kind === "app"
    ? `Connected to ${where} through the GitHub App (installation ${c.installationId}).`
    : `Connected to ${where} with a personal access token ending ${c.tokenHint}.`;
}

export function GitHubConnection({ orgId, onChange }: { orgId: string; onChange?: () => void }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: githubKey(orgId),
    queryFn: () => api.get<GitHubConnectionView>(`/api/orgs/${orgId}/git/github`),
  });
  const [token, setToken] = useState("");
  const [account, setAccount] = useState("");
  const [said, setSaid] = useState("");
  const [installError, setInstallError] = useState("");
  const told = useRef(onChange);
  told.current = onChange;

  const changed = () => {
    qc.invalidateQueries({ queryKey: githubKey(orgId) });
    told.current?.();
  };

  const connect = useMutation({
    mutationFn: () => api.put<GitHubConnectionView>(`/api/orgs/${orgId}/git/github`, { token, account }),
    onSuccess: () => { setToken(""); changed(); },
  });
  const disconnect = useMutation({
    mutationFn: () => api.delete<GitHubConnectionView>(`/api/orgs/${orgId}/git/github`),
    onSuccess: changed,
  });

  // The install window tells this card when GitHub sent it back.
  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      const msg = e.data as { source?: string; github?: string; account?: string; reason?: string } | null;
      if (!msg || msg.source !== "forge-github") return;
      if (msg.github === "connected") { setSaid(`Connected to ${msg.account || "GitHub"}.`); changed(); }
      else setInstallError(msg.reason || "GitHub was not connected.");
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId]);

  const install = async () => {
    setInstallError(""); setSaid("");
    // Opened inside the click so the browser lets it open; pointed at GitHub once the address is known.
    const popup = window.open("", "forge-github-install", "width=1020,height=760");
    try {
      const body = await api.post<{ url: string }>(`/api/orgs/${orgId}/git/github/install`,
        { return_to: window.location.href, popup: Boolean(popup) });
      if (popup) popup.location.href = body.url;
      else window.location.href = body.url;
    } catch (err) {
      popup?.close();
      setInstallError(errorText(err));
    }
  };

  if (isLoading) return <p className="text-sm text-slate-500">Reading how your organisation reaches GitHub…</p>;
  if (error || !data) return <p className="text-sm text-red-700 dark:text-red-300">Could not read the GitHub connection.</p>;

  if (data.connected) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-3" data-github-connection="connected">
        <p className="flex items-start gap-2 text-sm">
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
          <span>{connectionLine(data)}</span>
        </p>
        <button type="button" onClick={() => disconnect.mutate()} disabled={disconnect.isPending}
          className="rounded-md border px-2.5 py-1 text-xs disabled:opacity-50">
          {disconnect.isPending ? "Disconnecting…" : "Disconnect"}
        </button>
        {disconnect.isError && <p className="w-full text-xs text-red-600">{errorText(disconnect.error)}</p>}
      </div>
    );
  }

  return (
    <div className="space-y-3 rounded-md border p-3" data-github-connection="unset">
      <h4 className="flex items-center gap-2 text-sm font-medium"><Github className="h-4 w-4" /> Connect your organisation&rsquo;s GitHub</h4>
      {data.appAvailable && (
        <div className="space-y-1">
          <button type="button" onClick={() => void install()}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white dark:bg-white dark:text-slate-900">
            Install the GitHub App
          </button>
          <p className="text-xs text-slate-500">
            Choose the GitHub account and the repositories Forge may use. Nothing else of yours is reachable.
          </p>
          {said && <p className="text-xs text-emerald-700 dark:text-emerald-300">{said}</p>}
          {installError && <p className="text-xs text-red-600">{installError}</p>}
        </div>
      )}
      <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); if (token.trim()) connect.mutate(); }}>
        <p className="flex items-center gap-2 text-xs font-medium text-slate-600 dark:text-slate-300">
          <KeyRound className="h-3.5 w-3.5" />
          {data.appAvailable ? "Or use a fine-grained personal access token" : "Use a fine-grained personal access token"}
        </p>
        <p className="text-xs text-slate-500">
          Give it Contents and Pull requests (read and write) on the repositories your apps will use, and
          Administration (write) if Forge should make new repositories.
        </p>
        <div className="grid gap-2 sm:grid-cols-2">
          <label className="space-y-1 text-xs text-slate-500">
            <span>Token</span>
            <input type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)}
              aria-label="GitHub token" placeholder="github_pat_…"
              className="block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100" />
          </label>
          <label className="space-y-1 text-xs text-slate-500">
            <span>GitHub organisation for new repositories (optional)</span>
            <input value={account} onChange={(e) => setAccount(e.target.value)} maxLength={100}
              aria-label="GitHub organisation" placeholder="your own account when left empty"
              className="block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100" />
          </label>
        </div>
        <button type="submit" disabled={!token.trim() || connect.isPending}
          className="rounded-md border px-3 py-1.5 text-sm disabled:opacity-50">
          {connect.isPending ? "Checking the token…" : "Connect with this token"}
        </button>
        {connect.isError && <p className="text-xs text-red-600">{errorText(connect.error)}</p>}
      </form>
    </div>
  );
}
