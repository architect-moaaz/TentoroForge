"use client";
// One source: its tables, files, runs, new columns waiting, rows that need a look.

import { use, useRef, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, Lock, RefreshCw, Share2, UploadCloud } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2 } from "@/lib/data-studio";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { ShareDialog } from "@/components/data-studio/ShareDialog";
import { Runs } from "@/components/data-studio/Runs";
import { SourceIcon } from "@/components/data-studio/ItemList";
import { Badge, btn, Busy, Notice, Panel, Spinner, StudioPage } from "@/components/data-studio/kit";

const ACCEPT = ".csv,.tsv,.xlsx,.json,.parquet";

function Source({ orgId, sourceId }: { orgId: string; sourceId: string }) {
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const { data: s } = useQuery({ queryKey: ["studio-source", orgId, sourceId], queryFn: () => studio2.source(orgId, sourceId) });
  const [sharing, setSharing] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [over, setOver] = useState(false);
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
  if (!s) return <StudioPage orgId={orgId}><Spinner label="Opening the source" /></StudioPage>;
  const isFile = s.source_kind === "file";
  const err = upload.error ?? refresh.error;
  return (
    <StudioPage orgId={orgId}>
      <div className="space-y-3">
        <Link href={`/org/${orgId}/data-studio/sources`} className="inline-flex items-center gap-1 text-[13px] font-medium text-ds-ink-2 hover:text-ds-ink">
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />Sources
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex min-w-0 items-center gap-3.5">
            <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-ds-act-soft text-ds-act"><SourceIcon kind={s.source_kind} /></span>
            <div className="min-w-0">
              <h1 className="truncate text-[28px] font-semibold leading-tight tracking-[-0.015em] text-ds-ink">{s.name}</h1>
              {s.secrets_set.length > 0 && (
                <p className="flex items-center gap-1.5 text-[13px] text-ds-ink-2"><Lock className="h-3.5 w-3.5" aria-hidden="true" />{s.secrets_set.join(", ").replaceAll("_", " ")} sealed</p>
              )}
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            {canEdit && <button type="button" className={btn("secondary")} onClick={() => setSharing(true)}><Share2 className="h-4 w-4" aria-hidden="true" />Share</button>}
            {!isFile && canEdit && (
              <button type="button" className={btn("primary")} onClick={() => refresh.mutate()} disabled={refresh.isPending}>
                <Busy on={refresh.isPending}><RefreshCw className="h-4 w-4" aria-hidden="true" /></Busy>Bring in the latest
              </button>
            )}
          </div>
        </div>
      </div>
      {note && <Notice tone="good">{note}</Notice>}
      {err && <Notice tone="bad">{err instanceof ApiError ? err.message : "That didn’t work."}</Notice>}

      {isFile && canEdit && (
        <div onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files?.[0]; if (f) upload.mutate(f); }}
          className={`flex flex-col items-center gap-3 rounded-2xl border-2 border-dashed px-6 py-10 text-center transition-colors ${over ? "border-ds-act bg-ds-act-soft" : "border-ds-line bg-ds-paper"}`}>
          <span className="flex h-12 w-12 items-center justify-center rounded-xl bg-ds-act-soft text-ds-act">
            {upload.isPending ? <Busy on /> : <UploadCloud className="h-6 w-6" aria-hidden="true" />}
          </span>
          <div className="space-y-1">
            <p className="text-base font-semibold text-ds-ink">{upload.isPending ? "Reading your file…" : "Drop a file here"}</p>
            <p className="text-[13px] text-ds-ink-2">CSV, Excel, JSON or Parquet. A newer copy of the same file replaces the old rows.</p>
          </div>
          <input ref={file} type="file" accept={ACCEPT} className="hidden"
            onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = ""; }} />
          <button type="button" className={btn("secondary", "sm")} onClick={() => file.current?.click()} disabled={upload.isPending}>Choose a file</button>
        </div>
      )}

      <Panel title="What’s in it">
        {!s.tables.length && <p className="text-sm text-ds-ink-2">{isFile ? "Nothing yet. Drop in a file above." : "Nothing is ticked to use yet."}</p>}
        <ul className="divide-y divide-ds-line">
          {s.tables.map((t) => (
            <li key={t.slug} className="space-y-2 py-3 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-semibold text-ds-ink">{t.name}</span>
                {!t.use ? <Badge>Not used</Badge> : t.mode === "live" ? <Badge tone="info">Read live</Badge> : <Badge>Copied in</Badge>}
                {t.rows != null && <span className="text-[13px] tabular-nums text-ds-ink-2">{t.rows.toLocaleString()} rows</span>}
              </div>
              {t.description && <p className="text-[13px] text-ds-ink-2">{t.description}</p>}
              {(t.pending ?? []).length > 0 && canEdit && (
                <Notice tone="warn" action={
                  <button type="button" onClick={() => accept.mutate({ table: t.slug, add: t.pending! })} disabled={accept.isPending} className={btn("secondary", "sm")}>
                    <Busy on={accept.isPending} />Yes, add {t.pending!.length === 1 ? "it" : "them"}
                  </button>}>
                  The newest file has {t.pending!.length === 1 ? "a new column" : "new columns"}: {t.pending!.map((c) => `“${c}”`).join(", ")}. Add {t.pending!.length === 1 ? "it" : "them"}?
                </Notice>
              )}
            </li>
          ))}
        </ul>
      </Panel>
      <Runs orgId={orgId} itemId={sourceId} canUndo={false} />
      {sharing && <ShareDialog orgId={orgId} itemId={sourceId} kind="source" name={s.name} filterOptions={[]}
        linksAllowed={!!overview?.me?.links_allowed} onClose={() => setSharing(false)} />}
    </StudioPage>
  );
}

export default function SourcePage({ params }: { params: Promise<{ orgId: string; sourceId: string }> }) {
  const { orgId, sourceId } = use(params);
  return <Source orgId={orgId} sourceId={sourceId} />;
}
