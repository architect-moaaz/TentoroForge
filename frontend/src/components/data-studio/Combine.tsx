"use client";
// Data Studio — several sources in one report (docs/plans/2026-12-23-data-studio-power-bi-gaps.md part A).
// "Link two apps yourself": a data owner says which two fields hold the same thing (backend matches.answer).
// "Combine records": several kinds of record from different apps read as one, every row saying where it came from
// (backend combined.py). Both decide what everyone's reports read, so both are for data owners.

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Layers, Link2, Plus, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2, type Overview, type StudioRecord } from "@/lib/data-studio";
import { btn, Busy, Dialog, field, Notice, Panel, pick } from "@/components/data-studio/kit";

type Rec = StudioRecord & { app: string; appKind?: string };
type CField = { name: string; label: string; kind: string };
type Part = { record: string; fields: Record<string, string> };

const KINDS: [string, string][] = [["text", "Text"], ["choice", "A choice"], ["number", "Number"], ["money", "Money"],
  ["date", "Date"], ["time", "Date and time"], ["flag", "Yes or no"]];

function useRecords(overview: Overview | undefined): Rec[] {
  return useMemo(() => (overview?.apps ?? []).flatMap((a) => a.records.map((r) => ({ ...r, app: a.name, appKind: a.kind }))), [overview]);
}

const said = (e: unknown) => (e instanceof ApiError ? e.message : "That could not be saved.");

/** A data owner links two fields in different apps that hold the same thing (an email, a VAT number). */
export function LinkYourself({ orgId, overview }: { orgId: string; overview: Overview }) {
  const qc = useQueryClient();
  const records = useRecords(overview).filter((r) => !r.combined);
  const [a, setA] = useState({ record: "", field: "" });
  const [b, setB] = useState({ record: "", field: "" });
  const ra = records.find((r) => r.key === a.record), rb = records.find((r) => r.key === b.record);
  const usable = (r?: Rec) => (r?.fields ?? []).filter((f) => !f.sensitive && f.kind === "text");   // matches link on plain text (backend matches._candidates)
  const sameApp = !!ra && !!rb && ra.app === rb.app;
  const link = useMutation({
    mutationFn: () => studio2.answerMatch(orgId, { ...a, label: "" }, { ...b, label: "" }, "yes"),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["studio-matches", orgId] }); qc.invalidateQueries({ queryKey: ["studio", orgId] }); setA({ record: "", field: "" }); setB({ record: "", field: "" }); },
  });
  const side = (label: string, v: typeof a, set: (x: typeof a) => void, r?: Rec) => (
    <div className="grid min-w-0 flex-1 grid-cols-1 gap-2 sm:grid-cols-2">
      <label className="min-w-0 space-y-1"><span className="block text-[13px] text-ds-ink-2">{label}</span>
        <select className={pick} value={v.record} onChange={(e) => set({ record: e.target.value, field: "" })}>
          <option value="">Pick a kind of record</option>
          {records.map((x) => <option key={x.key} value={x.key}>{x.name} ({x.app})</option>)}
        </select>
      </label>
      <label className="min-w-0 space-y-1"><span className="block text-[13px] text-ds-ink-2">matched on</span>
        <select className={pick} value={v.field} disabled={!r} onChange={(e) => set({ ...v, field: e.target.value })}>
          <option value="">Pick a field</option>
          {usable(r).map((f) => <option key={f.name} value={f.name}>{f.label}</option>)}
        </select>
      </label>
    </div>
  );
  return (
    <Panel title="Link two apps yourself">
      <div className="space-y-3">
        <p className="text-[13px] text-ds-ink-2">When two apps keep the same thing under different names, say which fields hold it.
          Data Studio measures the overlap first and links them only when each value is one record. Then any report can reach the other app’s fields.</p>
        <div className="flex flex-col gap-3 lg:flex-row lg:items-end">
          {side("This record", a, setA, ra)}
          <Link2 className="hidden h-5 w-5 shrink-0 self-center text-ds-ink-3 lg:block" aria-hidden="true" />
          {side("is the same as", b, setB, rb)}
          <button type="button" className={btn("primary", "sm")} disabled={!a.field || !b.field || sameApp || link.isPending} onClick={() => link.mutate()}>
            <Busy on={link.isPending} />Link them
          </button>
        </div>
        {sameApp && <Notice tone="warn">Pick records from two different apps. Inside one app, records already refer to each other.</Notice>}
        {link.isError && <Notice tone="bad">{said(link.error)}</Notice>}
        {link.isSuccess && <Notice tone="good">Linked. Reports can now reach across it under “Through a link”.</Notice>}
      </div>
    </Panel>
  );
}

