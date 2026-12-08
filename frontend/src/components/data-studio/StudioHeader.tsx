"use client";
// Data Studio's own tabs, the copy's state, "Refresh data", and the organisation's Studio settings.

import { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeftRight, BarChart3, Database, Home, LayoutGrid, Loader2, Plug, RefreshCw, Settings, X } from "lucide-react";
import { studio, studio2, type Overview } from "@/lib/data-studio";

export function useOverview(orgId: string) {
  return useQuery({
    queryKey: ["studio", orgId],
    queryFn: () => studio.overview(orgId),
    // while a copy runs, look again every few seconds
    refetchInterval: (q) => ((q.state.data as Overview | undefined)?.state === "copying" ? 3000 : false),
  });
}

export function StudioHeader({ orgId }: { orgId: string }) {
  const pathname = usePathname();
  const qc = useQueryClient();
  const { data } = useOverview(orgId);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const refresh = useMutation({
    mutationFn: () => studio.refresh(orgId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio", orgId] }),
  });
  const copying = data?.state === "copying" || refresh.isPending;
  const root = `/org/${orgId}/data-studio`;
  const tabs = [
    { href: root, label: "Home", icon: Home, exact: true },
    { href: `${root}/data`, label: "Your data", icon: Database },
    { href: `${root}/reports`, label: "Reports", icon: BarChart3 },
    { href: `${root}/boards`, label: "Boards", icon: LayoutGrid },
    { href: `${root}/feeds`, label: "Feeds", icon: ArrowLeftRight },
    { href: `${root}/sources`, label: "Sources", icon: Plug },
  ];
  const updated = data?.updated_at ? new Date(data.updated_at * 1000).toLocaleString() : null;
  return (
    <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-6 py-3 dark:border-slate-800 dark:bg-slate-900">
      <nav aria-label="Data Studio" className="flex flex-wrap items-center gap-1">
        {tabs.map(({ href, label, icon: Icon, exact }) => {
          const on = exact ? pathname === href : pathname.startsWith(href);
          return (
            <Link key={href} href={href} aria-current={on ? "page" : undefined}
              className={`flex items-center gap-2 rounded-md px-3 py-2 text-sm font-medium ${on ? "bg-blue-50 text-blue-800 dark:bg-blue-950 dark:text-blue-200" : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"}`}>
              <Icon className="h-4 w-4" />{label}
            </Link>
          );
        })}
      </nav>
      <div className="flex items-center gap-3 text-xs text-slate-500">
        <span>{copying ? "Copying your apps’ data…" : updated ? `Data copied ${updated}` : "Your apps’ data has not been copied yet"}</span>
        {data?.me?.is_admin && (
          <>
            <button type="button" onClick={() => refresh.mutate()} disabled={copying}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800">
              {copying ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}Refresh data
            </button>
            <button type="button" aria-label="Data Studio settings" onClick={() => setSettingsOpen(true)}
              className="rounded-md border border-slate-200 p-1.5 text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300">
              <Settings className="h-4 w-4" />
            </button>
          </>
        )}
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
  const row = (key: string, label: string) => (
    <label className="flex items-center justify-between gap-4 py-2 text-sm">
      <span className="text-slate-700 dark:text-slate-200">{label}</span>
      <select value={data?.[key] ?? "admins"} onChange={(e) => save.mutate({ [key]: e.target.value })}
        className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900">
        <option value="admins">Owners and admins</option>
        <option value="everyone">Everyone in the organisation</option>
      </select>
    </label>
  );
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/30 p-6" onClick={onClose}>
      <section role="dialog" aria-modal="true" aria-label="Data Studio settings" onClick={(e) => e.stopPropagation()}
        className="w-full max-w-lg space-y-3 rounded-xl bg-white p-6 shadow-xl dark:bg-slate-900">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Data Studio settings</h2>
          <button type="button" aria-label="Close" onClick={onClose}><X className="h-4 w-4" /></button>
        </div>
        <div className="divide-y divide-slate-100 dark:divide-slate-800">
          {row("creators", "Who may make reports, boards and feeds")}
          {row("connectors", "Who may connect outside sources")}
          {row("writers", "Who may change apps’ records from Data Studio")}
          <label className="flex items-center justify-between gap-4 py-2 text-sm">
            <span className="text-slate-700 dark:text-slate-200">Allow sharing by link (“anyone with the link”)</span>
            <input type="checkbox" checked={!!data?.links} onChange={(e) => save.mutate({ links: e.target.checked })} />
          </label>
        </div>
        <p className="text-xs text-slate-500">Everyone in the organisation can open Data Studio. What each person sees follows their access in each app.</p>
      </section>
    </div>
  );
}
