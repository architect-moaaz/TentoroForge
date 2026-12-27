"use client";
// Data Studio's own bar: where you are, how fresh the copy is, "Refresh data",
// and the organisation's Studio settings.

import { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Settings2, X } from "lucide-react";
import { ago, studio, studio2, type Overview } from "@/lib/data-studio";
import { btn, Dialog } from "@/components/data-studio/kit";

export function useOverview(orgId: string) {
  return useQuery({
    queryKey: ["studio", orgId],
    queryFn: () => studio.overview(orgId),
    // while a copy runs, look again every few seconds
    refetchInterval: (q) => ((q.state.data as Overview | undefined)?.state === "copying" ? 3000 : false),
  });
}

/** Refresh the organisation's copy of its apps' data. */
export function useRefresh(orgId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => studio.refresh(orgId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio", orgId] }),
  });
}

export function StudioHeader({ orgId }: { orgId: string }) {
  const pathname = usePathname();
  const { data } = useOverview(orgId);
  const refresh = useRefresh(orgId);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const copying = data?.state === "copying" || refresh.isPending;
  const root = `/org/${orgId}/data-studio`;
  const tabs = [
    { href: root, label: "Ask", exact: true },
    { href: `${root}/week`, label: "This week" },
    { href: `${root}/data`, label: "Your data" },
    { href: `${root}/quality`, label: "Quality" },
    { href: `${root}/predict`, label: "Predict" },
    { href: `${root}/reports`, label: "Reports" },
    { href: `${root}/boards`, label: "Boards" },
    { href: `${root}/terms`, label: "Terms" },
    { href: `${root}/app-charts`, label: "App charts" },
    { href: `${root}/sources`, label: "Sources" },
    { href: `${root}/feeds`, label: "Feeds" },
    { href: `${root}/alerts`, label: "Alerts" },
    ...((data?.me?.is_data_owner ?? data?.me?.is_admin) ? [{ href: `${root}/health`, label: "Health" }, { href: `${root}/keys`, label: "Keys" }] : []),
  ];
  const stale = data?.updated_at ? Date.now() / 1000 - data.updated_at > 6 * 3600 : true;
  const state = copying ? "Copying your apps’ data" : data?.updated_at ? `Data from ${ago(data.updated_at)}` : "Not copied yet";

  return (
    <header className="sticky top-0 z-30 border-b border-ds-line bg-ds-paper/95 backdrop-blur supports-[backdrop-filter]:bg-ds-paper/85">
      <div className="flex flex-wrap items-center gap-x-8 gap-y-1 px-5 lg:px-10">
        <Link href={root} className="whitespace-nowrap py-3 text-[15px] font-semibold tracking-[-0.01em] text-ds-ink">Data Studio</Link>
        <nav aria-label="Data Studio" className="-mb-px flex min-w-0 flex-1 items-stretch gap-1 overflow-x-auto">
          {tabs.map(({ href, label, exact }) => {
            const on = exact ? pathname === href : pathname.startsWith(href);
            return (
              <Link key={href} href={href} aria-current={on ? "page" : undefined}
                className={`whitespace-nowrap border-b-2 px-3 py-3.5 text-sm font-medium transition-colors ${on
                  ? "border-ds-act text-ds-ink"
                  : "border-transparent text-ds-ink-2 hover:border-ds-line hover:text-ds-ink"}`}>
                {label}
              </Link>
            );
          })}
        </nav>
        <div className="flex items-center gap-3 py-2">
          <span className="flex items-center gap-2 text-[13px] text-ds-ink-2" title={data?.updated_at ? new Date(data.updated_at * 1000).toLocaleString() : state}>
            <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${copying ? "animate-pulse bg-ds-act" : stale ? "bg-ds-warn" : "bg-ds-good"}`} />
            <span className="hidden whitespace-nowrap md:inline">{state}</span>
          </span>
          {data?.me?.is_admin && (
            <>
              <button type="button" onClick={() => refresh.mutate()} disabled={copying} className={btn("secondary", "sm")}>
                <RefreshCw className={`h-3.5 w-3.5 ${copying ? "animate-spin" : ""}`} aria-hidden="true" /><span className="hidden sm:inline">Refresh data</span><span className="sr-only sm:hidden">Refresh data</span>
              </button>
              <button type="button" aria-label="Data Studio settings" onClick={() => setSettingsOpen(true)}
                className="rounded-lg p-2 text-ds-ink-2 hover:bg-ds-wash hover:text-ds-ink">
                <Settings2 className="h-4 w-4" />
              </button>
            </>
          )}
        </div>
      </div>
      {settingsOpen && <SettingsPanel orgId={orgId} onClose={() => setSettingsOpen(false)} />}
    </header>
  );
}

function SettingsPanel({ orgId, onClose }: { orgId: string; onClose: () => void }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["studio-settings", orgId], queryFn: () => studio2.settings(orgId) });
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => studio2.setSettings(orgId, body),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["studio-settings", orgId] }); qc.invalidateQueries({ queryKey: ["studio", orgId] }); },
  });
  const who = (key: string, label: string, about: string) => (
    <div className="flex flex-wrap items-center justify-between gap-3 py-3.5">
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-ds-ink">{label}</p>
        <p className="text-[13px] text-ds-ink-2">{about}</p>
      </div>
      <div role="radiogroup" aria-label={label} className="flex rounded-lg bg-ds-wash p-0.5 ring-1 ring-inset ring-ds-line">
        {[["admins", "Owners and admins"], ["everyone", "Everyone"]].map(([v, w]) => {
          const on = (data?.[key] ?? "admins") === v;
          return (
            <button key={v} type="button" role="radio" aria-checked={on} onClick={() => save.mutate({ [key]: v })}
              className={`rounded-md px-3 py-1.5 text-[13px] font-medium ${on ? "bg-ds-paper text-ds-ink shadow-sm" : "text-ds-ink-2 hover:text-ds-ink"}`}>{w}</button>
          );
        })}
      </div>
    </div>
  );
  return (
    <Dialog title="Who can do what in Data Studio" onClose={onClose} width="max-w-xl">
      <div className="divide-y divide-ds-line">
        {who("creators", "Make reports, boards and feeds", "Anyone can look at what is shared with them.")}
        {who("connectors", "Connect outside sources", "Files, databases, buckets, spreadsheets and web APIs.")}
        {who("writers", "Change apps’ records", "Edits and feeds still go through each app’s own rules.")}
        <label className="flex cursor-pointer items-center justify-between gap-3 py-3.5">
          <span className="min-w-0 flex-1">
            <span className="block text-sm font-medium text-ds-ink">Share by link</span>
            <span className="block text-[13px] text-ds-ink-2">Anyone with the link can open a board or report, with the limits you set on it.</span>
          </span>
          <input type="checkbox" className="h-4 w-4 accent-[var(--ds-act)]" checked={!!data?.links} onChange={(e) => save.mutate({ links: e.target.checked })} />
        </label>
        <DataOwners orgId={orgId} owners={data?.data_owners ?? []} onChange={(data_owners) => save.mutate({ data_owners })} />
      </div>
      <p className="text-[13px] text-ds-ink-2">Everyone in the organisation can open Data Studio. The rows each person sees follow their access in each app.</p>
    </Dialog>
  );
}

type Owner = { principal_kind: "user" | "role" | "team"; principal_id: string };

/** Who agrees terms and marks things Trusted, besides owners and admins: people, roles or teams. */
function DataOwners({ orgId, owners, onChange }: { orgId: string; owners: Owner[]; onChange: (o: Owner[]) => void }) {
  const { data: people } = useQuery({ queryKey: ["studio-people", orgId], queryFn: () => studio2.people(orgId) });
  const choices = [
    ...(people?.people ?? []).map((p) => ({ kind: "user" as const, id: p.id, name: p.name || p.email || p.id, group: "People" })),
    ...(people?.roles ?? []).map((p) => ({ kind: "role" as const, id: p.id, name: p.name, group: "Roles" })),
    ...(people?.teams ?? []).map((p) => ({ kind: "team" as const, id: p.id, name: p.name, group: "Teams" })),
  ];
  const nameOf = (o: Owner) => choices.find((c) => c.kind === o.principal_kind && c.id === o.principal_id)?.name ?? "Someone who left";
  const free = choices.filter((c) => !owners.some((o) => o.principal_kind === c.kind && o.principal_id === c.id));
  return (
    <div className="space-y-2 py-3.5">
      <div>
        <p className="text-sm font-medium text-ds-ink">Data owners</p>
        <p className="text-[13px] text-ds-ink-2">They agree terms and changes to them, and mark reports and boards Trusted. Owners and admins always can.</p>
      </div>
      {!!owners.length && (
        <ul className="flex flex-wrap gap-1.5">
          {owners.map((o) => (
            <li key={`${o.principal_kind}:${o.principal_id}`} className="inline-flex items-center gap-1 rounded-full bg-ds-wash py-0.5 pl-2.5 pr-1 text-[13px] text-ds-ink ring-1 ring-inset ring-ds-line">
              {nameOf(o)}
              <button type="button" aria-label={`Remove ${nameOf(o)}`} className="rounded-full p-0.5 text-ds-ink-3 hover:text-ds-bad"
                onClick={() => onChange(owners.filter((x) => x !== o))}><X className="h-3.5 w-3.5" /></button>
            </li>
          ))}
        </ul>
      )}
      <select aria-label="Add a data owner" className="h-9 rounded-lg border border-ds-line bg-ds-paper px-2 text-sm text-ds-ink" value=""
        onChange={(e) => { const c = free.find((x) => `${x.kind}:${x.id}` === e.target.value); if (c) onChange([...owners, { principal_kind: c.kind, principal_id: c.id }]); }}>
        <option value="">Add a person, role or team…</option>
        {(["People", "Roles", "Teams"] as const).map((g) => free.some((c) => c.group === g) && (
          <optgroup key={g} label={g}>{free.filter((c) => c.group === g).map((c) => <option key={`${c.kind}:${c.id}`} value={`${c.kind}:${c.id}`}>{c.name}</option>)}</optgroup>
        ))}
      </select>
    </div>
  );
}
