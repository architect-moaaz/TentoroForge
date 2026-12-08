"use client";
// Share: people, roles and teams; whose rows they see; and anyone-with-the-link
// (spec §4). Nothing is seen until it is shared.

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Link2, Loader2, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2, type LinkInfo, type Principal, type Share } from "@/lib/data-studio";

export function ShareDialog({ orgId, itemId, kind, name, filterOptions, linksAllowed, onClose }: {
  orgId: string; itemId: string; kind: string; name: string;
  filterOptions: { label: string; choices: string[] }[]; linksAllowed: boolean; onClose: () => void;
}) {
  const qc = useQueryClient();
  const { data: people } = useQuery({ queryKey: ["studio-people", orgId], queryFn: () => studio2.people(orgId) });
  const { data: current } = useQuery({ queryKey: ["studio-shares", orgId, itemId], queryFn: () => studio2.shares(orgId, itemId) });
  const [shares, setShares] = useState<Share[] | null>(null);
  const [rows, setRows] = useState<"own" | "same" | null>(null);
  const [find, setFind] = useState("");
  const list = shares ?? current?.shares ?? [];
  const rowMode = rows ?? current?.rows ?? "own";
  const everyone: Principal[] = useMemo(() => [...(people?.levels ?? []), ...(people?.roles ?? []), ...(people?.teams ?? []), ...(people?.people ?? [])], [people]);
  const nameOf = (s: Share) => everyone.find((p) => p.kind === s.principal_kind && p.id === s.principal_id)?.name ?? s.principal_id;
  const matches = find.trim()
    ? everyone.filter((p) => `${p.name} ${p.email ?? ""}`.toLowerCase().includes(find.trim().toLowerCase())
        && !list.some((s) => s.principal_kind === p.kind && s.principal_id === p.id)).slice(0, 8)
    : [];
  const save = useMutation({
    mutationFn: () => studio2.setShares(orgId, itemId, list, kind === "board" || kind === "report" ? rowMode : undefined),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["studio-shares", orgId, itemId] }); onClose(); },
  });
  const kindWord = (p: Principal) => ({ user: "Person", member_role: "Level", role: "Role", team: "Team" } as const)[p.kind];

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/30 p-4 sm:p-10" onClick={onClose}>
      <section role="dialog" aria-modal="true" aria-label={`Share ${name}`} onClick={(e) => e.stopPropagation()}
        className="w-full max-w-xl space-y-5 rounded-2xl bg-white p-6 shadow-2xl dark:bg-slate-900">
        <div className="flex items-center justify-between gap-3">
          <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Share “{name}”</h2>
          <button type="button" aria-label="Close" onClick={onClose} className="rounded p-1 hover:bg-slate-100 dark:hover:bg-slate-800"><X className="h-4 w-4" /></button>
        </div>
        <div className="relative">
          <label htmlFor="share-find" className="sr-only">Add people, roles or teams</label>
          <input id="share-find" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Add people, roles or teams"
            className="w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm dark:border-slate-700 dark:bg-slate-950" />
          {matches.length > 0 && (
            <ul className="absolute z-10 mt-1 w-full overflow-hidden rounded-lg border border-slate-200 bg-white shadow-lg dark:border-slate-700 dark:bg-slate-900">
              {matches.map((p) => (
                <li key={`${p.kind}:${p.id}`}>
                  <button type="button" className="flex w-full items-center justify-between px-3 py-2 text-left text-sm hover:bg-slate-50 dark:hover:bg-slate-800"
                    onClick={() => { setShares([...list, { principal_kind: p.kind, principal_id: p.id, level: "viewer" }]); setFind(""); }}>
                    <span>{p.name}{p.email ? <span className="ml-2 text-xs text-slate-500">{p.email}</span> : null}</span>
                    <span className="text-xs text-slate-500">{kindWord(p)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <ul className="divide-y divide-slate-100 dark:divide-slate-800">
          <li className="flex items-center justify-between py-2 text-sm"><span>The owner</span><span className="text-slate-500">Owner</span></li>
          {list.map((s, i) => (
            <li key={`${s.principal_kind}:${s.principal_id}`} className="flex items-center justify-between gap-3 py-2 text-sm">
              <span className="truncate">{nameOf(s)}</span>
              <span className="flex items-center gap-2">
                <select value={s.level} aria-label={`What ${nameOf(s)} can do`}
                  onChange={(e) => setShares(list.map((x, k) => (k === i ? { ...x, level: e.target.value as Share["level"] } : x)))}
                  className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-950">
                  <option value="viewer">Can view</option><option value="editor">Can edit</option>
                </select>
                <button type="button" aria-label={`Stop sharing with ${nameOf(s)}`} onClick={() => setShares(list.filter((_, k) => k !== i))}><X className="h-3.5 w-3.5" /></button>
              </span>
            </li>
          ))}
        </ul>
        {(kind === "board" || kind === "report") && (
          <fieldset className="space-y-2">
            <legend className="mb-1 text-sm font-semibold text-slate-900 dark:text-white">Which rows do they see?</legend>
            <label className="flex gap-2 text-sm"><input type="radio" name="rows" checked={rowMode === "own"} onChange={() => setRows("own")} className="mt-1" />
              <span><b>Each person sees their own slice</b><br /><span className="text-slate-500">Only what their role in each app lets them see.</span></span></label>
            <label className="flex gap-2 text-sm"><input type="radio" name="rows" checked={rowMode === "same"} onChange={() => setRows("same")} className="mt-1" />
              <span><b>Everyone sees the same numbers</b><br /><span className="text-slate-500">They see what the owner can see.</span></span></label>
            {rowMode === "same" && <p className="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:bg-amber-950 dark:text-amber-200">People you share with will see totals from data they can’t open themselves. Every view is logged.</p>}
          </fieldset>
        )}
        {save.isError && <p className="text-sm text-red-700">{save.error instanceof ApiError ? save.error.message : "Could not save."}</p>}
        {(kind === "board" || kind === "report") && (linksAllowed
          ? <Links orgId={orgId} itemId={itemId} filterOptions={filterOptions} />
          : <p className="text-xs text-slate-500">Sharing by link is turned off for your organisation.</p>)}
        <div className="flex justify-end">
          <button type="button" onClick={() => save.mutate()} disabled={save.isPending}
            className="rounded-lg bg-blue-600 px-5 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-60">
            {save.isPending ? "Saving…" : "Done"}
          </button>
        </div>
      </section>
    </div>
  );
}

function Links({ orgId, itemId, filterOptions }: { orgId: string; itemId: string; filterOptions: { label: string; choices: string[] }[] }) {
  const qc = useQueryClient();
  const { data: links } = useQuery({ queryKey: ["studio-links", orgId, itemId], queryFn: () => studio2.links(orgId, itemId) });
  const [open, setOpen] = useState(false);
  const [cutLabel, setCutLabel] = useState("");
  const [cutValue, setCutValue] = useState("");
  const [mode, setMode] = useState<"view" | "edit">("view");
  const [days, setDays] = useState("30");
  const [password, setPassword] = useState("");
  const [domain, setDomain] = useState("");
  const [allowExport, setAllowExport] = useState(true);
  const [made, setMade] = useState<LinkInfo | null>(null);
  const [copied, setCopied] = useState(false);
  const make = useMutation({
    mutationFn: () => studio2.makeLink(orgId, itemId, {
      cut: cutLabel && cutValue ? [{ label: cutLabel, value: cutValue }] : [],
      cut_label: cutLabel && cutValue ? `${cutLabel}: ${cutValue} only` : "All of it",
      mode, expires_in_days: days === "never" ? null : Number(days), password: password || null,
      email_domain: domain || null, allow_export: allowExport,
    }),
    onSuccess: (l) => { setMade(l); setOpen(false); qc.invalidateQueries({ queryKey: ["studio-links", orgId, itemId] }); },
  });
  const revoke = useMutation({
    mutationFn: (id: string) => studio2.revokeLink(orgId, itemId, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-links", orgId, itemId] }),
  });
  const url = made?.token ? `${typeof window !== "undefined" ? window.location.origin : ""}/s/${made.token}` : "";
  const live = (links ?? []).filter((l) => !l.revoked);
  const choices = filterOptions.find((f) => f.label === cutLabel)?.choices ?? [];

  return (
    <div className="space-y-3 rounded-xl bg-slate-50 p-4 dark:bg-slate-950">
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-2 text-sm font-semibold"><Link2 className="h-4 w-4" />Anyone with the link</span>
        {!open && <button type="button" onClick={() => setOpen(true)} className="text-sm font-medium text-blue-700 hover:underline dark:text-blue-300">Make a link</button>}
      </div>
      {made?.token && (
        <div className="space-y-1">
          <div className="flex gap-2">
            <input readOnly value={url} aria-label="The new link" className="min-w-0 flex-1 rounded-md border border-slate-300 bg-white px-2 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900" />
            <button type="button" onClick={() => { navigator.clipboard?.writeText(url); setCopied(true); }}
              className="inline-flex items-center gap-1 rounded-md border border-slate-300 px-2.5 py-1.5 text-xs dark:border-slate-700">
              {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}{copied ? "Copied" : "Copy"}
            </button>
          </div>
          <p className="text-xs text-slate-500">Copy it now — for safety it is shown only this once.</p>
        </div>
      )}
      {open && (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-xs text-slate-500">Shows only rows where
            <select value={cutLabel} onChange={(e) => { setCutLabel(e.target.value); setCutValue(""); }} className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900">
              <option value="">— all of it —</option>{filterOptions.map((f) => <option key={f.label} value={f.label}>{f.label}</option>)}
            </select>
          </label>
          <label className="text-xs text-slate-500">is
            <select value={cutValue} disabled={!cutLabel} onChange={(e) => setCutValue(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900">
              <option value="">—</option>{choices.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
          <label className="text-xs text-slate-500">They can
            <select value={mode} onChange={(e) => setMode(e.target.value as "view" | "edit")} className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900">
              <option value="view">View</option><option value="edit">Change the filters</option>
            </select>
          </label>
          <label className="text-xs text-slate-500">Ends
            <select value={days} onChange={(e) => setDays(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900">
              <option value="7">in 7 days</option><option value="30">in 30 days</option><option value="90">in 90 days</option><option value="never">never</option>
            </select>
          </label>
          <label className="text-xs text-slate-500">Password (optional)
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900" />
          </label>
          <label className="text-xs text-slate-500">Only addresses at (optional)
            <input value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="example.com" className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900" />
          </label>
          <label className="flex items-center gap-2 text-sm sm:col-span-2"><input type="checkbox" checked={allowExport} onChange={(e) => setAllowExport(e.target.checked)} />Allow export</label>
          <p className="text-xs text-slate-500 sm:col-span-2">Sensitive fields are never shown on a link. You can turn a link off at any time.</p>
          <div className="flex gap-2 sm:col-span-2">
            <button type="button" onClick={() => make.mutate()} disabled={make.isPending}
              className="inline-flex items-center gap-1.5 rounded-md bg-blue-600 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60">
              {make.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}Make the link
            </button>
            <button type="button" onClick={() => setOpen(false)} className="rounded-md px-3 py-1.5 text-sm">Cancel</button>
          </div>
          {make.isError && <p className="text-sm text-red-700 sm:col-span-2">{make.error instanceof ApiError ? make.error.message : "Could not make the link."}</p>}
        </div>
      )}
      {live.length > 0 && (
        <ul className="space-y-1 text-xs">
          {live.map((l) => (
            <li key={l.id} className="flex items-center justify-between gap-2">
              <span>…{l.last4} · {l.cut_label} · {l.mode === "edit" ? "can change filters" : "view"}{l.password ? " · password" : ""}{l.email_domain ? ` · @${l.email_domain}` : ""} · opened {l.opens}×{l.expires_at ? ` · ends ${new Date(l.expires_at).toLocaleDateString()}` : ""}</span>
              <button type="button" onClick={() => revoke.mutate(l.id)} className="font-medium text-red-700 hover:underline">Turn off</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
