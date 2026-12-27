"use client";
// Saved reports, boards, feeds or sources as cards — trusted first, then the
// newest — each with a glance of what is inside (a board's real layout, a
// report's kind of chart, a feed's route), drawn from shapes, never from data.

import type { ReactNode } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, BadgeCheck, Cloud, Database, FileSpreadsheet, FolderOpen, Globe, LayoutGrid, Sheet, Warehouse } from "lucide-react";
import { ago, namesApart, studio2, type ItemSummary } from "@/lib/data-studio";
import { Badge, Spinner } from "@/components/data-studio/kit";

const LEVEL = { owner: "Yours", editor: "You can edit", viewer: "You can view" } as const;

export function ItemList({ orgId, kind, hrefOf, empty, limit, nameOf }: {
  orgId: string; kind: ItemSummary["kind"]; hrefOf: (i: ItemSummary) => string; empty: ReactNode;
  limit?: number; nameOf?: (recordKey: string | null | undefined) => string;
}) {
  const { data, isLoading } = useQuery({ queryKey: ["studio-items", orgId, kind], queryFn: () => studio2.items(orgId, kind) });
  if (isLoading) return <Spinner />;
  const items = [...(data ?? [])].sort((a, b) => Number(b.trusted) - Number(a.trusted)
    || Date.parse(b.updated_at ?? "") - Date.parse(a.updated_at ?? ""));
  if (!items.length) return <>{empty}</>;
  const named = namesApart(items);
  return (
    <ul className="grid gap-4 [grid-template-columns:repeat(auto-fill,minmax(232px,1fr))]">
      {items.slice(0, limit ?? items.length).map((i) => (
        <li key={i.id}>
          <Link href={hrefOf(i)}
            className="group flex h-full flex-col overflow-hidden rounded-xl border border-ds-line bg-ds-paper transition-colors hover:border-ds-act/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ds-act">
            <div className="flex h-28 items-center justify-center border-b border-ds-line bg-ds-wash px-5">
              <Glance item={i} nameOf={nameOf} />
            </div>
            <div className="flex flex-1 flex-col gap-2 p-4">
              <span className="line-clamp-2 text-[15px] font-semibold leading-snug text-ds-ink group-hover:text-ds-act">{named(i)}</span>
              <span className="mt-auto flex flex-wrap items-center gap-2 text-xs text-ds-ink-2">
                {i.trusted && <Badge tone="good"><BadgeCheck className="h-3 w-3" />Trusted</Badge>}
                {i.glance?.paused && <Badge tone="warn">Paused</Badge>}
                <span>{LEVEL[i.level]}</span>
                {i.updated_at && <span className="text-ds-ink-3">{ago(i.updated_at)}</span>}
              </span>
            </div>
          </Link>
        </li>
      ))}
    </ul>
  );
}

/** The picture on a card. */
function Glance({ item, nameOf }: { item: ItemSummary; nameOf?: (k: string | null | undefined) => string }) {
  const g = item.glance ?? {};
  if (item.kind === "board") {
    if (!g.tiles) return <LayoutGrid className="h-8 w-8 text-ds-rest" aria-hidden="true" />;
    const tiles = g.tiles;
    if (!tiles.length) return <span className="text-xs text-ds-ink-3">Empty board</span>;
    return (
      <div aria-hidden="true" className="grid w-full max-w-[180px] grid-cols-4 gap-1">
        {tiles.slice(0, 8).map(([w, h, k], n) => (
          <span key={n} style={{ gridColumn: `span ${Math.min(4, Math.max(1, w))}`, height: `${8 + Math.min(3, h) * 8}px` }}
            className={`rounded-[3px] ${k === "text" ? "bg-ds-line" : n === 0 ? "bg-ds-act" : "bg-ds-rest"}`} />
        ))}
      </div>
    );
  }
  if (item.kind === "report") return <ChartGlyph chart={g.chart ?? "bar"} />;
  if (item.kind === "feed") {
    const from = nameOf?.(g.from) ?? "A source";
    const to = g.to_kind === "dataset" ? (g.to || "A new dataset") : nameOf?.(g.to) ?? "An app";
    return (
      <div className="flex w-full items-center justify-center gap-2 text-xs font-medium text-ds-ink-2">
        <span className="max-w-[40%] truncate rounded-md bg-ds-paper px-2 py-1 ring-1 ring-ds-line">{from}</span>
        <ArrowRight className="h-3.5 w-3.5 shrink-0 text-ds-act" aria-hidden="true" />
        <span className="max-w-[40%] truncate rounded-md bg-ds-paper px-2 py-1 ring-1 ring-ds-line">{to}</span>
      </div>
    );
  }
  if (item.kind === "source") {
    return (
      <div className="flex flex-col items-center gap-1.5 text-ds-act">
        <SourceIcon kind={g.source_kind} className="h-7 w-7" />
        <span className="text-xs text-ds-ink-2">{g.tables ? `${g.tables} ${g.tables === 1 ? "table" : "tables"}` : "Nothing in it yet"}</span>
      </div>
    );
  }
  return null;
}

/** A small, data-free picture of a kind of chart. */
export function ChartGlyph({ chart }: { chart: string }) {
  if (chart === "number") return <span aria-hidden="true" className="text-3xl font-semibold tracking-tight text-ds-act">123</span>;
  if (chart === "line") {
    return (
      <svg aria-hidden="true" viewBox="0 0 120 48" className="h-12 w-32">
        <polygon points="0,48 0,34 24,30 48,36 72,20 96,24 120,8 120,48" className="fill-ds-act/10" />
        <polyline points="0,34 24,30 48,36 72,20 96,24 120,8" fill="none" className="stroke-ds-act" strokeWidth={2.5} strokeLinejoin="round" />
      </svg>
    );
  }
  if (chart === "donut") {
    return (
      <svg aria-hidden="true" viewBox="0 0 42 42" className="h-14 w-14 -rotate-90">
        <circle cx="21" cy="21" r="15.9" fill="none" className="stroke-ds-rest" strokeWidth="6" />
        <circle cx="21" cy="21" r="15.9" fill="none" className="stroke-ds-act" strokeWidth="6" strokeDasharray="55 45" />
        <circle cx="21" cy="21" r="15.9" fill="none" className="stroke-ds-ink-3" strokeWidth="6" strokeDasharray="18 82" strokeDashoffset="-55" />
      </svg>
    );
  }
  if (chart === "table") {
    return (
      <div aria-hidden="true" className="w-28 space-y-1.5">
        {[0, 1, 2, 3].map((r) => <div key={r} className={`h-2 rounded-sm ${r === 0 ? "bg-ds-ink-3/50" : "bg-ds-line"}`} />)}
      </div>
    );
  }
  return (
    <div aria-hidden="true" className="w-28 space-y-1.5">
      {[100, 72, 48, 30].map((w, k) => <div key={w} style={{ width: `${w}%` }} className={`h-2.5 rounded-sm ${k === 0 ? "bg-ds-act" : "bg-ds-rest"}`} />)}
    </div>
  );
}

export function SourceIcon({ kind, className = "h-5 w-5" }: { kind?: string; className?: string }) {
  const k = kind ?? "";
  const Icon = k === "file" ? FileSpreadsheet : k === "sftp" ? FolderOpen : ["s3", "gcs", "azure_blob", "adls"].includes(k) ? Cloud
    : k === "google_sheets" ? Sheet : k === "web_api" ? Globe
    : ["redshift", "snowflake", "bigquery", "databricks"].includes(k) ? Warehouse : Database;
  return <Icon className={className} aria-hidden="true" />;
}
