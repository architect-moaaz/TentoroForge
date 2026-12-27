"use client";
// Data Studio — Quality (plan 2026-12-27, part 1): what is wrong with the apps' data, and where. Each problem names its
// records; "Show and fix" opens them, picked, ready to change through the app's own rules (part 2).

import { use, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, ChevronRight, ShieldCheck, Undo2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { ago, studio2, type QualityProblem, type QualityRecord } from "@/lib/data-studio";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { Explore } from "@/components/data-studio/Explore";
import { Badge, btn, Empty, Facts, Notice, PageHead, Panel, Spinner, StudioPage } from "@/components/data-studio/kit";

const CHECK_WORDS: Record<string, string> = {
  missing: "Missing", not_allowed: "Not one of the choices", broken_link: "Points at nothing", duplicate: "Twice",
  bad_format: "Wrong shape", odd_date: "Odd date", unusual: "Far from the usual",
};

function tone(score: number | null): "good" | "warn" | "bad" | "plain" {
  return score === null ? "plain" : score >= 95 ? "good" : score >= 80 ? "warn" : "bad";
}

function Score({ score, big = false }: { score: number | null; big?: boolean }) {
  const t = tone(score);
  const bar = t === "good" ? "bg-ds-good" : t === "warn" ? "bg-ds-warn" : t === "bad" ? "bg-ds-bad" : "bg-ds-line";
  return (
    <span className={`inline-flex items-center gap-2 ${big ? "" : "w-32"}`}>
      <span className={`${big ? "text-4xl" : "w-10 text-sm"} font-semibold tabular-nums text-ds-ink`}>{score === null ? "—" : `${score}%`}</span>
      {!big && (
        <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-ds-wash" aria-hidden="true">
          <span className={`block h-full rounded-full ${bar}`} style={{ width: `${score ?? 0}%` }} />
        </span>
      )}
    </span>
  );
}

function Problem({ p, onShow }: { p: QualityProblem; onShow?: () => void }) {
  return (
    <li className="flex flex-wrap items-start justify-between gap-3 py-3">
      <div className="min-w-0 flex-1 space-y-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={p.severity === "fault" ? "warn" : "plain"}>{CHECK_WORDS[p.check] ?? p.check}</Badge>
          {p.label && <span className="text-[13px] font-medium text-ds-ink-2">{p.label}</span>}
        </div>
        <p className="text-sm text-ds-ink">{p.said}</p>
        {p.values && p.values.length > 0 && (
          <p className="text-[13px] text-ds-ink-2">Found: {p.values.map(([v, n]) => `“${v}” (${n.toLocaleString()})`).join(", ")}</p>
        )}
        {p.groups && p.groups.length > 0 && (
          <p className="text-[13px] text-ds-ink-2">For example: {p.groups.slice(0, 4).map((g) => `“${g.value}” ×${g.count}`).join(", ")}{p.groups.length > 4 ? "…" : ""}</p>
        )}
        {p.fix?.kind === "remove" && <p className="text-[13px] text-ds-ink-3">“Show and fix” shows only the repeats: the first of each is left out, so removing them keeps one.</p>}
      </div>
      {onShow && p.severity === "fault" && !!p.ids?.length && (
        <button type="button" onClick={onShow} className={btn("secondary", "sm")}>Show and fix {p.count > p.ids.length ? `the first ${p.ids.length.toLocaleString()}` : p.count.toLocaleString()}<ChevronRight className="h-3.5 w-3.5" aria-hidden="true" /></button>
      )}
    </li>
  );
}

function RecordQuality({ orgId, record, onBack }: { orgId: string; record: string; onBack: () => void }) {
  const { data: overview } = useOverview(orgId);
  const rec = useMemo(() => (overview?.apps ?? []).flatMap((a) => a.records).find((r) => r.key === record), [overview, record]);
  const { data, isLoading, error } = useQuery({ queryKey: ["studio-quality", orgId, record], queryFn: () => studio2.qualityOf(orgId, record) });
  const [open, setOpen] = useState<QualityProblem | null>(null);
  useEffect(() => { if (open) document.getElementById("quality-records")?.scrollIntoView({ behavior: "smooth", block: "start" }); }, [open]);
  return (
    <div className="space-y-5">
      <button type="button" onClick={onBack} className="text-sm font-medium text-ds-act hover:underline">← Every app</button>
      {isLoading ? <Spinner /> : error || !data ? <Notice tone="bad">{error instanceof ApiError ? error.message : "It could not be checked."}</Notice> : (
        <>
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div className="space-y-1">
              <h2 className="text-2xl font-semibold tracking-[-0.01em] text-ds-ink">{data.name}</h2>
              <Facts items={[data.app, data.rows != null ? `${data.rows.toLocaleString()} records checked` : null,
                data.clean != null ? `${data.clean.toLocaleString()} with nothing wrong` : null]} />
            </div>
            <Score score={data.score} big />
          </div>
          {!data.problems.length ? (
            <Notice tone="good">Nothing wrong was found in these records.</Notice>
          ) : (
            <Panel title="What was found">
              <ul className="divide-y divide-ds-line">
                {data.problems.map((p, i) => <Problem key={i} p={p} onShow={() => setOpen(p)} />)}
              </ul>
            </Panel>
          )}
          {open && rec && (
            <div className="space-y-3" id="quality-records">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm font-medium text-ds-ink">{open.said}</p>
                <button type="button" onClick={() => setOpen(null)} className={btn("quiet", "sm")}>Close</button>
              </div>
              {data.can_fix
                ? <p className="text-[13px] text-ds-ink-2">They are picked: press Change to set {open.label ? `their ${open.label.toLowerCase()}` : "a value"} at once, Remove to take them out, or double-click a cell to put one right.</p>
                : <p className="text-[13px] text-ds-ink-2">Your organisation lets only its owners and admins change apps’ records here; put these right in the app.</p>}
              <Explore orgId={orgId} record={rec} canWrite={data.can_fix} ids={open.ids} pickAll
                startWith={open.fix?.kind === "set" ? open.fix.field : undefined} />
            </div>
          )}
        </>
      )}
    </div>
  );
}

function Recent({ orgId }: { orgId: string }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["studio-bulk-recent", orgId], queryFn: () => studio2.bulkRecent(orgId) });
  const [said, setSaid] = useState<string | null>(null);
  if (!data?.changes.length) return null;
  const undo = async (id: string) => {
    try { setSaid((await studio2.bulkUndo(orgId, id)).message); }
    catch (e) { setSaid(e instanceof ApiError ? e.message : "It could not be undone."); }
    qc.invalidateQueries({ queryKey: ["studio-bulk-recent", orgId] });
    qc.invalidateQueries({ queryKey: ["studio-quality", orgId] });
  };
  return (
    <Panel title="Recent changes to many records">
      <ul className="divide-y divide-ds-line text-sm">
        {data.changes.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
            <span className="min-w-0">
              <span className="font-medium text-ds-ink">{c.words}</span>
              <span className="ml-2 text-ds-ink-3">{ago(c.at)}{c.refused ? ` · ${c.refused} refused by the app` : ""}</span>
            </span>
            {c.undone ? <Badge>Undone</Badge> : c.can_undo
              ? <button type="button" onClick={() => undo(c.id)} className={btn("secondary", "sm")}><Undo2 className="h-3.5 w-3.5" aria-hidden="true" />Undo</button>
              : null}
          </li>
        ))}
      </ul>
      {said && <div className="pt-3"><Notice>{said}</Notice></div>}
    </Panel>
  );
}