/** Combined records: the list, and the editor. */
export function CombinedRecords({ orgId, overview }: { orgId: string; overview: Overview }) {
  const { data: items } = useQuery({ queryKey: ["studio-items", orgId, "combined"], queryFn: () => studio2.items(orgId, "combined") });
  const [open, setOpen] = useState<string | "new" | null>(null);
  const qc = useQueryClient();
  const remove = useMutation({
    mutationFn: (id: string) => studio2.remove(orgId, id),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["studio-items", orgId, "combined"] }); qc.invalidateQueries({ queryKey: ["studio", orgId] }); },
  });
  return (
    <Panel title="Combined records" aside={<button type="button" className={btn("secondary", "sm")} onClick={() => setOpen("new")}><Plus className="h-4 w-4" aria-hidden="true" />Combine records</button>}>
      <p className="text-[13px] text-ds-ink-2">Read several kinds of record from different apps as one list, like every customer of the shop and every guest of the hotel.
        Each row says where it came from, and each person still sees only the rows they may read in each app.</p>
      <ul className="mt-3 divide-y divide-ds-line">
        {(items ?? []).map((it) => (
          <li key={it.id} className="flex items-center justify-between gap-3 py-2 text-sm">
            <span className="flex items-center gap-2 text-ds-ink"><Layers className="h-4 w-4 text-ds-act" aria-hidden="true" />{it.name}</span>
            <span className="flex gap-3">
              <button type="button" className="font-medium text-ds-act hover:underline" onClick={() => setOpen(it.id)}>Change</button>
              <button type="button" className="font-medium text-ds-bad hover:underline" disabled={remove.isPending}
                onClick={() => { if (confirm(`Remove “${it.name}”? Reports that read it will say it is gone.`)) remove.mutate(it.id); }}>
                <Trash2 className="inline h-3.5 w-3.5" aria-hidden="true" /> Remove
              </button>
            </span>
          </li>
        ))}
        {items && !items.length && <li className="py-2 text-[13px] text-ds-ink-3">None yet.</li>}
      </ul>
      {remove.isError && <Notice tone="bad">{said(remove.error)}</Notice>}
      {open && <CombineDialog orgId={orgId} overview={overview} itemId={open === "new" ? null : open} onClose={() => setOpen(null)} />}
    </Panel>
  );
}

