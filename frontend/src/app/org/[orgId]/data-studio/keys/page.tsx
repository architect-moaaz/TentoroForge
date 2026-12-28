"use client";
// Data Studio — Keys, for data owners: a read-only key per outside tool (Excel, Google Sheets, a script, any tool that reads OData), limited
// to chosen reports, boards and datasets. The tool reads exactly what the key's person sees, as CSV, JSON or OData.
// A key is shown once; it can expire and be revoked, and when it was last used is kept.

import { use, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, KeyRound } from "lucide-react";
import { ago, feedUrls, studio2, type ItemSummary, namesApart } from "@/lib/data-studio";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { Badge, btn, Busy, Dialog, Empty, Facts, field, Label, Notice, PageHead, Panel, pick, Spinner, StudioPage } from "@/components/data-studio/kit";

const ORIGIN = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:6500";

function CopyLine({ label, value }: { label: string; value: string }) {
  const [done, setDone] = useState(false);
  return (
    <div className="space-y-1">
      <p className="text-[13px] font-medium text-ds-ink-2">{label}</p>
      <div className="flex items-center gap-2">
        <code className="min-w-0 flex-1 truncate rounded-lg bg-ds-wash px-2 py-1.5 text-[13px] text-ds-ink">{value}</code>
        <button type="button" className={btn("secondary", "sm")} aria-label={`Copy ${label}`}
          onClick={() => { navigator.clipboard.writeText(value); setDone(true); setTimeout(() => setDone(false), 1500); }}>
          {done ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />}
        </button>
      </div>
    </div>
  );
}

