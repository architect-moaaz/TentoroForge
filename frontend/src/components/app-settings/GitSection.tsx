"use client";

/**
 * Code & Git: the app's code in your organisation's own GitHub repository. Forge pushes every change it makes to
 * the repository's `forge` branch and keeps one pull request open into the default branch; changes made on the
 * default branch come back with "Bring in changes from GitHub" (a file changed on both sides is shown here, never
 * overwritten); any commit can be published.
 */
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CloudDownload, ExternalLink, GitBranch, GitPullRequest, Rocket, Upload } from "lucide-react";

import { GitHubConnection, connectionLine, errorText, type GitHubConnectionView } from "@/components/integrations/GitHubConnection";
import { useDeployStream } from "@/hooks/useDeployStream";
import { api } from "@/lib/api";

export type GitConflict = { path: string; commit: string; subject: string; author: string };
export type GitLink = {
  repo: string; htmlUrl: string | null; defaultBranch: string; forgeBranch: string;
  lastPushedSha: string | null; lastPushedAt: string | null; lastImportedSha: string | null; lastImportedAt: string | null;
  prNumber: number | null; prUrl: string | null; lastError: string | null; lastErrorAt: string | null;
  conflicts: GitConflict[];
};
export type GitStatus = {
  orgId: string;
  connection: GitHubConnectionView;
  link: GitLink | null;
  local: { head: string | null; waiting: number };
  pushing: boolean;
  keptByHand: string[];
};
export type ImportResult = {
  came: { path: string; action: "changed" | "added" | "deleted"; commit: string; author: string }[];
  conflicts: GitConflict[];
  commits: { sha: string; subject: string; author: string }[];
};
export type CommitChoice = { sha: string; short: string; subject: string; author: string; date: string; actor: string;
  where: "forge" | "github" | "both" };

export const gitKey = (projectId: string) => ["app-git", projectId];
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "never");
const ACTION = { changed: "changed", added: "added", deleted: "deleted" } as const;
const WHERE = { forge: "in Forge", github: "on GitHub", both: "in Forge and on GitHub" } as const;

