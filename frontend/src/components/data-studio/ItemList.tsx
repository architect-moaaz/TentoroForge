"use client";
// A list of saved reports, boards, feeds or sources — trusted first, then the newest.

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { BadgeCheck, Loader2 } from "lucide-react";
import { studio2, type ItemSummary } from "@/lib/data-studio";

const LEVEL = { owner: "Yours", editor: "You can edit", viewer: "You can view" } as const;

export function ItemList({ orgId, kind, hrefOf, empty }: {
  orgId: string; kind: ItemSummary["kind"]; hrefOf: (i: ItemSummary) => string; empty: string;
}) {
  const { data, isLoading } = useQuery({ queryKey: ["studio-items", orgId, kind], queryFn: () => studio2.items(orgId, kind) });
  if (isLoading) return <Loader2 className="h-5 w-5 animate-spin text-slate-400" />;
  const items = [...(data ?? [])].sort((a, b) => Number(b.trusted) - Number(a.trusted));
  if (!items.length) return <p className="rounded-lg bg-slate-100 px-4 py-3 text-sm text-slate-600 dark:bg-slate-800 dark:text-slate-300">{empty}</p>;
  return (
    <ul className="divide-y divide-slate-100 overflow-hidden rounded-xl border border-slate-200 bg-white dark:divide-slate-800 dark:border-slate-800 dark:bg-slate-900">
      {items.map((i) => (
        <li key={i.id}>
          <Link href={hrefOf(i)} className="flex items-center justify-between gap-3 px-4 py-3 hover:bg-slate-50 dark:hover:bg-slate-800">
            <span className="flex min-w-0 items-center gap-2">
              <span className="truncate text-sm font-medium text-slate-900 dark:text-white">{i.name}</span>
              {i.trusted && <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"><BadgeCheck className="h-3 w-3" />Trusted</span>}
            </span>
            <span className="shrink-0 text-xs text-slate-500">{LEVEL[i.level]}{i.updated_at ? ` · ${new Date(i.updated_at).toLocaleDateString()}` : ""}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}
