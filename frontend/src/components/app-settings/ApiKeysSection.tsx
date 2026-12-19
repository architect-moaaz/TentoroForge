"use client";

/**
 * API keys: for a system that calls this app's data without a person signed in
 * (another app, a script, an integration). Every data API of the app answers a
 * signed-in person or one of these keys, and nobody else. A key is for Test or
 * Production and acts as one of the app's roles. It is shown once, when made.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, KeyRound } from "lucide-react";

import { api } from "@/lib/api";

export type ApiKeyRow = {
  id: string;
  environment: "test" | "production";
  label: string;
  role: string;
  last4: string;
  createdAt: string | null;
  lastUsedAt: string | null;
  revokedAt: string | null;
};
export type ApiKeys = {
  keys: ApiKeyRow[];
  roles: string[];
  environments: { test: boolean; production: boolean };
  header: string;
  paths: string[];
};

export const apiKeysKey = (projectId: string) => ["api-keys", projectId];
const SIDE = { test: "Test", production: "Production" } as const;
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "never");

function errorText(err: unknown): string {
  const detail = (err as { detail?: unknown; message?: unknown } | null)?.detail ?? (err as { message?: unknown } | null)?.message;
  return typeof detail === "string" && detail ? detail : "That did not work. Try again.";
}

export function ApiKeysSection({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: apiKeysKey(projectId),
    queryFn: () => api.get<ApiKeys>(`/api/projects/${projectId}/api-keys`),
  });
  const [environment, setEnvironment] = useState<"test" | "production">("test");
  const [role, setRole] = useState("");
  const [label, setLabel] = useState("");
  const [made, setMade] = useState<{ key: string; row: ApiKeyRow } | null>(null);
  const [copied, setCopied] = useState(false);

  const create = useMutation({
    mutationFn: () => api.post<{ key: string; row: ApiKeyRow }>(`/api/projects/${projectId}/api-keys`,
      { environment, role: role || data?.roles[0] || "", label }),
    onSuccess: (res) => {
      setMade(res); setCopied(false); setLabel("");
      qc.invalidateQueries({ queryKey: apiKeysKey(projectId) });
    },
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api.delete<{ row: ApiKeyRow }>(`/api/projects/${projectId}/api-keys/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: apiKeysKey(projectId) }),
  });

  if (isLoading) return <p className="text-sm text-slate-500">Reading the app&rsquo;s API keys…</p>;
  if (error || !data) return <p className="text-sm text-red-700 dark:text-red-300">Could not read the app&rsquo;s API keys.</p>;

  const canMake = data.environments[environment] && data.roles.length > 0;
  return (
    <div className="space-y-4">
      <ul className="list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-300">
        <li>The app&rsquo;s data APIs (<code>{data.paths.join("</code>, <code>")}</code>) answer only a signed-in person or a key made here. Nothing is open to an anonymous caller.</li>
        <li>A key acts as the role you choose: it reads and runs exactly what that role may, under every rule the app has.</li>
        <li>Send it as <code>{data.header}</code> (or <code>X-Forge-Key: &lt;key&gt;</code>). A Test key opens the Test app only.</li>
      </ul>

      <form
        className="space-y-3 rounded-md border p-3"
        onSubmit={(e) => { e.preventDefault(); if (canMake) create.mutate(); }}
      >
        <h4 className="flex items-center gap-2 text-sm font-medium"><KeyRound className="h-4 w-4" /> Make a key</h4>
        <div className="grid gap-3 sm:grid-cols-3">
          <label className="space-y-1 text-xs text-slate-500">
            <span>Environment</span>
            <select value={environment} onChange={(e) => setEnvironment(e.target.value as "test" | "production")}
              className="block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100">
              <option value="test">Test{data.environments.test ? "" : " (not published)"}</option>
              <option value="production">Production{data.environments.production ? "" : " (not published)"}</option>
            </select>
          </label>
          <label className="space-y-1 text-xs text-slate-500">
            <span>Acts as role</span>
            <select value={role || data.roles[0] || ""} onChange={(e) => setRole(e.target.value)}
              className="block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100">
              {data.roles.map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </label>
          <label className="space-y-1 text-xs text-slate-500">
            <span>Name (who uses it)</span>
            <input value={label} onChange={(e) => setLabel(e.target.value)} maxLength={80} placeholder="e.g. Payroll sync"
              className="block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100" />
          </label>
        </div>
        {!data.environments[environment] && (
          <p className="text-xs text-amber-700 dark:text-amber-300">Publish the app to {SIDE[environment]} first: a key is written into that version&rsquo;s own database.</p>
        )}
        <button type="submit" disabled={!canMake || create.isPending}
          className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-slate-900">
          {create.isPending ? "Making the key…" : "Make key"}
        </button>
        {create.isError && <p className="text-sm text-red-700 dark:text-red-300">{errorText(create.error)}</p>}
      </form>

      {made && (
        <div className="space-y-2 rounded-md border border-emerald-300 bg-emerald-50 p-3 dark:border-emerald-800 dark:bg-emerald-950" data-api-key-made="">
          <p className="text-sm font-medium">Copy this key now. It is not shown again.</p>
          <div className="flex items-center gap-2">
            <code className="min-w-0 flex-1 break-all rounded bg-white px-2 py-1 text-xs dark:bg-slate-900">{made.key}</code>
            <button type="button" aria-label="Copy the key"
              onClick={() => { void navigator.clipboard?.writeText(made.key); setCopied(true); }}
              className="rounded-md border px-2 py-1 text-xs">
              {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
            </button>
          </div>
          <p className="text-xs text-slate-500">{SIDE[made.row.environment]} · acts as {made.row.role}</p>
        </div>
      )}

      <div className="space-y-2">
        <h4 className="text-sm font-medium">Keys ({data.keys.filter((k) => !k.revokedAt).length} active)</h4>
        {!data.keys.length && <p className="text-sm text-slate-500">No keys yet.</p>}
        <ul className="divide-y rounded-md border text-sm" data-api-keys="">
          {data.keys.map((k) => (
            <li key={k.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
              <span className={k.revokedAt ? "text-slate-400 line-through" : ""}>
                <b>{k.label || "Unnamed key"}</b> <code className="text-xs">fk_…{k.last4}</code>{" "}
                <span className="text-slate-500">{SIDE[k.environment]} · {k.role} · last used {when(k.lastUsedAt)}</span>
              </span>
              {k.revokedAt
                ? <span className="text-xs text-slate-500">revoked {when(k.revokedAt)}</span>
                : (
                  <button type="button" disabled={revoke.isPending}
                    onClick={() => { if (window.confirm(`Revoke “${k.label || "this key"}”? Anything using it stops working at once.`)) revoke.mutate(k.id); }}
                    className="rounded-md border border-red-300 px-2 py-1 text-xs text-red-700 disabled:opacity-50 dark:border-red-800 dark:text-red-300">
                    Revoke
                  </button>
                )}
            </li>
          ))}
        </ul>
        {revoke.isError && <p className="text-sm text-red-700 dark:text-red-300">{errorText(revoke.error)}</p>}
      </div>
    </div>
  );
}
