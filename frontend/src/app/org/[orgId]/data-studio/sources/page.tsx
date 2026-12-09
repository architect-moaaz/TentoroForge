"use client";
// Data Studio — Sources, and where the organisation's data is kept.

import { use, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Boxes, HardDrive, Plug, Plus } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2 } from "@/lib/data-studio";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { ItemList } from "@/components/data-studio/ItemList";
import { btn, Busy, Empty, field, Label, Notice, PageHead, Panel, StudioPage } from "@/components/data-studio/kit";

function Sources({ orgId }: { orgId: string }) {
  const { data } = useOverview(orgId);
  const root = `/org/${orgId}/data-studio`;
  const apps = (data?.apps ?? []).filter((a) => a.kind !== "source");
  return (
    <StudioPage orgId={orgId}>
      <PageHead title="Sources" lead="Bring in data from outside your apps: files, folders, databases, data lakes, spreadsheets and web APIs."
        actions={data?.me?.can_connect && <Link href={`${root}/sources/new`} className={btn("primary")}><Plus className="h-4 w-4" aria-hidden="true" />Connect a source</Link>} />
      {apps.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-[13px] text-ds-ink-2">
          <Boxes className="h-4 w-4 text-ds-good" aria-hidden="true" />
          <span>Always connected:</span>
          {apps.map((a) => <span key={a.short_id} className="rounded-full bg-ds-paper px-2.5 py-0.5 text-ds-ink ring-1 ring-ds-line">{a.name}</span>)}
        </div>
      )}
      <ItemList orgId={orgId} kind="source" hrefOf={(i) => `${root}/sources/${i.id}`}
        empty={(
          <Empty icon={<Plug className="h-5 w-5" />} title="No outside sources yet"
            body="Start with a file: drop in a spreadsheet and ask questions about it a minute later. Databases and buckets need a few details from IT.">
            {data?.me?.can_connect && <Link href={`${root}/sources/new`} className={btn("secondary")}>Connect a source</Link>}
          </Empty>
        )} />
      <Store orgId={orgId} />
    </StudioPage>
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
  const own = data?.kind === "s3" || data?.kind === "gcs";
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm({ ...form, [k]: e.target.value });
  return (
    <Panel>
      <div className="flex flex-wrap items-start gap-4">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-ds-wash text-ds-ink-2"><HardDrive className="h-5 w-5" aria-hidden="true" /></div>
        <div className="min-w-0 flex-1 space-y-1">
          <h2 className="text-base font-semibold text-ds-ink">Where your data is kept</h2>
          <p className="text-sm leading-relaxed text-ds-ink-2">
            {own ? <>In your own bucket, <b className="font-medium text-ds-ink">{data!.bucket}{data!.prefix ? `/${data!.prefix}` : ""}</b>. Copies live only there.</>
              : "Kept safely by Forge, with nothing to set up. You can move it into your organisation’s own bucket at any time."}
          </p>
        </div>
        {data?.can_change && !open && data.kind === "forge" && (
          <button type="button" onClick={() => setOpen(true)} className={btn("secondary", "sm")}>Use our own bucket</button>
        )}
      </div>
      {open && (
        <div className="ds-rise mt-6 space-y-5 border-t border-ds-line pt-6">
          <ol className="space-y-1 text-sm text-ds-ink-2">
            <li><b className="font-medium text-ds-ink">1.</b> Send IT the permission below for your bucket.</li>
            <li><b className="font-medium text-ds-ink">2.</b> Paste back the keys they send you.</li>
            <li><b className="font-medium text-ds-ink">3.</b> I test a write, a read and a delete before anything moves.</li>
          </ol>
          <pre className="max-h-48 overflow-auto rounded-xl bg-ds-wash p-4 text-xs leading-relaxed text-ds-ink">{JSON.stringify({ ...(data?.policy as object), note: undefined }, null, 2).replaceAll("<your-bucket>", form.bucket || "<your-bucket>")}</pre>
          <div className="grid gap-4 sm:grid-cols-2">
            <Label text="Kind of bucket"><select className={field} value={form.kind} onChange={set("kind")}><option value="s3">Amazon S3</option><option value="gcs">Google Cloud Storage</option></select></Label>
            <Label text="Bucket name"><input className={field} value={form.bucket} onChange={set("bucket")} /></Label>
            <Label text="Folder inside it" hint="Optional"><input className={field} value={form.prefix} onChange={set("prefix")} /></Label>
            <Label text="Region"><input className={field} value={form.region} onChange={set("region")} /></Label>
            <Label text="Access key ID"><input className={field} value={form.access_key_id} onChange={set("access_key_id")} autoComplete="off" /></Label>
            <Label text="Secret access key" hint="Sealed when saved, never shown again"><input type="password" className={field} value={form.secret_access_key} onChange={set("secret_access_key")} autoComplete="new-password" /></Label>
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={() => move.mutate()} disabled={move.isPending || !form.bucket || !form.access_key_id || !form.secret_access_key} className={btn("primary")}>
              <Busy on={move.isPending} />Test and move
            </button>
            <button type="button" onClick={() => setOpen(false)} className={btn("quiet")}>Cancel</button>
          </div>
          {move.isError && <Notice tone="bad">{move.error instanceof ApiError ? move.error.message : "The bucket could not be used. Check the keys with IT."}</Notice>}
        </div>
      )}
    </Panel>
  );
}

export default function SourcesPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Sources orgId={orgId} />;
}