function MakeKey({ orgId, onClose }: { orgId: string; onClose: () => void }) {
  const qc = useQueryClient();
  const lists = useQuery({
    queryKey: ["studio-key-items", orgId],
    queryFn: async () => (await Promise.all(["report", "board", "source", "feed"].map((k) => studio2.items(orgId, k)))).flat(),
  });
  const nameOf = namesApart(lists.data ?? []);
  const [name, setName] = useState("Excel");
  const [chosen, setChosen] = useState<string[]>([]);
  const [days, setDays] = useState<string>("365");
  const make = useMutation({
    mutationFn: () => studio2.makeKey(orgId, { name: name.trim(), items: chosen, expires_in_days: days ? Number(days) : undefined }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-keys", orgId] }),
  });
  const urls = feedUrls(orgId, ORIGIN);
  const group = (k: string) => (lists.data ?? []).filter((i: ItemSummary) => i.kind === k);
  return (
    <Dialog title={make.isSuccess ? "Your key" : "A key for an outside tool"} onClose={onClose} width="max-w-xl"
      footer={make.isSuccess ? <button type="button" className={btn("primary")} onClick={onClose}>I have copied it</button> : (
        <>
          <button type="button" className={btn("quiet")} onClick={onClose}>Cancel</button>
          <button type="button" className={btn("primary")} disabled={!name.trim() || !chosen.length || make.isPending} onClick={() => make.mutate()}>
            <Busy on={make.isPending}>Make the key</Busy>
          </button>
        </>
      )}>
      {make.isSuccess ? (
        <div className="space-y-3">
          <Notice tone="warn">This is the only time the key is shown. Put it in the tool now; if it is lost, revoke it and make another.</Notice>
          <CopyLine label="Key" value={make.data.key} />
          <CopyLine label="OData feed (Excel: Data → Get Data → OData feed; sign in with Basic and the key as the password)" value={urls.odata} />
          {make.data.items.map((i) => <CopyLine key={i.id} label={`${i.name} as CSV`} value={urls.csv(i.id)} />)}
        </div>
      ) : (
        <>
          <Label text="Which tool it is for"><input className={field} value={name} maxLength={120} onChange={(e) => setName(e.target.value)} /></Label>
          {lists.isLoading ? <Spinner /> : (
            <fieldset className="max-h-72 space-y-3 overflow-y-auto">
              <legend className="mb-1 text-[13px] font-medium text-ds-ink-2">What it may read</legend>
              {(["report", "board", "source", "feed"] as const).map((k) => group(k).length > 0 && (
                <div key={k} className="space-y-1">
                  <p className="text-[12px] uppercase tracking-wide text-ds-ink-3">{{ report: "Reports", board: "Boards", source: "Datasets from sources", feed: "Datasets from feeds" }[k]}</p>
                  {group(k).map((i) => (
                    <label key={i.id} className="flex items-center gap-2 text-sm text-ds-ink">
                      <input type="checkbox" checked={chosen.includes(i.id)}
                        onChange={(e) => setChosen(e.target.checked ? [...chosen, i.id] : chosen.filter((x) => x !== i.id))} />{nameOf(i)}
                    </label>
                  ))}
                </div>
              ))}
            </fieldset>
          )}
          <Label text="It stops working after">
            <select className={pick} value={days} onChange={(e) => setDays(e.target.value)}>
              <option value="30">30 days</option><option value="90">90 days</option><option value="365">a year</option><option value="">never</option>
            </select>
          </Label>
          <p className="text-[13px] text-ds-ink-2">It reads as you: the tool sees exactly the rows you see, and nothing it reads can change anything.</p>
          {make.isError && <Notice tone="bad">{(make.error as any)?.message ?? "The key could not be made."}</Notice>}
        </>
      )}
    </Dialog>
  );
}

export default function KeysPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const owner = !!(overview?.me?.is_data_owner ?? overview?.me?.is_admin);
  const { data, isLoading, error } = useQuery({ queryKey: ["studio-keys", orgId], queryFn: () => studio2.keys(orgId), enabled: owner });
  const [making, setMaking] = useState(false);
  const revoke = useMutation({ mutationFn: (id: string) => studio2.revokeKey(orgId, id), onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-keys", orgId] }) });
  const urls = feedUrls(orgId, ORIGIN);
  return (
    <StudioPage orgId={orgId}>
      <PageHead title="Keys for outside tools"
        lead="Excel, Google Sheets and any tool that reads OData or CSV can read Data Studio’s agreed numbers with a key. Each key reads only what you choose."
        actions={owner && <button type="button" className={btn("primary")} onClick={() => setMaking(true)}>Make a key</button>} />
      {!owner ? <Notice>Keys are made by the organisation’s data owners.</Notice> : isLoading ? <Spinner /> : error ? (
        <Notice tone="bad">{(error as any)?.message}</Notice>
      ) : !data?.length ? (
        <Empty icon={<KeyRound className="h-6 w-6" aria-hidden="true" />} title="No keys yet" body="Make one for each tool, so each can be revoked on its own." />
      ) : (
        <Panel title="Keys" aside={<span className="text-[13px] text-ds-ink-3">OData feed: <code>{urls.odata}</code></span>}>
          <ul className="divide-y divide-ds-line">
            {data.map((k) => {
              const expired = !!k.expires_at && new Date(k.expires_at) < new Date();
              return (
                <li key={k.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                  <div className="min-w-0 space-y-1">
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-ds-ink">{k.name}</span>
                      <span className="text-[13px] text-ds-ink-3">…{k.last4}</span>
                      {k.revoked_at ? <Badge tone="bad">Revoked</Badge> : expired ? <Badge tone="warn">Expired</Badge> : <Badge tone="good">Working</Badge>}
                    </div>
                    <Facts items={[`Reads ${k.items.map((i) => i.name ?? "a deleted item").join(", ")}`,
                                   k.last_used_at ? `Last used ${ago(k.last_used_at)} (${k.uses} reads)` : "Never used",
                                   k.expires_at && !k.revoked_at && `${expired ? "Stopped" : "Stops"} ${new Date(k.expires_at).toLocaleDateString()}`]} />
                  </div>
                  {!k.revoked_at && (
                    <button type="button" className={btn("danger", "sm")}
                      onClick={() => { if (window.confirm(`Revoke “${k.name}”? The tool stops reading at once.`)) revoke.mutate(k.id); }}>Revoke</button>
                  )}
                </li>
              );
            })}
          </ul>
        </Panel>
      )}
      {making && <MakeKey orgId={orgId} onClose={() => setMaking(false)} />}
    </StudioPage>
  );
}
