"use client";
// Data Studio — Sources, and where the organisation's data is kept.

import { use, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2 } from "@/lib/data-studio";
import { StudioHeader, useOverview } from "@/components/data-studio/StudioHeader";
import { ItemList } from "@/components/data-studio/ItemList";

function Sources({ orgId }: { orgId: string }) {
  const { data } = useOverview(orgId);
  return (
    <div className="flex min-h-full flex-col">
      <StudioHeader orgId={orgId} />
      <div className="mx-auto w-full max-w-4xl space-y-6 px-6 py-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-3xl font-semibold tracking-tight text-slate-900 dark:text-white">Sources</h1>
          {data?.me?.can_connect && (
            <Link href={`/org/${orgId}/data-studio/sources/new`} className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700">
              <Plus className="h-4 w-4" />Connect a source
            </Link>
          )}
        </div>
        <p className="text-sm text-slate-600 dark:text-slate-400">Your Forge apps are always connected. Add files, folders, databases, data lakes, spreadsheets and web APIs here.</p>
        <ItemList orgId={orgId} kind="source" hrefOf={(i) => `/org/${orgId}/data-studio/sources/${i.id}`} empty="No outside sources yet." />
        <Store orgId={orgId} />
      </div>
    </div>
  );
}

function Store({ orgId }: { orgId: string }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["studio-store", orgId], queryFn: () => studio2.store(orgId) });
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ kind: "s3", bucket: "", prefix: "", region: "us-east-1", access_key_id: "", secret_access_key: "" });
  const move = useMutation({
    mutationFn: () => studio2.moveStore(orgId, form),
    onSuccess: () => { setOpen(false); qc.invalidateQueries({ queryKey: ["studio-store", orgId] }); },
  });
  const inp = "mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-950";
  return (
    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
      <h2 className="text-base font-semibold">Where your data is kept</h2>
      <p className="text-sm text-slate-700 dark:text-slate-300">
        {data?.kind === "s3" || data?.kind === "gcs"
          ? `In your own bucket: ${data.bucket}${data.prefix ? `/${data.prefix}` : ""}. Copies live only there.`
          : "Kept by Forge. Nothing to set up. You can move it into your own bucket at any time."}
      </p>
      {data?.can_change && !open && data.kind === "forge" && (
        <button type="button" onClick={() => setOpen(true)} className="text-sm font-medium text-blue-700 hover:underline dark:text-blue-300">Use our own bucket</button>
      )}
      {open && (
        <div className="space-y-3">
          <p className="text-sm text-slate-600 dark:text-slate-400">Give IT this permission policy for the bucket, then paste back the keys they send. I’ll test a write, a read and a delete before moving anything.</p>
          <pre className="max-h-48 overflow-auto rounded-md bg-slate-50 p-3 text-xs dark:bg-slate-950">{JSON.stringify({ ...(data?.policy as object), note: undefined }, null, 2).replaceAll("<your-bucket>", form.bucket || "<your-bucket>")}</pre>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-xs text-slate-500">Kind<select className={inp} value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}><option value="s3">Amazon S3</option><option value="gcs">Google Cloud Storage</option></select></label>
            <label className="text-xs text-slate-500">Bucket<input className={inp} value={form.bucket} onChange={(e) => setForm({ ...form, bucket: e.target.value })} /></label>
            <label className="text-xs text-slate-500">Folder (optional)<input className={inp} value={form.prefix} onChange={(e) => setForm({ ...form, prefix: e.target.value })} /></label>
            <label className="text-xs text-slate-500">Region<input className={inp} value={form.region} onChange={(e) => setForm({ ...form, region: e.target.value })} /></label>
            <label className="text-xs text-slate-500">Access key ID<input className={inp} value={form.access_key_id} onChange={(e) => setForm({ ...form, access_key_id: e.target.value })} /></label>
            <label className="text-xs text-slate-500">Secret access key<input type="password" className={inp} value={form.secret_access_key} onChange={(e) => setForm({ ...form, secret_access_key: e.target.value })} /></label>
          </div>
          <div className="flex gap-2">
            <button type="button" onClick={() => move.mutate()} disabled={move.isPending || !form.bucket || !form.access_key_id || !form.secret_access_key}
              className="inline-flex items-center gap-1.5 rounded-md bg-blue-600 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50">
              {move.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}Test and move
            </button>
            <button type="button" onClick={() => setOpen(false)} className="rounded-md px-3 py-1.5 text-sm">Cancel</button>
          </div>
          {move.isError && <p className="text-sm text-red-700">{move.error instanceof ApiError ? move.error.message : "Could not move."}</p>}
        </div>
      )}
    </section>
  );
}

export default function SourcesPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Sources orgId={orgId} />;
}
