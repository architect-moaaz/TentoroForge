"use client";
// Share: people, roles and teams; whose rows they see; and anyone-with-the-link
// (spec §4). Nothing is seen until it is shared.

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Link2, Search, UserRound, Users, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2, type LinkInfo, type Principal, type Share } from "@/lib/data-studio";
import { Badge, btn, Busy, Dialog, field, Label, Notice, pick } from "@/components/data-studio/kit";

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
  const kindWord = (k: Principal["kind"]) => ({ user: "Person", member_role: "Level", role: "Role", team: "Team" } as const)[k];
  const dashboardish = kind === "board" || kind === "report";

  return (
    <Dialog title={`Share “${name}”`} onClose={onClose} width="max-w-xl"
      footer={<>
        {save.isError && <span className="mr-auto text-sm text-ds-bad">{save.error instanceof ApiError ? save.error.message : "Sharing could not be saved."}</span>}
        <button type="button" onClick={onClose} className={btn("quiet")}>Cancel</button>
        <button type="button" onClick={() => save.mutate()} disabled={save.isPending} className={btn("primary")}><Busy on={save.isPending} />Save sharing</button>
      </>}>
      <div className="relative">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ds-ink-3" aria-hidden="true" />
        <label htmlFor="share-find" className="sr-only">Add people, roles or teams</label>
        <input id="share-find" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Add people, roles or teams" autoComplete="off"
          className={`${field} h-11 pl-9`} />
        {matches.length > 0 && (
          <ul className="absolute z-10 mt-1 w-full overflow-hidden rounded-xl border border-ds-line bg-ds-paper shadow-lg">
            {matches.map((p) => (
              <li key={`${p.kind}:${p.id}`}>
                <button type="button" className="flex w-full items-center justify-between gap-3 px-3 py-2.5 text-left text-sm hover:bg-ds-wash"
                  onClick={() => { setShares([...list, { principal_kind: p.kind, principal_id: p.id, level: "viewer" }]); setFind(""); }}>
                  <span className="min-w-0 truncate text-ds-ink">{p.name}{p.email ? <span className="ml-2 text-xs text-ds-ink-3">{p.email}</span> : null}</span>
                  <Badge>{kindWord(p.kind)}</Badge>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <ul className="divide-y divide-ds-line rounded-xl border border-ds-line">
        <li className="flex items-center justify-between gap-3 px-4 py-2.5 text-sm">
          <span className="flex items-center gap-2.5 text-ds-ink"><UserRound className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />The owner</span>
          <span className="text-[13px] text-ds-ink-2">Owner</span>
        </li>
        {list.map((s, i) => (
          <li key={`${s.principal_kind}:${s.principal_id}`} className="flex items-center justify-between gap-3 px-4 py-2 text-sm">
            <span className="flex min-w-0 items-center gap-2.5 text-ds-ink">
              {s.principal_kind === "user" ? <UserRound className="h-4 w-4 shrink-0 text-ds-ink-3" aria-hidden="true" /> : <Users className="h-4 w-4 shrink-0 text-ds-ink-3" aria-hidden="true" />}
              <span className="truncate">{nameOf(s)}</span>
              {s.principal_kind !== "user" && <Badge>{kindWord(s.principal_kind)}</Badge>}
            </span>
            <span className="flex items-center gap-1">
              <select value={s.level} aria-label={`What ${nameOf(s)} can do`}
                onChange={(e) => setShares(list.map((x, k) => (k === i ? { ...x, level: e.target.value as Share["level"] } : x)))} className={`${pick} py-1 text-[13px]`}>
                <option value="viewer">Can view</option><option value="editor">Can edit</option>
              </select>
              <button type="button" aria-label={`Stop sharing with ${nameOf(s)}`} onClick={() => setShares(list.filter((_, k) => k !== i))}
                className="rounded-md p-1.5 text-ds-ink-3 hover:bg-ds-bad-soft hover:text-ds-bad"><X className="h-3.5 w-3.5" /></button>
            </span>
          </li>
        ))}
        {!list.length && <li className="px-4 py-3 text-[13px] text-ds-ink-3">Not shared with anyone yet. Only you can see it.</li>}
      </ul>
      {dashboardish && (
        <fieldset className="space-y-2">
          <legend className="mb-2 text-sm font-semibold text-ds-ink">Which rows do they see?</legend>
          {([["own", "Each person sees their own", "Only the rows their role in each app lets them see."],
             ["same", "Everyone sees the same numbers", "They see what the owner can see."]] as const).map(([v, t, about]) => (
            <label key={v} className={`flex cursor-pointer gap-3 rounded-xl border p-3.5 text-sm transition-colors ${rowMode === v ? "border-ds-act bg-ds-act-soft/60" : "border-ds-line hover:border-ds-ink-3"}`}>
              <input type="radio" name="rows" checked={rowMode === v} onChange={() => setRows(v)} className="mt-0.5 accent-[var(--ds-act)]" />
              <span><span className="block font-medium text-ds-ink">{t}</span><span className="block text-[13px] text-ds-ink-2">{about}</span></span>
            </label>
          ))}
          {rowMode === "same" && <Notice tone="warn">People you share with will see totals from rows they can’t open themselves. Every view is logged.</Notice>}
        </fieldset>
      )}
      {dashboardish && (linksAllowed
        ? <Links orgId={orgId} itemId={itemId} filterOptions={filterOptions} />
        : <p className="text-[13px] text-ds-ink-3">Sharing by link is turned off for your organisation.</p>)}
    </Dialog>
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
    onSuccess: (l) => { setMade(l); setCopied(false); setOpen(false); qc.invalidateQueries({ queryKey: ["studio-links", orgId, itemId] }); },
  });
  const revoke = useMutation({
    mutationFn: (id: string) => studio2.revokeLink(orgId, itemId, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-links", orgId, itemId] }),
  });
  const url = made?.token ? `${typeof window !== "undefined" ? window.location.origin : ""}/s/${made.token}` : "";
  const live = (links ?? []).filter((l) => !l.revoked);
  const choices = filterOptions.find((f) => f.label === cutLabel)?.choices ?? [];

  return (
    <div className="space-y-4 rounded-xl bg-ds-wash p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-2 text-sm font-semibold text-ds-ink"><Link2 className="h-4 w-4 text-ds-act" aria-hidden="true" />Anyone with the link</span>
        {!open && <button type="button" onClick={() => setOpen(true)} className={btn("secondary", "sm")}>Make a link</button>}
      </div>
      {made?.token && (
        <div className="ds-rise space-y-1.5">
          <div className="flex gap-2">
            <input readOnly value={url} aria-label="The new link" onFocus={(e) => e.target.select()} className={`${field} h-9 py-1 text-xs`} />
            <button type="button" onClick={() => { navigator.clipboard?.writeText(url); setCopied(true); }} className={btn(copied ? "secondary" : "primary", "sm")}>
              {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}{copied ? "Copied" : "Copy"}
            </button>
          </div>
          <p className="text-xs text-ds-warn">Copy it now. For safety it is shown only this once.</p>
        </div>
      )}
      {open && (
        <div className="ds-rise grid gap-4 sm:grid-cols-2">
          <Label text="Show only rows where">
            <select value={cutLabel} onChange={(e) => { setCutLabel(e.target.value); setCutValue(""); }} className={field}>
              <option value="">All of it</option>{filterOptions.map((f) => <option key={f.label} value={f.label}>{f.label}</option>)}
            </select>
          </Label>
          <Label text="is">
            <select value={cutValue} disabled={!cutLabel} onChange={(e) => setCutValue(e.target.value)} className={field}>
              <option value="">Pick one</option>{choices.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </Label>
          <Label text="They can">
            <select value={mode} onChange={(e) => setMode(e.target.value as "view" | "edit")} className={field}>
              <option value="view">Look</option><option value="edit">Look and change the filters</option>
            </select>
          </Label>
          <Label text="The link stops working">
            <select value={days} onChange={(e) => setDays(e.target.value)} className={field}>
              <option value="7">in 7 days</option><option value="30">in 30 days</option><option value="90">in 90 days</option><option value="never">never</option>
            </select>
          </Label>
          <Label text="Password" hint="Optional">
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} className={field} autoComplete="new-password" />
          </Label>
          <Label text="Only email addresses at" hint="Optional. They get a code by email.">
            <input value={domain} onChange={(e) => setDomain(e.target.value)} placeholder="example.com" className={field} />
          </Label>
          <label className="flex items-center gap-2 text-sm text-ds-ink sm:col-span-2">
            <input type="checkbox" checked={allowExport} onChange={(e) => setAllowExport(e.target.checked)} className="accent-[var(--ds-act)]" />They can download it as a file
          </label>
          <p className="text-[13px] text-ds-ink-2 sm:col-span-2">Sensitive fields are never shown on a link. You can turn a link off at any time.</p>
          <div className="flex gap-2 sm:col-span-2">
            <button type="button" onClick={() => make.mutate()} disabled={make.isPending || (!!cutLabel && !cutValue)} className={btn("primary", "sm")}><Busy on={make.isPending} />Make the link</button>
            <button type="button" onClick={() => setOpen(false)} className={btn("quiet", "sm")}>Cancel</button>
          </div>
          {make.isError && <div className="sm:col-span-2"><Notice tone="bad">{make.error instanceof ApiError ? make.error.message : "The link could not be made."}</Notice></div>}
        </div>
      )}
      {live.length > 0 && (
        <ul className="space-y-1.5">
          {live.map((l) => (
            <li key={l.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-ds-paper px-3 py-2 text-[13px] ring-1 ring-ds-line">
              <span className="flex min-w-0 flex-wrap items-center gap-1.5 text-ds-ink">
                <span className="font-medium">Link ending {l.last4}</span>
                <Badge>{l.cut_label}</Badge>
                {l.mode === "edit" && <Badge>Can change filters</Badge>}
                {l.password && <Badge>Password</Badge>}
                {l.email_domain && <Badge>@{l.email_domain}</Badge>}
                <span className="text-ds-ink-3">opened {l.opens} {l.opens === 1 ? "time" : "times"}{l.expires_at ? `, stops ${new Date(l.expires_at).toLocaleDateString()}` : ""}</span>
              </span>
              <button type="button" onClick={() => revoke.mutate(l.id)} className={btn("danger", "sm")}>Turn off</button>
            </li>
          ))}
        </ul>
      )}
      {!live.length && !open && !made && <p className="text-[13px] text-ds-ink-2">No links yet. A link can show just part of it, end on a date, and need a password.</p>}
    </div>
  );
}

