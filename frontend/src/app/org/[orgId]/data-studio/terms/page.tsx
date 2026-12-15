"use client";
// Data Studio — Terms: the words the organisation has agreed on ("Active customer").
// Written once, used by every report and by Ask. A term that picks records is a
// handful of conditions; a term that is a number says how to add it up.

import { use, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookText, Plus, Trash2, X } from "lucide-react";
import { studio, studio2, type Condition, type ItemSummary, type StudioRecord } from "@/lib/data-studio";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { btn, Badge, Busy, Dialog, Empty, field, Label, Notice, PageHead, Spinner, StudioPage } from "@/components/data-studio/kit";

const OPS: [string, string][] = [
  ["is", "is"], ["is_not", "is not"], ["in", "is one of"], ["gt", "is more than"], ["gte", "is at least"],
  ["lt", "is less than"], ["lte", "is at most"], ["contains", "contains"], ["empty", "is empty"], ["not_empty", "is filled in"],
];
const AGGS: [string, string][] = [
  ["sum", "Add up"], ["avg", "Average"], ["median", "Middle value of"], ["min", "Smallest"], ["max", "Largest"], ["distinct", "Count the different"],
];
const NEEDS_VALUE = (op: string) => op !== "empty" && op !== "not_empty";

type Draft = { name: string; definition: string; record: string; mode: "records" | "number"; where: Condition[]; aggregation: string; field: string };
const blank = (): Draft => ({ name: "", definition: "", record: "", mode: "records", where: [], aggregation: "sum", field: "" });

function recordsOf(apps: { name: string; records: StudioRecord[] }[] | undefined) {
  return (apps ?? []).flatMap((a) => a.records.map((r) => ({ ...r, app: a.name })));
}