export default function QualityPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  const { data, isLoading, error } = useQuery({ queryKey: ["studio-quality", orgId], queryFn: () => studio2.quality(orgId) });
  const [record, setRecord] = useState<string | null>(null);
  const top = (r: QualityRecord) => r.problems.filter((p) => p.severity === "fault").slice(0, 2);
  return (
    <StudioPage orgId={orgId} wide>
      <PageHead title="Quality" lead="What is wrong with your apps’ data, and where: empty fields the app needs, values that can’t be right, the same thing twice, links to nothing. Checked over the records you can see." />
      {record ? <RecordQuality orgId={orgId} record={record} onBack={() => setRecord(null)} /> : isLoading ? <Spinner label="Checking your data" /> : error || !data ? (
        <Notice tone="bad">{error instanceof ApiError ? error.message : "Your data could not be checked."}</Notice>
      ) : !data.apps.length ? (
        <Empty icon={<ShieldCheck className="h-5 w-5" />} title="Nothing to check yet" body="Once an app has data and it has been copied here, its quality shows on this page." />
      ) : (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center gap-x-10 gap-y-4 rounded-2xl border border-ds-line bg-ds-paper px-6 py-5">
            <div className="space-y-1">
              <p className="text-[13px] font-medium text-ds-ink-2">Records with nothing wrong</p>
              <Score score={data.score} big />
            </div>
            <Facts items={[`${data.rows.toLocaleString()} records checked`, `${data.apps.length} ${data.apps.length === 1 ? "app" : "apps"}`,
              `${data.apps.reduce((n, a) => n + a.faults, 0).toLocaleString()} things to put right`]} />
          </div>
          {data.notes.map((n) => <Notice key={n}>{n}</Notice>)}
          {data.apps.map((a) => (
            <Panel key={a.app} title={a.name} aside={<Score score={a.score} />}>
              <ul className="divide-y divide-ds-line">
                {a.records.map((r) => (
                  <li key={r.record}>
                    <button type="button" onClick={() => setRecord(r.record)} disabled={!r.rows}
                      className="flex w-full flex-wrap items-center justify-between gap-3 py-3 text-left hover:bg-ds-wash/60 disabled:cursor-default disabled:hover:bg-transparent">
                      <span className="min-w-0 flex-1 space-y-0.5">
                        <span className="block text-sm font-medium text-ds-ink">{r.name}
                          <span className="ml-2 text-[13px] font-normal text-ds-ink-3">{r.rows == null ? "" : `${r.rows.toLocaleString()} records`}</span>
                        </span>
                        {r.error ? <span className="block text-[13px] text-ds-warn">{r.error}</span>
                          : top(r).length ? top(r).map((p, i) => <span key={i} className="block truncate text-[13px] text-ds-ink-2">{p.said}</span>)
                          : r.rows ? <span className="inline-flex items-center gap-1 text-[13px] text-ds-good"><CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />Nothing wrong found</span>
                          : <span className="block text-[13px] text-ds-ink-3">No records yet</span>}
                      </span>
                      <Score score={r.score} />
                      {!!r.rows && <ChevronRight className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />}
                    </button>
                  </li>
                ))}
              </ul>
            </Panel>
          ))}
          {data.can_fix && <Recent orgId={orgId} />}
        </div>
      )}
    </StudioPage>
  );
}
