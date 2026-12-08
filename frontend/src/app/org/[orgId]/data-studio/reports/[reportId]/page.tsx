"use client";
// Data Studio — one report: the sentence builder, saved, shared, exported, versioned.
// /reports/new starts empty, or from an answer (`?q=` carries its report object).

import { Suspense, use, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, History, Loader2, Share2, Download, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2 } from "@/lib/data-studio";
import { StudioHeader, useOverview } from "@/components/data-studio/StudioHeader";
import { firstQuery, ReportBuilder, type Query } from "@/components/data-studio/ReportBuilder";
import { ShareDialog } from "@/components/data-studio/ShareDialog";
import { ExportMenu } from "@/components/data-studio/ExportMenu";
import { Versions } from "@/components/data-studio/Versions";

function Report({ orgId, reportId }: { orgId: string; reportId: string }) {
  const isNew = reportId === "new";
  const router = useRouter();
  const search = useSearchParams();
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const { data: item } = useQuery({ queryKey: ["studio-item", orgId, reportId], queryFn: () => studio2.item(orgId, reportId), enabled: !isNew });
  const [query, setQuery] = useState<Query | null>(null);
  const [name, setName] = useState("");
  const [panel, setPanel] = useState<"share" | "export" | "versions" | null>(null);

  useEffect(() => {
    if (query) return;
    if (item?.body?.query) { setQuery(item.body.query as Query); setName(item.name); return; }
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
    onSuccess: (saved) => {
      qc.invalidateQueries({ queryKey: ["studio-items", orgId, "report"] });
      qc.setQueryData(["studio-item", orgId, saved.id], saved);
      if (isNew) router.replace(`/org/${orgId}/data-studio/reports/${saved.id}`);
    },
  });
  const trust = useMutation({
    mutationFn: (t: boolean) => studio2.trust(orgId, reportId, t),
    onSuccess: (saved) => qc.setQueryData(["studio-item", orgId, reportId], saved),
  });
  const remove = useMutation({
    mutationFn: () => studio2.remove(orgId, reportId),
    onSuccess: () => router.replace(`/org/${orgId}/data-studio/reports`),
  });
  const canEdit = isNew || item?.level === "owner" || item?.level === "editor";
  const btn = "inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800";

  return (
    <div className="flex min-h-full flex-col">
      <StudioHeader orgId={orgId} />
      <div className="space-y-5 px-6 py-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2">
            <label htmlFor="report-name" className="sr-only">Report name</label>
            <input id="report-name" value={name} onChange={(e) => setName(e.target.value)} disabled={!canEdit}
              className="min-w-0 rounded-md border border-transparent bg-transparent px-1 text-2xl font-semibold text-slate-900 hover:border-slate-200 focus:border-blue-400 dark:text-white" />
            {item?.trusted && <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-xs font-semibold text-emerald-800"><BadgeCheck className="h-3.5 w-3.5" />Trusted</span>}
          </div>
          <div className="flex flex-wrap gap-2">
            {!isNew && <button type="button" className={btn} onClick={() => setPanel("versions")}><History className="h-4 w-4" />Versions</button>}
            {!isNew && <button type="button" className={btn} onClick={() => setPanel("export")}><Download className="h-4 w-4" />Export</button>}
            {!isNew && canEdit && <button type="button" className={btn} onClick={() => setPanel("share")}><Share2 className="h-4 w-4" />Share</button>}
            {!isNew && overview?.me?.is_admin && <button type="button" className={btn} onClick={() => trust.mutate(!item?.trusted)}>{item?.trusted ? "Not trusted" : "Mark Trusted"}</button>}
            {!isNew && item?.level === "owner" && <button type="button" className={btn} aria-label="Delete report" onClick={() => { if (confirm("Delete this report? It can be put back from Versions only before it is deleted.")) remove.mutate(); }}><Trash2 className="h-4 w-4" /></button>}
            {canEdit && (
              <button type="button" onClick={() => save.mutate()} disabled={save.isPending || !query}
                className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-60">
                {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}Save
              </button>
            )}
          </div>
        </div>
        {save.isError && <p className="text-sm text-red-700">{save.error instanceof ApiError ? save.error.message : "Could not save."}</p>}
        {!overview || !query ? <Loader2 className="h-5 w-5 animate-spin text-slate-400" />
          : <ReportBuilder orgId={orgId} overview={overview} query={query} onQuery={canEdit ? setQuery : () => undefined} />}
      </div>
      {panel === "share" && item && <ShareDialog orgId={orgId} itemId={item.id} kind="report" name={item.name}
        filterOptions={(overview?.apps.flatMap((a) => a.records).find((r) => r.key === query?.from.record)?.fields ?? [])
          .filter((f) => f.kind === "choice" && !f.sensitive).map((f) => ({ label: f.label, choices: f.choices }))}
        linksAllowed={!!overview?.me?.links_allowed} onClose={() => setPanel(null)} />}
      {panel === "export" && item && <ExportMenu orgId={orgId} itemId={item.id} name={item.name} canSchedule={canEdit} onClose={() => setPanel(null)} />}
      {panel === "versions" && item && <Versions orgId={orgId} itemId={item.id} canEdit={canEdit} onRestored={(saved) => { setQuery(saved.body.query as Query); setName(saved.name); setPanel(null); }} onClose={() => setPanel(null)} />}
    </div>
  );
}

export default function ReportPage({ params }: { params: Promise<{ orgId: string; reportId: string }> }) {
  const { orgId, reportId } = use(params);
  return <Suspense fallback={null}><Report orgId={orgId} reportId={reportId} /></Suspense>;
}