function LinkForm({ projectId, status }: { projectId: string; status: GitStatus }) {
  const qc = useQueryClient();
  const [mode, setMode] = useState<"create" | "existing">("create");
  const [name, setName] = useState("");
  const [priv, setPriv] = useState(true);
  const [repo, setRepo] = useState("");
  const [branch, setBranch] = useState("forge");
  const link = useMutation({
    mutationFn: () => api.post<GitStatus>(`/api/projects/${projectId}/git/link`, mode === "create"
      ? { create: { name, private: priv }, forgeBranch: branch }
      : { repo, forgeBranch: branch }),
    onSuccess: (next) => qc.setQueryData(gitKey(projectId), next),
  });
  const ready = mode === "create" ? Boolean(name.trim()) : /^[^/\s]+\/[^/\s]+$/.test(repo.trim().replace(/^https:\/\/github\.com\//, "").replace(/\.git$/, ""));
  return (
    <form className="space-y-3 rounded-md border p-3" data-git-link-form=""
      onSubmit={(e) => { e.preventDefault(); if (ready) link.mutate(); }}>
      <h4 className="flex items-center gap-2 text-sm font-medium"><GitBranch className="h-4 w-4" /> Link the app to a repository</h4>
      <div className="flex gap-4 text-sm">
        <label className="flex items-center gap-1.5">
          <input type="radio" name="git-mode" checked={mode === "create"} onChange={() => setMode("create")} />
          A new repository in {status.connection.account || "your account"}
        </label>
        <label className="flex items-center gap-1.5">
          <input type="radio" name="git-mode" checked={mode === "existing"} onChange={() => setMode("existing")} />
          One you have
        </label>
      </div>
      {mode === "create" ? (
        <div className="grid gap-2 sm:grid-cols-2">
          <label className="space-y-1 text-xs text-slate-500">
            <span>Repository name</span>
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={100} placeholder="corner-shop"
              aria-label="Repository name"
              className="block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100" />
          </label>
          <label className="flex items-end gap-1.5 pb-1.5 text-sm">
            <input type="checkbox" checked={priv} onChange={(e) => setPriv(e.target.checked)} /> Private
          </label>
        </div>
      ) : (
        <label className="block space-y-1 text-xs text-slate-500">
          <span>Repository (owner/name)</span>
          <input value={repo} onChange={(e) => setRepo(e.target.value)} maxLength={300} placeholder="acme/corner-shop"
            aria-label="Repository"
            className="block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100" />
        </label>
      )}
      <label className="block space-y-1 text-xs text-slate-500">
        <span>The branch Forge pushes to</span>
        <input value={branch} onChange={(e) => setBranch(e.target.value)} maxLength={100} aria-label="Forge branch"
          className="block w-48 rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100" />
      </label>
      <button type="submit" disabled={!ready || link.isPending}
        className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-slate-900">
        {link.isPending ? "Linking…" : mode === "create" ? "Make the repository and link it" : "Link it"}
      </button>
      {link.isError && <p className="text-sm text-red-700 dark:text-red-300">{errorText(link.error)}</p>}
    </form>
  );
}

function PublishCommit({ projectId }: { projectId: string }) {
  const { data } = useQuery({
    queryKey: [...gitKey(projectId), "commits"],
    queryFn: () => api.get<{ commits: CommitChoice[] }>(`/api/projects/${projectId}/git/commits`),
  });
  const [sha, setSha] = useState("");
  const [environment, setEnvironment] = useState<"test" | "production">("test");
  const { events, status, start } = useDeployStream(projectId);
  const commits = data?.commits ?? [];
  useEffect(() => { if (!sha && commits[0]) setSha(commits[0].sha); }, [commits, sha]);
  const last = events.at(-1);
  return (
    <div className="space-y-2 rounded-md border p-3" data-git-publish="">
      <h4 className="flex items-center gap-2 text-sm font-medium"><Rocket className="h-4 w-4" /> Publish a commit</h4>
      <p className="text-xs text-slate-500">Exactly that commit&rsquo;s files are published. What Forge has now is left as it is.</p>
      {!commits.length ? <p className="text-sm text-slate-500">No commits yet.</p> : (
        <div className="flex flex-wrap items-end gap-2">
          <label className="min-w-0 flex-1 space-y-1 text-xs text-slate-500">
            <span>Commit</span>
            <select value={sha} onChange={(e) => setSha(e.target.value)} aria-label="Commit to publish"
              className="block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100">
              {commits.map((c) => (
                <option key={c.sha} value={c.sha}>
                  {c.short} {c.subject} — {c.actor || c.author}, {new Date(c.date).toLocaleDateString()} ({WHERE[c.where]})
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-xs text-slate-500">
            <span>To</span>
            <select value={environment} onChange={(e) => setEnvironment(e.target.value as "test" | "production")}
              aria-label="Publish to"
              className="block rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100">
              <option value="test">Test</option>
              <option value="production">Production</option>
            </select>
          </label>
          <button type="button" disabled={!sha || status === "running"} onClick={() => void start({ environment, commit: sha })}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-slate-900">
            {status === "running" ? "Publishing…" : "Publish this commit"}
          </button>
        </div>
      )}
      {last && (
        <p className={`text-xs ${status === "error" ? "text-red-600" : status === "done" ? "text-emerald-700 dark:text-emerald-300" : "text-slate-500"}`}
          data-git-publish-said="">
          {last.message}
        </p>
      )}
    </div>
  );
}

function Linked({ projectId, status }: { projectId: string; status: GitStatus }) {
  const qc = useQueryClient();
  const link = status.link as GitLink;
  const [result, setResult] = useState<ImportResult | null>(null);
  const settle = (next: GitStatus) => qc.setQueryData(gitKey(projectId), next);
  const push = useMutation({
    mutationFn: () => api.post<GitStatus & { ok: boolean }>(`/api/projects/${projectId}/git/push`),
    onSuccess: settle,
  });
  const pull = useMutation({
    mutationFn: (body: { takeTheirs?: string[]; keepOurs?: string[] } = {}) =>
      api.post<GitStatus & { result: ImportResult }>(`/api/projects/${projectId}/git/pull`, body),
    onSuccess: (next) => { setResult(next.result); settle(next); },
  });
  const unlink = useMutation({
    mutationFn: () => api.delete<GitStatus>(`/api/projects/${projectId}/git/link`),
    onSuccess: settle,
  });
  const conflicts = link.conflicts ?? [];
  return (
    <div className="space-y-4">
      <div className="space-y-2 rounded-md border p-3 text-sm" data-git-status="">
        <p className="flex flex-wrap items-center gap-2">
          <GitBranch className="h-4 w-4" />
          {link.htmlUrl
            ? <a href={link.htmlUrl} target="_blank" rel="noreferrer" className="font-medium underline">{link.repo}</a>
            : <b>{link.repo}</b>}
          <span className="text-slate-500">Forge pushes to <code>{link.forgeBranch}</code>, your changes come from <code>{link.defaultBranch}</code></span>
        </p>
        <p className="text-slate-600 dark:text-slate-300">
          Last push: {link.lastPushedSha ? <code>{link.lastPushedSha.slice(0, 7)}</code> : "none yet"}, {when(link.lastPushedAt)}
          {status.pushing ? " · pushing now…" : status.local.waiting ? ` · ${status.local.waiting} commit(s) not pushed yet` : ""}
        </p>
        <p className="text-slate-600 dark:text-slate-300">Last brought in: {when(link.lastImportedAt)}</p>
        {link.prUrl && (
          <p><a href={link.prUrl} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 underline" data-git-pr="">
            <GitPullRequest className="h-4 w-4" /> Pull request #{link.prNumber} <ExternalLink className="h-3 w-3" />
          </a></p>
        )}
        {link.lastError && (
          <p className="flex items-start gap-1.5 text-red-700 dark:text-red-300" data-git-error="">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" /> {link.lastError} ({when(link.lastErrorAt)})
          </p>
        )}
        <div className="flex flex-wrap gap-2 pt-1">
          <button type="button" onClick={() => push.mutate()} disabled={push.isPending}
            className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-slate-900">
            <Upload className="h-4 w-4" /> {push.isPending ? "Pushing…" : "Push now"}
          </button>
          <button type="button" onClick={() => pull.mutate({})} disabled={pull.isPending}
            className="inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm disabled:opacity-50">
            <CloudDownload className="h-4 w-4" /> {pull.isPending ? "Bringing in…" : "Bring in changes from GitHub"}
          </button>
          <button type="button" onClick={() => unlink.mutate()} disabled={unlink.isPending}
            className="ml-auto rounded-md border px-3 py-1.5 text-xs text-slate-600 disabled:opacity-50 dark:text-slate-300">
            Unlink
          </button>
        </div>
        {[push, pull, unlink].map((m, i) => m.isError && <p key={i} className="text-sm text-red-700 dark:text-red-300">{errorText(m.error)}</p>)}
      </div>

      {result && (
        <div className="space-y-1 rounded-md border p-3 text-sm" data-git-result="">
          <h4 className="font-medium">
            {result.commits.length ? `${result.commits.length} change(s) made on GitHub` : "Nothing new on GitHub"}
          </h4>
          <ul className="space-y-0.5">
            {result.came.map((c) => (
              <li key={c.path}><code className="text-xs">{c.path}</code> <span className="text-slate-500">{ACTION[c.action]} · {c.author}</span></li>
            ))}
          </ul>
        </div>
      )}

      {conflicts.length > 0 && (
        <div className="space-y-2 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm dark:border-amber-800 dark:bg-amber-950" data-git-conflicts="">
          <h4 className="font-medium">Changed on both sides</h4>
          <p className="text-xs text-slate-600 dark:text-slate-300">
            These files were changed on GitHub and in Forge. Forge&rsquo;s version stays until you choose.
          </p>
          <ul className="divide-y">
            {conflicts.map((c) => (
              <li key={c.path} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
                <span><code className="text-xs">{c.path}</code> <span className="text-slate-500">{c.subject} · {c.author}</span></span>
                <span className="flex gap-1.5">
                  <button type="button" onClick={() => pull.mutate({ takeTheirs: [c.path] })} disabled={pull.isPending}
                    className="rounded-md border px-2 py-1 text-xs">Take GitHub&rsquo;s</button>
                  <button type="button" onClick={() => pull.mutate({ keepOurs: [c.path] })} disabled={pull.isPending}
                    className="rounded-md border px-2 py-1 text-xs">Keep Forge&rsquo;s</button>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {status.keptByHand.length > 0 && (
        <details className="rounded-md border p-3 text-sm" data-git-kept="">
          <summary className="cursor-pointer">{status.keptByHand.length} file(s) kept as changed on GitHub</summary>
          <p className="mt-1 text-xs text-slate-500">Forge does not write these again when it brings the app up to date.</p>
          <ul className="mt-1 space-y-0.5">{status.keptByHand.map((p) => <li key={p}><code className="text-xs">{p}</code></li>)}</ul>
        </details>
      )}

      <PublishCommit projectId={projectId} />
    </div>
  );
}

export function GitSection({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: gitKey(projectId),
    queryFn: () => api.get<GitStatus>(`/api/projects/${projectId}/git/link`),
    // While a push runs in the background, its outcome is asked for again.
    refetchInterval: (q) => ((q.state.data as GitStatus | undefined)?.pushing ? 3000 : false),
  });
  if (isLoading) return <p className="text-sm text-slate-500">Reading the app&rsquo;s repository…</p>;
  if (error || !data) return <p className="text-sm text-red-700 dark:text-red-300">{errorText(error) || "Could not read the app's repository."}</p>;
  if (!data.connection.connected) {
    return <GitHubConnection orgId={data.orgId} onChange={() => qc.invalidateQueries({ queryKey: gitKey(projectId) })} />;
  }
  return (
    <div className="space-y-4">
      <p className="text-xs text-slate-500">{connectionLine(data.connection)}</p>
      {data.link ? <Linked projectId={projectId} status={data} /> : <LinkForm projectId={projectId} status={data} />}
    </div>
  );
}