function CombineDialog({ orgId, overview, itemId, onClose }: { orgId: string; overview: Overview; itemId: string | null; onClose: () => void }) {
  const qc = useQueryClient();
  const records = useRecords(overview).filter((r) => !r.combined);
  const [name, setName] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [fields, setFields] = useState<CField[]>([]);
  const [parts, setParts] = useState<Part[]>([]);
  const [loaded, setLoaded] = useState(!itemId);
  useQuery({
    queryKey: ["studio-item", orgId, itemId], enabled: !!itemId && !loaded,
    queryFn: async () => {
      const it = await studio2.item(orgId, itemId!);
      setName(it.name); setFields(it.body.fields ?? []); setParts(it.body.parts ?? []); setChosen((it.body.parts ?? []).map((p: Part) => p.record));
      setLoaded(true);
      return it;
    },
  });
  const draft = useMutation({
    mutationFn: () => studio2.combinedDraft(orgId, chosen),
    onSuccess: (d) => { setFields(d.fields.length ? d.fields : [{ name: "name", label: "Name", kind: "text" }]); setParts(d.parts); },
  });
  const save = useMutation({
    mutationFn: () => {
      const body = { fields, parts: chosen.map((k) => parts.find((p) => p.record === k) ?? { record: k, fields: {} }) };
      return itemId ? studio2.save(orgId, itemId, { name, body }) : studio2.create(orgId, { kind: "combined", name, body });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["studio-items", orgId, "combined"] }); qc.invalidateQueries({ queryKey: ["studio", orgId] }); onClose();
    },
  });
  const toggle = (k: string) => setChosen((c) => (c.includes(k) ? c.filter((x) => x !== k) : c.length >= 8 ? c : [...c, k]));
  const setMap = (rec: string, f: string, src: string) => setParts((ps) => {
    const has = ps.some((p) => p.record === rec);
    const next = has ? ps : [...ps, { record: rec, fields: {} }];
    return next.map((p) => (p.record === rec ? { ...p, fields: { ...p.fields, [f]: src } } : p));
  });
  const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40) || "field";
  const setField = (i: number, patch: Partial<CField>) => setFields((fs) => fs.map((f, j) => (j === i ? { ...f, ...patch } : f)));
  const chosenRecs = chosen.map((k) => records.find((r) => r.key === k)).filter(Boolean) as Rec[];

  return (
    <Dialog title={itemId ? "Change the combined record" : "Combine records"} onClose={onClose} width="max-w-4xl"
      footer={<>
        <button type="button" className={btn("secondary")} onClick={onClose}>Cancel</button>
        <button type="button" className={btn("primary")} disabled={!name.trim() || chosen.length < 2 || !fields.length || save.isPending} onClick={() => save.mutate()}>
          <Busy on={save.isPending} />Save
        </button>
      </>}>
      {!loaded ? <p className="text-sm text-ds-ink-2">Loading…</p> : (
        <div className="space-y-5">
          <label className="block space-y-1"><span className="block text-[13px] font-medium text-ds-ink-2">Name</span>
            <input className={field} value={name} maxLength={120} placeholder="All customers" onChange={(e) => setName(e.target.value)} />
          </label>
          <fieldset className="space-y-2">
            <legend className="text-[13px] font-medium text-ds-ink-2">Combine these (two to eight)</legend>
            <div className="grid max-h-48 grid-cols-1 gap-1 overflow-y-auto rounded-xl border border-ds-line p-2 sm:grid-cols-2">
              {records.map((r) => (
                <label key={r.key} className="flex items-center gap-2 rounded-md px-2 py-1 text-sm text-ds-ink hover:bg-ds-wash">
                  <input type="checkbox" checked={chosen.includes(r.key)} onChange={() => toggle(r.key)} />
                  {r.name} <span className="text-ds-ink-3">· {r.app}</span>
                </label>
              ))}
            </div>
            <button type="button" className={btn("secondary", "sm")} disabled={chosen.length < 2 || draft.isPending} onClick={() => draft.mutate()}>
              <Busy on={draft.isPending} />Suggest the fields they share
            </button>
          </fieldset>
          {chosenRecs.length >= 2 && (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[640px] text-sm">
                <thead><tr className="text-left text-[13px] text-ds-ink-2">
                  <th className="py-1 pr-2 font-medium">Field</th><th className="py-1 pr-2 font-medium">Kind</th>
                  {chosenRecs.map((r) => <th key={r.key} className="py-1 pr-2 font-medium">{r.name} <span className="font-normal text-ds-ink-3">({r.app})</span></th>)}
                  <th />
                </tr></thead>
                <tbody>
                  {fields.map((f, i) => (
                    <tr key={i} className="border-t border-ds-line">
                      <td className="py-1.5 pr-2"><input aria-label="Field name" className={field} value={f.label}
                        onChange={(e) => setField(i, { label: e.target.value, name: slug(e.target.value) })} /></td>
                      <td className="py-1.5 pr-2"><select aria-label="Kind" className={pick} value={f.kind} onChange={(e) => setField(i, { kind: e.target.value })}>
                        {KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></td>
                      {chosenRecs.map((r) => (
                        <td key={r.key} className="py-1.5 pr-2">
                          <select aria-label={`${f.label} in ${r.name}`} className={pick} value={parts.find((p) => p.record === r.key)?.fields[f.name] ?? ""}
                            onChange={(e) => setMap(r.key, f.name, e.target.value)}>
                            <option value="">— not kept here</option>
                            {r.fields.filter((x) => !x.sensitive && x.kind !== "file" && x.kind !== "id").map((x) => <option key={x.name} value={x.name}>{x.label}</option>)}
                          </select>
                        </td>
                      ))}
                      <td><button type="button" aria-label="Remove this field" className="p-1 text-ds-ink-3 hover:text-ds-bad" onClick={() => setFields((fs) => fs.filter((_, j) => j !== i))}><Trash2 className="h-4 w-4" /></button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <button type="button" className="mt-2 inline-flex items-center gap-1 text-[13px] font-medium text-ds-act hover:underline"
                onClick={() => setFields((fs) => [...fs, { name: `field_${fs.length + 1}`, label: "", kind: "text" }])}>
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />Add a field
              </button>
              <p className="mt-2 text-[13px] text-ds-ink-3">Every combined record also has “Came from”, saying which app each row is from. Sensitive fields are never combined.</p>
            </div>
          )}
          {(draft.isError || save.isError) && <Notice tone="bad">{said(draft.error ?? save.error)}</Notice>}
        </div>
      )}
    </Dialog>
  );
}