function TermEditor({ orgId, id, onClose }: { orgId: string; id: string | null; onClose: () => void }) {
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const records = useMemo(() => recordsOf(overview?.apps), [overview]);
  const loaded = useQuery({
    queryKey: ["studio-item", orgId, id], enabled: !!id,
    queryFn: () => studio2.item(orgId, id!),
  });
  const [draft, setDraft] = useState<Draft | null>(id ? null : blank());
  const [error, setError] = useState<string | null>(null);
  if (id && loaded.data && !draft) {
    const b = loaded.data.body;
    setDraft({ name: loaded.data.name, definition: b.definition ?? "", record: b.record ?? "",
      mode: b.measure ? "number" : "records", where: b.where ?? [], aggregation: b.measure?.aggregation ?? "sum", field: b.measure?.field ?? "" });
  }
  const save = useMutation({
    mutationFn: async (d: Draft) => {
      const body = { definition: d.definition.trim(), record: d.record,
        where: d.mode === "records" ? d.where.filter((c) => c.field) : [],
        measure: d.mode === "number" && d.field ? { aggregation: d.aggregation, field: d.field } : null };
      return id ? studio2.save(orgId, id, { name: d.name.trim(), body }) : studio2.create(orgId, { kind: "term", name: d.name.trim(), body });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["studio-items", orgId, "term"] }); onClose(); },
    onError: (e: any) => setError(typeof e?.message === "string" ? e.message : "That could not be saved."),
  });
  if (!draft) return <Dialog title="Term" onClose={onClose}><Spinner /></Dialog>;
  const record = records.find((r) => r.key === draft.record);
  const fields = (record?.fields ?? []).filter((f) => !f.sensitive && f.kind !== "id");
  const set = (p: Partial<Draft>) => { setError(null); setDraft({ ...draft, ...p }); };
  const setCond = (i: number, p: Partial<Condition>) => set({ where: draft.where.map((c, n) => (n === i ? { ...c, ...p } : c)) });
  const ready = draft.name.trim() && draft.definition.trim() && (draft.mode === "records" ? true : !!draft.field) && (!draft.where.length && draft.mode === "records" ? true : !!draft.record);
  return (
    <Dialog title={id ? "Change this term" : "A new term"} onClose={onClose} width="max-w-2xl"
      footer={(
        <>
          <button type="button" className={btn("quiet")} onClick={onClose}>Cancel</button>
          <button type="button" className={btn("primary")} disabled={!ready || save.isPending} onClick={() => save.mutate(draft)}>
            <Busy on={save.isPending}>Save term</Busy>
          </button>
        </>
      )}>
      {error && <Notice tone="bad">{error}</Notice>}
      <Label text="Its name" hint="The words people use, like “Active customer” or “Net revenue”.">
        <input className={field} value={draft.name} maxLength={80} onChange={(e) => set({ name: e.target.value })} placeholder="Active customer" />
      </Label>
      <Label text="What it means" hint="One or two sentences. Ask reads this too.">
        <textarea className={field} rows={2} value={draft.definition} maxLength={600} onChange={(e) => set({ definition: e.target.value })}
          placeholder="A customer with an order in the last 90 days" />
      </Label>
      <Label text="What it is about" hint="Pick the kind of record. A term works only on that kind of record.">
        <select className={field} value={draft.record} onChange={(e) => set({ record: e.target.value, where: [], field: "" })}>
          <option value="">Just words — nothing to calculate</option>
          {records.map((r) => <option key={r.key} value={r.key}>{r.name} — {r.app}</option>)}
        </select>
      </Label>
      {draft.record && (
        <>
          <div role="radiogroup" aria-label="Kind of term" className="flex w-fit rounded-lg bg-ds-wash p-0.5 ring-1 ring-inset ring-ds-line">
            {([["records", "Picks records"], ["number", "Works out a number"]] as const).map(([m, w]) => (
              <button key={m} type="button" role="radio" aria-checked={draft.mode === m} onClick={() => set({ mode: m })}
                className={`rounded-md px-3 py-1.5 text-[13px] font-medium ${draft.mode === m ? "bg-ds-paper text-ds-ink shadow-sm" : "text-ds-ink-2 hover:text-ds-ink"}`}>{w}</button>
            ))}
          </div>
          {draft.mode === "records" ? (
            <div className="space-y-2">
              <p className="text-sm font-medium text-ds-ink">A {record?.name.toLowerCase()} counts when…</p>
              {draft.where.map((c, i) => {
                const f = fields.find((x) => x.name === c.field);
                return (
                  <div key={i} className="flex flex-wrap items-center gap-2">
                    <select aria-label="Field" className={`${field} !w-auto min-w-[10rem]`} value={c.field} onChange={(e) => setCond(i, { field: e.target.value, value: "" })}>
                      <option value="">Pick a field…</option>
                      {fields.map((x) => <option key={x.name} value={x.name}>{x.label}</option>)}
                    </select>
                    <select aria-label="Condition" className={`${field} !w-auto`} value={c.op} onChange={(e) => setCond(i, { op: e.target.value })}>
                      {OPS.map(([v, w]) => <option key={v} value={v}>{w}</option>)}
                    </select>
                    {NEEDS_VALUE(c.op) && (f?.kind === "choice" && f.choices.length && c.op !== "in" ? (
                      <select aria-label="Value" className={`${field} !w-auto`} value={String(c.value ?? "")} onChange={(e) => setCond(i, { value: e.target.value })}>
                        <option value="">Pick…</option>
                        {f.choices.map((ch) => <option key={ch} value={ch}>{ch}</option>)}
                      </select>
                    ) : (
                      <input aria-label="Value" className={`${field} !w-auto min-w-[8rem] flex-1`} placeholder={c.op === "in" ? "a, b, c" : "value"}
                        value={Array.isArray(c.value) ? c.value.join(", ") : String(c.value ?? "")}
                        onChange={(e) => setCond(i, { value: c.op === "in" ? e.target.value.split(",").map((x) => x.trim()).filter(Boolean) : e.target.value })} />
                    ))}
                    <button type="button" aria-label="Remove this condition" className="rounded-lg p-1.5 text-ds-ink-3 hover:bg-ds-wash hover:text-ds-bad"
                      onClick={() => set({ where: draft.where.filter((_, n) => n !== i) })}><X className="h-4 w-4" /></button>
                  </div>
                );
              })}
              <button type="button" className={btn("quiet", "sm")} onClick={() => set({ where: [...draft.where, { field: "", op: "is", value: "" }] })}>
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />Add a condition
              </button>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <select aria-label="How to add up" className={`${field} !w-auto`} value={draft.aggregation} onChange={(e) => set({ aggregation: e.target.value })}>
                {AGGS.map(([v, w]) => <option key={v} value={v}>{w}</option>)}
              </select>
              <select aria-label="Field" className={`${field} !w-auto min-w-[12rem]`} value={draft.field} onChange={(e) => set({ field: e.target.value })}>
                <option value="">Pick a field…</option>
                {fields.filter((x) => (["sum", "avg", "median"].includes(draft.aggregation) ? ["money", "number"].includes(x.kind) : true)).map((x) => <option key={x.name} value={x.name}>{x.label}</option>)}
              </select>
            </div>
          )}
        </>
      )}
    </Dialog>
  );
}

