"use client";
// One source: its tables, files, runs, new columns waiting, rows that need a look.

import { use, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, RefreshCw, Share2, Upload } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2 } from "@/lib/data-studio";
import { StudioHeader, useOverview } from "@/components/data-studio/StudioHeader";
import { ShareDialog } from "@/components/data-studio/ShareDialog";
import { Runs } from "@/components/data-studio/Runs";

function Source({ orgId, sourceId }: { orgId: string; sourceId: string }) {
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const { data: s } = useQuery({ queryKey: ["studio-source", orgId, sourceId], queryFn: () => studio2.source(orgId, sourceId) });
  const [sharing, setSharing] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const done = (x: { note?: string; run?: { message: string } } | { message: string }) => {
    setNote(("note" in x && x.note) || ("run" in x && x.run?.message) || ("message" in x ? x.message : null) || null);
    qc.invalidateQueries({ queryKey: ["studio-source", orgId, sourceId] });
    qc.invalidateQueries({ queryKey: ["studio-runs", orgId, sourceId] });
    qc.invalidateQueries({ queryKey: ["studio", orgId] });
  };
  const upload = useMutation({ mutationFn: (f: File) => studio2.upload(orgId, sourceId, f), onSuccess: done });
  const refresh = useMutation({ mutationFn: () => studio2.refreshSource(orgId, sourceId), onSuccess: done });
  const accept = useMutation({
    mutationFn: ({ table, add }: { table: string; add: string[] }) => studio2.acceptColumns(orgId, sourceId, table, add),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-source", orgId, sourceId] }),
  });
  const canEdit = s?.level === "owner" || s?.level === "editor";
  const btn = "inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 dark:border-slate-700";
  if (!s) return <div className="flex min-h-full flex-col"><StudioHeader orgId={orgId} /><Loader2 className="m-8 h-5 w-5 animate-spin text-slate-400" /></div>;
  return (
    <div className="flex min-h-full flex-col">
      <StudioHeader orgId={orgId} />
      <div className="mx-auto w-full max-w-4xl space-y-6 px-6 py-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold text-slate-900 dark:text-white">{s.name}</h1>
            <p className="text-xs text-slate-500">{s.source_kind}{s.secrets_set.length ? ` · ${s.secrets_set.join(", ").replaceAll("_", " ")} set (sealed)` : ""}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            {s.source_kind === "file" && canEdit && (
              <>
                <input ref={file} type="file" accept=".csv,.tsv,.xlsx,.json,.parquet" className="hidden"
                  onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = ""; }} />
                <button type="button" className={btn} onClick={() => file.current?.click()} disabled={upload.isPending}>
                  {upload.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}Upload a file
                </button>
              </>
            )}
            {s.source_kind !== "file" && canEdit && (
              <button type="button" className={btn} onClick={() => refresh.mutate()} disabled={refresh.isPending}>
                {refresh.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}Bring in the latest
              </button>
            )}
            {canEdit && <button type="button" className={btn} onClick={() => setSharing(true)}><Share2 className="h-4 w-4" />Share</button>}
          </div>
        </div>
        {note && <p className="rounded-lg bg-slate-100 px-4 py-2 text-sm dark:bg-slate-800">{note}</p>}
        {(upload.isError || refresh.isError) && <p className="text-sm text-red-700">{((upload.error ?? refresh.error) instanceof ApiError ? (upload.error ?? refresh.error)!.message : "That did not work.")}</p>}
        <section className="space-y-2 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
          <h2 className="text-base font-semibold">Tables</h2>
          {!s.tables.length && <p className="text-sm text-slate-500">{s.source_kind === "file" ? "Upload a CSV, Excel, JSON or Parquet file to start." : "Nothing ticked yet."}</p>}
          {s.tables.map((t) => (
            <div key={t.slug} className="space-y-1 border-b border-slate-100 py-2 text-sm last:border-0 dark:border-slate-800">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span><b>{t.name}</b> <span className="text-slate-500">· {t.use ? (t.mode === "live" ? "read live" : "copied") : "not used"}{t.rows != null ? ` · ${t.rows.toLocaleString()} rows` : ""}</span></span>
              </div>
              {t.description && <p className="text-slate-600 dark:text-slate-400">{t.description}</p>}
              {(t.pending ?? []).length > 0 && canEdit && (
                <p className="rounded-md bg-amber-50 px-3 py-2 text-amber-900">
                  This file has new {t.pending!.length === 1 ? "column" : "columns"} {t.pending!.map((c) => `“${c}”`).join(", ")} — add {t.pending!.length === 1 ? "it" : "them"}?
                  <button type="button" onClick={() => accept.mutate({ table: t.slug, add: t.pending! })} className="ml-2 font-semibold underline">Yes, add</button>
                </p>
              )}
            </div>
          ))}
        </section>
        <Runs orgId={orgId} itemId={sourceId} canUndo={false} />
      </div>
      {sharing && <ShareDialog orgId={orgId} itemId={sourceId} kind="source" name={s.name} filterOptions={[]}
        linksAllowed={!!overview?.me?.links_allowed} onClose={() => setSharing(false)} />}
    </div>
  );
}

export default function SourcePage({ params }: { params: Promise<{ orgId: string; sourceId: string }> }) {
  const { orgId, sourceId } = use(params);
  return <Source orgId={orgId} sourceId={sourceId} />;
}
