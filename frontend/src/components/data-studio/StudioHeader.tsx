"use client";
// Data Studio's own tabs, the copy's state, and "Refresh data".

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Database, Home, Loader2, RefreshCw } from "lucide-react";
import { studio, type Overview } from "@/lib/data-studio";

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
  const refresh = useMutation({
    mutationFn: () => studio.refresh(orgId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio", orgId] }),
  });
  const copying = data?.state === "copying" || refresh.isPending;
  const tabs = [
    { href: `/org/${orgId}/data-studio`, label: "Home", icon: Home },
    { href: `/org/${orgId}/data-studio/data`, label: "Your data", icon: Database },
  ];
  const updated = data?.updated_at ? new Date(data.updated_at * 1000).toLocaleString() : null;
  return (
    <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-6 py-3 dark:border-slate-800 dark:bg-slate-900">
      <nav aria-label="Data Studio" className="flex items-center gap-1">
        {tabs.map(({ href, label, icon: Icon }) => {
          const on = pathname === href;
          return (
            <Link key={href} href={href}
              className={`flex items-center gap-2 rounded-md px-3 py-2 text-sm font-medium ${on ? "bg-blue-50 text-blue-800 dark:bg-blue-950 dark:text-blue-200" : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"}`}>
              <Icon className="h-4 w-4" />{label}
            </Link>
          );
        })}
      </nav>
      <div className="flex items-center gap-3 text-xs text-slate-500">
        <span>{copying ? "Copying your apps’ data…" : updated ? `Data copied ${updated}` : "Your apps’ data has not been copied yet"}</span>
        <button type="button" onClick={() => refresh.mutate()} disabled={copying}
          className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800">
          {copying ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}Refresh data
        </button>
      </div>
    </header>
  );
}