function Terms({ orgId }: { orgId: string }) {
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const { data, isLoading } = useQuery({ queryKey: ["studio-items", orgId, "term"], queryFn: () => studio2.items(orgId, "term") });
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const remove = useMutation({
    mutationFn: (id: string) => studio2.remove(orgId, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-items", orgId, "term"] }),
  });
  const nameOf = useMemo(() => {
    const m = new Map(recordsOf(overview?.apps).map((r) => [r.key, `${r.name} — ${r.app}`]));
    return (k: string | null | undefined) => (k ? m.get(k) ?? k : "");
  }, [overview]);
  const canWrite = !!overview?.me?.can_create;
  const terms = [...(data ?? [])].sort((a, b) => a.name.localeCompare(b.name));
  return (
    <StudioPage orgId={orgId}>
      <PageHead title="Terms" lead="Words your organisation has agreed on, such as “Active customer”. Write one once and every report, every board and Ask uses exactly that meaning."
        actions={canWrite && <button type="button" className={btn("primary")} onClick={() => setEditing("new")}><Plus className="h-4 w-4" aria-hidden="true" />New term</button>} />
      {isLoading ? <Spinner /> : !terms.length ? (
        <Empty icon={<BookText className="h-5 w-5" />} title="No terms yet"
          body="When two people count “active customers” differently, the numbers disagree. A term fixes that: it is written once and used everywhere.">
          {canWrite && <button type="button" className={btn("primary")} onClick={() => setEditing("new")}>Write the first term</button>}
        </Empty>
      ) : (
        <ul className="divide-y divide-ds-line overflow-hidden rounded-xl border border-ds-line bg-ds-paper">
          {terms.map((t: ItemSummary) => (
            <li key={t.id} className="flex flex-wrap items-start justify-between gap-3 p-4">
              <div className="min-w-0 flex-1 space-y-1">
                <p className="flex flex-wrap items-center gap-2 text-[15px] font-semibold text-ds-ink">
                  {t.name}
                  {t.glance?.record ? <Badge>{t.glance.number ? "A number" : "Picks records"}</Badge> : <Badge>Words only</Badge>}
                </p>
                {t.glance?.means && <p className="text-sm text-ds-ink-2">{t.glance.means}</p>}
                {t.glance?.record && <p className="text-xs text-ds-ink-3">About {nameOf(t.glance.record)}</p>}
              </div>
              {t.level !== "viewer" && (
                <div className="flex items-center gap-1">
                  <button type="button" className={btn("quiet", "sm")} onClick={() => setEditing(t.id)}>Change</button>
                  <button type="button" aria-label={`Delete ${t.name}`} className={btn("danger", "sm")}
                    onClick={() => { if (window.confirm(`Delete “${t.name}”? Reports that use it will say it is gone until it is written again.`)) remove.mutate(t.id); }}>
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {editing && <TermEditor orgId={orgId} id={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </StudioPage>
  );
}

export default function TermsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Terms orgId={orgId} />;
}
