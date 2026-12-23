"use client";
// Data Studio — one report: the sentence builder, saved, shared, exported, versioned.
// /reports/new starts empty, or from an answer (`?q=` carries its report object).

import { Suspense, use, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AppWindow, BadgeCheck, BellRing, ChevronLeft, Download, History, Share2, ShieldCheck, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { ago, studio2 } from "@/lib/data-studio";
import { ItemFacts } from "@/components/data-studio/ItemFacts";
import { PlaceOnApp } from "@/components/data-studio/PlaceOnApp";
import { AlertMe } from "@/components/data-studio/AlertMe";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { firstQuery, ReportBuilder, type Query } from "@/components/data-studio/ReportBuilder";
import { ShareDialog } from "@/components/data-studio/ShareDialog";
import { NoAccess } from "@/components/data-studio/AccessAsk";
import { ExportMenu } from "@/components/data-studio/ExportMenu";
import { Versions } from "@/components/data-studio/Versions";
import { Badge, btn, Busy, MenuItem, More, Notice, Spinner, StudioPage } from "@/components/data-studio/kit";

function Report({ orgId, reportId }: { orgId: string; reportId: string }) {
  const isNew = reportId === "new";
  const router = useRouter();
  const search = useSearchParams();
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const { data: item, error: itemError } = useQuery({ queryKey: ["studio-item", orgId, reportId], queryFn: () => studio2.item(orgId, reportId), enabled: !isNew, retry: false });
  const [query, setQuery] = useState<Query | null>(null);
  const [saved, setSaved] = useState<string>("");
  const [name, setName] = useState("");
  const [panel, setPanel] = useState<"share" | "export" | "versions" | "app" | "alert" | null>(null);

  useEffect(() => {
    if (query) return;
    if (item?.body?.query) { setQuery(item.body.query as Query); setName(item.name); setSaved(JSON.stringify([item.name, item.body.query])); return; }
    if (isNew && overview) {
      const q = search.get("q");
      if (q) { try { setQuery(JSON.parse(decodeURIComponent(escape(atob(q)))) as Query); setName(search.get("name") || "New report"); return; } catch { /* start empty */ } }
      const r = overview.apps.flatMap((a) => a.records).find((x) => x.rows) ?? overview.apps[0]?.records[0];
      if (r) { setQuery(firstQuery(r)); setName("New report"); }
    }
  }, [item, isNew, overview, query, search]);

  const save = useMutation({
    mutationFn: () => isNew
      ? studio2.create(orgId, { kind: "report", name: name || "New report", body: { query } })
      : studio2.save(orgId, reportId, { name, body: { ...(item?.body ?? {}), query } }),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ["studio-items", orgId, "report"] });
      qc.setQueryData(["studio-item", orgId, s.id], s);
      setQuery(s.body.query as Query);
      setName(s.name);
      setSaved(JSON.stringify([s.name, s.body.query]));
      if (isNew) router.replace(`/org/${orgId}/data-studio/reports/${s.id}`);
    },
  });
  const trust = useMutation({
    mutationFn: (t: boolean) => studio2.trust(orgId, reportId, t),
    onSuccess: (s) => qc.setQueryData(["studio-item", orgId, reportId], s),
  });
  const remove = useMutation({
    mutationFn: () => studio2.remove(orgId, reportId),
    onSuccess: () => router.replace(`/org/${orgId}/data-studio/reports`),
  });
  const canEdit = isNew || item?.level === "owner" || item?.level === "editor";
  const changed = isNew || (!!query && JSON.stringify([name, query]) !== saved);

  if (itemError instanceof ApiError && itemError.status === 403) return <StudioPage orgId={orgId}><NoAccess orgId={orgId} itemId={reportId} what="report" /></StudioPage>;

  return (
    <StudioPage orgId={orgId} wide>
      <div className="space-y-3">
        <Link href={`/org/${orgId}/data-studio/reports`} className="inline-flex items-center gap-1 text-[13px] font-medium text-ds-ink-2 hover:text-ds-ink">
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />Reports
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <label htmlFor="report-name" className="sr-only">Report name</label>
            <textarea rows={1} id="report-name" value={name} onChange={(e) => setName(e.target.value)} disabled={!canEdit} onKeyDown={(e) => { if (e.key === "Enter") e.preventDefault(); }}
              className="min-w-0 flex-1 resize-none [field-sizing:content] rounded-lg border border-transparent bg-transparent px-1.5 py-0.5 text-[28px] font-semibold tracking-[-0.015em] text-ds-ink hover:border-ds-line focus:border-ds-act focus:bg-ds-paper focus:outline-none disabled:opacity-100" />
            {item?.trusted && <Badge tone="good"><BadgeCheck className="h-3.5 w-3.5" />Trusted</Badge>}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {!isNew && item && <span className="mr-1 text-[13px] text-ds-ink-3">{changed && canEdit ? "Not saved yet" : `Saved ${ago(item.updated_at)}`}</span>}
            {!isNew && <button type="button" className={btn("secondary")} onClick={() => setPanel("export")}><Download className="h-4 w-4" aria-hidden="true" />Export</button>}
            {!isNew && canEdit && <button type="button" className={btn("secondary")} onClick={() => setPanel("share")}><Share2 className="h-4 w-4" aria-hidden="true" />Share</button>}
            {canEdit && (
              <button type="button" onClick={() => save.mutate()} disabled={save.isPending || !query || !changed} className={btn("primary")}>
                <Busy on={save.isPending} />{isNew ? "Save report" : "Save"}
              </button>
            )}
            {!isNew && (
              <More>{(close) => (<>
                <MenuItem onClick={() => { close(); setPanel("versions"); }}><History className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />Earlier versions</MenuItem>
                <MenuItem onClick={() => { close(); setPanel("alert"); }}><BellRing className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />Alert me</MenuItem>
                {overview?.me?.can_create && <MenuItem onClick={() => { close(); setPanel("app"); }}><AppWindow className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />Put on an app page</MenuItem>}
                {(overview?.me?.is_data_owner ?? overview?.me?.is_admin) && <MenuItem onClick={() => { close(); trust.mutate(!item?.trusted); }}><ShieldCheck className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />{item?.trusted ? "Stop marking as trusted" : "Mark as trusted"}</MenuItem>}
                {item?.level === "owner" && <MenuItem danger onClick={() => { close(); if (confirm("Delete this report for everyone it is shared with?")) remove.mutate(); }}><Trash2 className="h-4 w-4" aria-hidden="true" />Delete report</MenuItem>}
              </>)}</More>
            )}
          </div>
        </div>
      </div>
      {!isNew && item && <ItemFacts orgId={orgId} id={item.id} />}
      {save.isError && <Notice tone="bad">{save.error instanceof ApiError ? save.error.message : "The report could not be saved."}</Notice>}
      {!overview || !query ? <Spinner label="Opening the report" />
        : <ReportBuilder orgId={orgId} overview={overview} query={query} onQuery={canEdit ? setQuery : () => undefined} />}
      {panel === "share" && item && <ShareDialog orgId={orgId} itemId={item.id} kind="report" name={item.name}
        filterOptions={(overview?.apps.flatMap((a) => a.records).find((r) => r.key === query?.from.record)?.fields ?? [])
          .filter((f) => f.kind === "choice" && !f.sensitive).map((f) => ({ label: f.label, choices: f.choices }))}
        linksAllowed={!!overview?.me?.links_allowed} onClose={() => setPanel(null)} />}
      {panel === "app" && item && query && <PlaceOnApp orgId={orgId} query={query as Record<string, any>} name={name} onClose={() => setPanel(null)} />}
      {panel === "export" && item && <ExportMenu orgId={orgId} itemId={item.id} name={item.name} canSchedule={canEdit} onClose={() => setPanel(null)} />}
      {panel === "alert" && item && <AlertMe orgId={orgId} item={item} onClose={() => setPanel(null)} />}
      {panel === "versions" && item && <Versions orgId={orgId} itemId={item.id} canEdit={canEdit}
        onRestored={(s) => { setQuery(s.body.query as Query); setName(s.name); setSaved(JSON.stringify([s.name, s.body.query])); setPanel(null); }} onClose={() => setPanel(null)} />}
    </StudioPage>
  );
}

export default function ReportPage({ params }: { params: Promise<{ orgId: string; reportId: string }> }) {
  const { orgId, reportId } = use(params);
  return <Suspense fallback={null}><Report orgId={orgId} reportId={reportId} /></Suspense>;
}
