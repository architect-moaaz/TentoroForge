"use client";
// Data Studio — This week (plan 2026-12-27, part 5): what moved in the last 7 days across every app, the most
// surprising first, worked out by code over only the rows the person may read. Each one opens as a report.

import { use } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { CalendarDays, ChevronRight, History as Clock, PieChart, TrendingDown, TrendingUp } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2, type WeekInsight } from "@/lib/data-studio";
import { btn, Empty, Notice, PageHead, Spinner, StudioPage } from "@/components/data-studio/kit";

/** Nine weeks as small bars, the last one marked: the shape behind "the most in nine weeks". */
function Weeks({ series, up }: { series: number[]; up: boolean }) {
  const max = Math.max(...series, 1);
  return (
    <svg viewBox={`0 0 ${series.length * 10} 32`} className="h-8 w-[90px] shrink-0" role="img" aria-label="The last nine weeks">
      {series.map((v, i) => {
        const h = Math.max(1.5, (v / max) * 30);
        const last = i === series.length - 1;
        return <rect key={i} x={i * 10 + 1} y={32 - h} width={8} height={h} rx={1.5}
          className={last ? (up ? "fill-ds-act" : "fill-ds-warn") : "fill-ds-line"} />;
      })}
    </svg>
  );
}

function Icon({ i }: { i: WeekInsight }) {
  const cls = "h-4 w-4";
  if (i.kind === "changes") return <Clock className={cls} aria-hidden="true" />;
  if (i.kind === "mix") return <PieChart className={cls} aria-hidden="true" />;
  return i.up ? <TrendingUp className={cls} aria-hidden="true" /> : <TrendingDown className={cls} aria-hidden="true" />;
}

function asReport(orgId: string, i: WeekInsight): string | null {
  if (!i.query) return null;
  const q = btoa(unescape(encodeURIComponent(JSON.stringify(i.query))));
  return `/org/${orgId}/data-studio/reports/new?q=${encodeURIComponent(q)}&name=${encodeURIComponent(`${i.name}: the last 7 days`)}`;
}

function Card({ orgId, i, lead = false }: { orgId: string; i: WeekInsight; lead?: boolean }) {
  const href = asReport(orgId, i);
  return (
    <li className={`flex flex-col justify-between gap-4 rounded-2xl border bg-ds-paper p-5 ${lead ? "border-ds-act/30 md:col-span-2 xl:col-span-3" : "border-ds-line"}`}>
      <div className="space-y-2.5">
        <div className="flex items-center justify-between gap-3">
          <span className={`inline-flex items-center gap-1.5 text-[13px] font-medium ${i.kind === "changes" || i.kind === "mix" ? "text-ds-ink-2" : i.up ? "text-ds-act" : "text-ds-warn"}`}>
            <Icon i={i} />{i.name}
            <span className="font-normal text-ds-ink-3">· {i.app}</span>
          </span>
          {i.series && i.series.length > 1 && <Weeks series={i.series} up={i.up} />}
        </div>
        <p className={`${lead ? "text-lg" : "text-[15px]"} font-medium leading-snug text-ds-ink`}>{i.said}</p>
        {i.why && <p className="text-[13px] text-ds-ink-2">{i.why}</p>}
      </div>
      {href && (
        <Link href={href} className={`${btn("quiet", "sm")} self-start`}>Open as a report<ChevronRight className="h-3.5 w-3.5" aria-hidden="true" /></Link>
      )}
      {i.kind === "changes" && (
        <Link href={`/org/${orgId}/data-studio/data`} className={`${btn("quiet", "sm")} self-start`}>See what changed in Your data<ChevronRight className="h-3.5 w-3.5" aria-hidden="true" /></Link>
      )}
    </li>
  );
}

export default function WeekPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  const { data, isLoading, error } = useQuery({ queryKey: ["studio-week", orgId], queryFn: () => studio2.thisWeek(orgId) });
  const [first, ...rest] = data?.insights ?? [];
  return (
    <StudioPage orgId={orgId} wide>
      <PageHead title="This week in your data" lead={data?.said ?? "What moved in the last 7 days across your apps, the most surprising first. Worked out from the records you can see."} />
      {isLoading ? <Spinner label="Looking over the week" /> : error || !data ? (
        <Notice tone="bad">{error instanceof ApiError ? error.message : "The week could not be looked over."}</Notice>
      ) : !data.looked ? (
        <Empty icon={<CalendarDays className="h-5 w-5" />} title="Nothing to look over yet" body="Once an app's records have been copied here, what moved each week shows on this page." />
      ) : (
        <div className="space-y-6">
          {(data.notes ?? []).map((n) => <Notice key={n}>{n}</Notice>)}
          {!first ? (
            <Notice tone="good">A quiet week: nothing moved far from the usual in {data.looked === 1 ? "the one kind of record" : `the ${data.looked} kinds of record`} you can see.</Notice>
          ) : (
            <ul className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              <Card orgId={orgId} i={first} lead />
              {rest.map((i, k) => <Card key={k} orgId={orgId} i={i} />)}
            </ul>
          )}
          {(data.quiet.length > 0 || data.not_read.length > 0) && (
            <div className="space-y-1 text-[13px] text-ds-ink-2">
              {data.quiet.length > 0 && <p>Steady, nothing to say: {data.quiet.join(", ")}.</p>}
              {data.not_read.length > 0 && <p>Could not be read just now: {data.not_read.join(", ")}.</p>}
            </div>
          )}
          <p className="text-[13px] text-ds-ink-3">Each week is the 7 days ending today, set beside the 7 days before and the eight weeks before that. A small number is never read as a trend.</p>
        </div>
      )}
    </StudioPage>
  );
}
