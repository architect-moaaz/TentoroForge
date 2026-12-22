"use client";
// Data Studio — Terms: the organisation's agreed meanings ("Active customer", "Net revenue", "Conversion rate").
// Written once, used by every report, board and Ask. A term picks records, works out a number (with its own
// conditions), divides one agreed number by another, or is only words. Anyone who may create proposes; nothing
// moves until a data owner accepts, having seen which reports would change and by how much.

import { AlertMe } from "@/components/data-studio/AlertMe";
import { use, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookText, Check, Plus, Trash2, X } from "lucide-react";
import { ago, studio2, termKind, type Condition, type Impact, type ImpactSide, type Item, type ItemSummary, type StudioRecord, type TermKind } from "@/lib/data-studio";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { btn, Badge, Busy, Dialog, Empty, Facts, field, Label, Notice, PageHead, Spinner, StudioPage } from "@/components/data-studio/kit";

const OPS: [string, string][] = [
  ["is", "is"], ["is_not", "is not"], ["in", "is one of"], ["gt", "is more than"], ["gte", "is at least"],
  ["lt", "is less than"], ["lte", "is at most"], ["contains", "contains"], ["empty", "is empty"], ["not_empty", "is filled in"],
];
const AGGS: [string, string][] = [
  ["count", "Count"], ["sum", "Add up"], ["avg", "Average"], ["median", "Middle value of"], ["min", "Smallest"], ["max", "Largest"], ["distinct", "Count the different"],
];
const KINDS: [TermKind, string, string][] = [
  ["records", "Picks records", "Which records count, like “Open claim”."],
  ["number", "A number", "How to work it out, like “Net revenue”."],
  ["rate", "A rate", "One agreed number over another, like “Conversion rate”."],
];
const KIND_LABEL: Record<TermKind, string> = { records: "Picks records", number: "A number", rate: "A rate", words: "Words only" };
const NEEDS_VALUE = (op: string) => op !== "empty" && op !== "not_empty";

type Draft = {
  name: string; definition: string; record: string; kind: TermKind; where: Condition[];
  aggregation: string; field: string; top: string; bottom: string; note: string;
};
const blank = (): Draft => ({ name: "", definition: "", record: "", kind: "records", where: [], aggregation: "count", field: "", top: "", bottom: "", note: "" });

function draftOf(name: string, b: Record<string, any>): Draft {
  const kind = termKind(b);
  return { name, definition: b.definition ?? "", record: b.record ?? "", kind: kind === "words" ? "records" : kind, where: b.where ?? [],
    aggregation: b.measure?.aggregation ?? "count", field: b.measure?.field ?? "", top: b.rate?.top ?? "", bottom: b.rate?.bottom ?? "", note: "" };
}

function bodyOf(d: Draft): Record<string, unknown> {
  const where = d.where.filter((c) => c.field);
  if (!d.record) return { definition: d.definition.trim(), record: "", where: [], measure: null, rate: null };
  if (d.kind === "rate") return { definition: d.definition.trim(), record: d.record, where: [], measure: null, rate: { top: d.top, bottom: d.bottom } };
  if (d.kind === "number") return { definition: d.definition.trim(), record: d.record, where,
    measure: { aggregation: d.aggregation, field: d.aggregation === "count" ? null : d.field }, rate: null };
  return { definition: d.definition.trim(), record: d.record, where, measure: null, rate: null };
}

function recordsOf(apps: { name: string; records: StudioRecord[] }[] | undefined) {
  return (apps ?? []).flatMap((a) => a.records.map((r) => ({ ...r, app: a.name })));
}

function Conditions({ draft, fields, set, lead }: {
  draft: Draft; fields: StudioRecord["fields"]; set: (p: Partial<Draft>) => void; lead: string;
}) {
  const setCond = (i: number, p: Partial<Condition>) => set({ where: draft.where.map((c, n) => (n === i ? { ...c, ...p } : c)) });
  return (
    <div className="space-y-2">
      <p className="text-sm font-medium text-ds-ink">{lead}</p>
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
  );
}

function TermEditor({ orgId, item, numbers, owner, onClose }: {
  orgId: string; item: Item | null; numbers: ItemSummary[]; owner: boolean; onClose: () => void;
}) {
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const records = useMemo(() => recordsOf(overview?.apps), [overview]);
  // a change waiting on the term is what its proposer goes on editing; otherwise the agreed meaning
  const start = item ? draftOf(item.body.proposal?.name ?? item.name, item.body.proposal?.body ?? item.body) : blank();
  const [draft, setDraft] = useState<Draft>(start);
  const [error, setError] = useState<string | null>(null);
  const agreed = !!item && (item.body.status ?? "agreed") === "agreed";
  const save = useMutation({
    mutationFn: async (d: Draft) => item
      ? studio2.save(orgId, item.id, { name: d.name.trim(), body: bodyOf(d), note: d.note.trim() || undefined })
      : studio2.create(orgId, { kind: "term", name: d.name.trim(), body: bodyOf(d) }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["studio-items", orgId, "term"] }); qc.invalidateQueries({ queryKey: ["studio-item", orgId] }); onClose(); },
    onError: (e: any) => setError(typeof e?.message === "string" ? e.message : "That could not be saved."),
  });
  const record = records.find((r) => r.key === draft.record);
  const fields = (record?.fields ?? []).filter((f) => !f.sensitive && f.kind !== "id");
  const set = (p: Partial<Draft>) => { setError(null); setDraft({ ...draft, ...p }); };
  const sameRecord = numbers.filter((n) => n.glance?.record === draft.record && n.id !== item?.id);
  const ruleOk = !draft.record || (draft.kind === "records" ? draft.where.some((c) => c.field)
    : draft.kind === "number" ? (draft.aggregation === "count" || !!draft.field)
      : !!draft.top && !!draft.bottom && draft.top !== draft.bottom);
  const ready = draft.name.trim() && (draft.definition.trim() || draft.record) && ruleOk;
  const waits = !owner || agreed;
  return (
    <Dialog title={item ? "Change this term" : "A new term"} onClose={onClose} width="max-w-2xl"
      footer={(
        <>
          <button type="button" className={btn("quiet")} onClick={onClose}>Cancel</button>
          <button type="button" className={btn("primary")} disabled={!ready || save.isPending} onClick={() => save.mutate(draft)}>
            <Busy on={save.isPending}>{item && agreed ? "Propose this change" : owner ? "Save term" : "Propose term"}</Busy>
          </button>
        </>
      )}>
      {error && <Notice tone="bad">{error}</Notice>}
      {waits && (
        <Notice>{item && agreed
          ? "Reports keep using today’s meaning until a data owner accepts this change. They will see which reports would move first."
          : "A data owner agrees new terms. Until then no report or answer uses it."}</Notice>
      )}
      <Label text="Its name" hint="The words people use, like “Active customer” or “Net revenue”.">
        <input className={field} value={draft.name} maxLength={80} onChange={(e) => set({ name: e.target.value })} placeholder="Active customer" />
      </Label>
      <Label text="What it means" hint="One or two sentences. Ask reads this too.">
        <textarea className={field} rows={2} value={draft.definition} maxLength={600} onChange={(e) => set({ definition: e.target.value })}
          placeholder="A customer with an order in the last 90 days" />
      </Label>
      <Label text="What it is about" hint="Pick the kind of record. A term works only on that kind of record.">
        <select className={field} value={draft.record} onChange={(e) => set({ record: e.target.value, where: [], field: "", top: "", bottom: "" })}>
          <option value="">Just words — nothing to calculate</option>
          {records.map((r) => <option key={r.key} value={r.key}>{r.name} — {r.app}</option>)}
        </select>
      </Label>
      {draft.record && (
        <>
          <div role="radiogroup" aria-label="Kind of term" className="flex w-fit flex-wrap rounded-lg bg-ds-wash p-0.5 ring-1 ring-inset ring-ds-line">
            {KINDS.map(([m, w, about]) => (
              <button key={m} type="button" role="radio" aria-checked={draft.kind === m} title={about} onClick={() => set({ kind: m })}
                className={`rounded-md px-3 py-1.5 text-[13px] font-medium ${draft.kind === m ? "bg-ds-paper text-ds-ink shadow-sm" : "text-ds-ink-2 hover:text-ds-ink"}`}>{w}</button>
            ))}
          </div>
          {draft.kind === "records" && <Conditions draft={draft} fields={fields} set={set} lead={`A ${record?.name.toLowerCase()} counts when…`} />}
          {draft.kind === "number" && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <select aria-label="How to work it out" className={`${field} !w-auto`} value={draft.aggregation} onChange={(e) => set({ aggregation: e.target.value })}>
                  {AGGS.map(([v, w]) => <option key={v} value={v}>{w}</option>)}
                </select>
                {draft.aggregation === "count" ? <span className="text-sm text-ds-ink-2">{record?.name.toLowerCase()}s</span> : (
                  <select aria-label="Field" className={`${field} !w-auto min-w-[12rem]`} value={draft.field} onChange={(e) => set({ field: e.target.value })}>
                    <option value="">Pick a field…</option>
                    {fields.filter((x) => (["sum", "avg", "median"].includes(draft.aggregation) ? ["money", "number"].includes(x.kind) : true)).map((x) => <option key={x.name} value={x.name}>{x.label}</option>)}
                  </select>
                )}
              </div>
              <Conditions draft={draft} fields={fields} set={set} lead={`Only counting ${record?.name.toLowerCase()}s where… (optional)`} />
            </div>
          )}
          {draft.kind === "rate" && (
            sameRecord.length < 2 ? (
              <Notice tone="warn">A rate divides two agreed numbers about {record?.name.toLowerCase()}s. Agree those first — for example “Orders” and “Paid orders”.</Notice>
            ) : (
              <div className="flex flex-wrap items-center gap-2 text-sm text-ds-ink">
                <select aria-label="On top" className={`${field} !w-auto min-w-[10rem]`} value={draft.top} onChange={(e) => set({ top: e.target.value })}>
                  <option value="">Pick a number…</option>
                  {sameRecord.map((n) => <option key={n.id} value={n.name}>{n.name}</option>)}
                </select>
                <span>as a share of</span>
                <select aria-label="Below" className={`${field} !w-auto min-w-[10rem]`} value={draft.bottom} onChange={(e) => set({ bottom: e.target.value })}>
                  <option value="">Pick a number…</option>
                  {sameRecord.map((n) => <option key={n.id} value={n.name}>{n.name}</option>)}
                </select>
                <span className="text-ds-ink-2">shown as a percentage</span>
              </div>
            )
          )}
        </>
      )}
      {item && agreed && (
        <Label text="Why the change" hint="For the data owner who reviews it.">
          <input className={field} value={draft.note} maxLength={500} onChange={(e) => set({ note: e.target.value })} placeholder="Finance now counts refunds separately" />
        </Label>
      )}
    </Dialog>
  );
}

function said(s: ImpactSide | undefined): string {
  if (!s) return "—";
  if ("cannot" in s) return "can’t run";
  if (!("rows" in s)) return s.number == null ? "nothing" : Number(s.number).toLocaleString();
  return `${s.rows} row${s.rows === 1 ? "" : "s"}${s.total != null ? `, total ${s.total.toLocaleString()}` : ""}`;
}

function describe(b: Record<string, any> | undefined): string {
  if (!b) return "";
  const k = termKind(b);
  const cond = (b.where ?? []).map((c: Condition) => `${c.field} ${OPS.find(([v]) => v === c.op)?.[1] ?? c.op}${NEEDS_VALUE(c.op) ? ` ${Array.isArray(c.value) ? c.value.join(", ") : c.value}` : ""}`).join(" and ");
  if (k === "rate") return `${b.rate.top} as a share of ${b.rate.bottom}`;
  if (k === "number") return `${AGGS.find(([v]) => v === b.measure.aggregation)?.[1] ?? b.measure.aggregation}${b.measure.field ? ` ${b.measure.field}` : ""}${cond ? `, only where ${cond}` : ""}`;
  if (k === "records") return cond;
  return "Words only";
}

function Review({ orgId, item, owner, me, onClose }: { orgId: string; item: Item; owner: boolean; me: string; onClose: () => void }) {
  const qc = useQueryClient();
  const proposed = (item.body.status ?? "agreed") === "proposed";
  const p = item.body.proposal;
  const impact = useQuery({ queryKey: ["studio-impact", orgId, item.id, item.version, !!p], queryFn: () => studio2.impact(orgId, item.id) });
  const done = () => { qc.invalidateQueries({ queryKey: ["studio-items", orgId, "term"] }); qc.invalidateQueries({ queryKey: ["studio-item", orgId] }); onClose(); };
  const accept = useMutation({ mutationFn: () => studio2.acceptTerm(orgId, item.id), onSuccess: done });
  const down = useMutation({ mutationFn: () => studio2.turnDownTerm(orgId, item.id), onSuccess: done });
  const by = p?.by ?? item.body.proposed_by;
  const mayTurnDown = owner || by === me;
  const err = accept.error ?? down.error;
  const im: Impact | undefined = impact.data;
  return (
    <Dialog title={proposed ? `New term: ${item.name}` : `Change to ${item.name}`} onClose={onClose} width="max-w-2xl"
      footer={(
        <>
          <button type="button" className={btn("quiet")} onClick={onClose}>Close</button>
          {mayTurnDown && <button type="button" className={btn("secondary")} disabled={down.isPending} onClick={() => down.mutate()}><Busy on={down.isPending}>{proposed ? "Turn down and remove" : "Turn down"}</Busy></button>}
          {owner && <button type="button" className={btn("primary")} disabled={accept.isPending} onClick={() => accept.mutate()}><Busy on={accept.isPending}><Check className="h-4 w-4" aria-hidden="true" />Accept</Busy></button>}
        </>
      )}>
      {err && <Notice tone="bad">{(err as any)?.message ?? "That did not work."}</Notice>}
      <p className="text-[13px] text-ds-ink-2">Proposed by {by ?? "someone"}{(p?.at ?? item.body.proposed_at) ? ` ${ago(p?.at ?? item.body.proposed_at)}` : ""}.{p?.note ? ` “${p.note}”` : ""}</p>
      {proposed ? (
        <div className="rounded-xl border border-ds-line p-3 text-sm">
          <p className="font-medium text-ds-ink">{describe(item.body)}</p>
          {item.body.definition && <p className="text-ds-ink-2">{item.body.definition}</p>}
        </div>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="rounded-xl border border-ds-line p-3 text-sm">
            <p className="text-xs font-medium uppercase tracking-wide text-ds-ink-3">Today</p>
            <p className="font-medium text-ds-ink">{item.name}</p>
            <p className="text-ds-ink-2">{describe(item.body)}</p>
            {item.body.definition && <p className="mt-1 text-ds-ink-3">{item.body.definition}</p>}
          </div>
          <div className="rounded-xl border border-ds-act/40 bg-ds-act-soft/40 p-3 text-sm">
            <p className="text-xs font-medium uppercase tracking-wide text-ds-ink-3">Proposed</p>
            <p className="font-medium text-ds-ink">{p?.name ?? item.name}</p>
            <p className="text-ds-ink-2">{describe(p?.body)}</p>
            {p?.body?.definition && <p className="mt-1 text-ds-ink-3">{p.body.definition}</p>}
          </div>
        </div>
      )}
      <div className="space-y-2">
        <p className="text-sm font-semibold text-ds-ink">What it would change</p>
        {impact.isLoading ? <Spinner label="Running the reports both ways" /> : !im ? null : !im.reports.length && !im.row_rules.length ? (
          <p className="text-sm text-ds-ink-2">Nothing uses {proposed ? "it" : "this term"} yet{im.hidden ? ` that you can open (${im.hidden} you can’t)` : ""}.</p>
        ) : (
          <>
            {!!im.reports.length && (
              <table className="w-full text-sm">
                <thead><tr className="text-left text-xs text-ds-ink-3"><th className="py-1 font-medium">Report or tile</th><th className="py-1 font-medium">Today</th><th className="py-1 font-medium">After</th></tr></thead>
                <tbody className="divide-y divide-ds-line">
                  {im.reports.map((r) => (
                    <tr key={`${r.id}-${r.label}`}>
                      <td className="py-1.5 pr-2"><Link className="text-ds-ink hover:underline" href={`/org/${orgId}/data-studio/${r.kind === "board" ? "boards" : "reports"}/${r.id}`}>{r.label}</Link></td>
                      <td className="py-1.5 pr-2 text-ds-ink-2">{said(r.before)}</td>
                      <td className={`py-1.5 ${r.changes ? "font-semibold text-ds-ink" : "text-ds-ink-3"}`}>{said(r.after)}{r.changes === false ? " (same)" : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {im.own_rows && <p className="text-[13px] text-ds-ink-3">Worked out on the rows you may see; others may see different numbers.</p>}
            {im.row_rules.map((r) => <Notice key={r.id} tone="warn">{r.name}: {r.says}.</Notice>)}
            {!!im.more && <p className="text-[13px] text-ds-ink-3">And {im.more} more not run here.</p>}
            {!!im.hidden && <p className="text-[13px] text-ds-ink-3">{im.hidden} more you can’t open.</p>}
          </>
        )}
      </div>
    </Dialog>
  );
}

function UsedBy({ orgId, id }: { orgId: string; id: string }) {
  const { data } = useQuery({ queryKey: ["studio-lineage", orgId, id], queryFn: () => studio2.lineage(orgId, id) });
  if (!data) return null;
  if (!data.used_by.length) return <p className="text-xs text-ds-ink-3">Not used yet{data.hidden ? ` by anything you can open (${data.hidden} you can’t)` : ""}.</p>;
  return (
    <p className="text-xs text-ds-ink-3">
      Used by {data.used_by.map((u, i) => (
        <span key={`${u.id}-${i}`}>{i ? ", " : ""}{u.kind === "term" || u.kind === "source" ? u.name : (
          <Link className="text-ds-ink-2 hover:underline" href={`/org/${orgId}/data-studio/${u.kind === "board" ? "boards" : "reports"}/${u.id}`}>{u.name}</Link>
        )}{u.via ? ` (${u.via})` : ""}</span>
      ))}{data.hidden ? ` and ${data.hidden} more you can’t open` : ""}.
    </p>
  );
}

function Terms({ orgId }: { orgId: string }) {
  const qc = useQueryClient();
  const search = useSearchParams();
  const { data: overview } = useOverview(orgId);
  const { data, isLoading } = useQuery({ queryKey: ["studio-items", orgId, "term"], queryFn: () => studio2.items(orgId, "term") });
  const [editing, setEditing] = useState<string | "new" | null>(null);
  const [reviewing, setReviewing] = useState<string | null>(search.get("term"));
  const [alerting, setAlerting] = useState<{ id: string; kind: string; name: string } | null>(null);
  const open = useQuery({
    queryKey: ["studio-item", orgId, editing ?? reviewing], enabled: !!(editing && editing !== "new") || !!reviewing,
    queryFn: () => studio2.item(orgId, (editing && editing !== "new" ? editing : reviewing)!),
  });
  const remove = useMutation({
    mutationFn: (id: string) => studio2.remove(orgId, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-items", orgId, "term"] }),
  });
  const nameOf = useMemo(() => {
    const m = new Map(recordsOf(overview?.apps).map((r) => [r.key, `${r.name} — ${r.app}`]));
    return (k: string | null | undefined) => (k ? m.get(k) ?? k : "");
  }, [overview]);
  const owner = !!(overview?.me?.is_data_owner ?? overview?.me?.is_admin);
  const canPropose = !!overview?.me?.can_create || owner;
  const terms = [...(data ?? [])].sort((a, b) => Number(!!b.glance?.proposal || b.glance?.status === "proposed") - Number(!!a.glance?.proposal || a.glance?.status === "proposed") || a.name.localeCompare(b.name));
  const agreedNumbers = terms.filter((t) => t.glance?.term_kind === "number" && t.glance?.status !== "proposed");
  const waiting = terms.filter((t) => t.glance?.proposal || t.glance?.status === "proposed").length;
  const shown = open.data && open.data.id === (editing ?? reviewing) ? open.data : null;
  return (
    <StudioPage orgId={orgId}>
      <PageHead title="Terms" lead="The meanings your organisation has agreed on, such as “Active customer” or “Net revenue”. Every report, board and Ask uses exactly that meaning, and a change reaches them all at once."
        actions={canPropose && <button type="button" className={btn("primary")} onClick={() => setEditing("new")}><Plus className="h-4 w-4" aria-hidden="true" />{owner ? "New term" : "Propose a term"}</button>} />
      {!!waiting && <Notice tone="warn">{waiting} {waiting === 1 ? "term waits" : "terms wait"} for a data owner{owner ? " — you are one" : ""}.</Notice>}
      {isLoading ? <Spinner /> : !terms.length ? (
        <Empty icon={<BookText className="h-5 w-5" />} title="No terms yet"
          body="When two people count “active customers” differently, the numbers disagree. A term fixes that: it is agreed once and used everywhere.">
          {canPropose && <button type="button" className={btn("primary")} onClick={() => setEditing("new")}>{owner ? "Write the first term" : "Propose the first term"}</button>}
        </Empty>
      ) : (
        <ul className="divide-y divide-ds-line overflow-hidden rounded-xl border border-ds-line bg-ds-paper">
          {terms.map((t: ItemSummary) => {
            const proposed = t.glance?.status === "proposed";
            const kind = t.glance?.term_kind ?? (t.glance?.record ? (t.glance.number ? "number" : "records") : "words");
            return (
              <li key={t.id} className="flex flex-wrap items-start justify-between gap-3 p-4">
                <div className="min-w-0 flex-1 space-y-1">
                  <p className="flex flex-wrap items-center gap-2 text-[15px] font-semibold text-ds-ink">
                    {t.name}
                    <Badge>{KIND_LABEL[kind]}</Badge>
                    {proposed ? <Badge tone="warn">Proposed</Badge> : t.glance?.proposal ? <Badge tone="warn">Change waiting</Badge> : <Badge tone="good">Agreed</Badge>}
                  </p>
                  {t.glance?.means && <p className="text-sm text-ds-ink-2">{t.glance.means}</p>}
                  <Facts items={[t.glance?.record && `About ${nameOf(t.glance.record)}`, t.updated_at && `Changed ${ago(t.updated_at)}`]} />
                  {!proposed && <UsedBy orgId={orgId} id={t.id} />}
                </div>
                <div className="flex items-center gap-1">
                  {(proposed || t.glance?.proposal) && <button type="button" className={btn(owner ? "primary" : "secondary", "sm")} onClick={() => setReviewing(t.id)}>{owner ? "Review" : "See the change"}</button>}
                  {!proposed && t.glance?.term_kind && ["number", "rate"].includes(t.glance.term_kind) && (
                    <button type="button" className={btn("quiet", "sm")} onClick={() => setAlerting({ id: t.id, kind: "term", name: t.name })}>Alert me</button>
                  )}
                  {canPropose && <button type="button" className={btn("quiet", "sm")} onClick={() => setEditing(t.id)}>{owner && proposed ? "Edit" : "Propose a change"}</button>}
                  {owner && (
                    <button type="button" aria-label={`Delete ${t.name}`} className={btn("danger", "sm")}
                      onClick={() => { if (window.confirm(`Delete “${t.name}”? Reports that use it will say it is gone until it is written again.`)) remove.mutate(t.id); }}>
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {editing === "new" && <TermEditor orgId={orgId} item={null} numbers={agreedNumbers} owner={owner} onClose={() => setEditing(null)} />}
      {editing && editing !== "new" && (shown
        ? <TermEditor key={shown.id} orgId={orgId} item={shown} numbers={agreedNumbers} owner={owner} onClose={() => setEditing(null)} />
        : <Dialog title="Term" onClose={() => setEditing(null)}><Spinner /></Dialog>)}
      {alerting && <AlertMe orgId={orgId} item={alerting} onClose={() => setAlerting(null)} />}
      {reviewing && !editing && (shown
        ? <Review orgId={orgId} item={shown} owner={owner} me={overview?.me?.email ?? ""} onClose={() => setReviewing(null)} />
        : <Dialog title="Term" onClose={() => setReviewing(null)}><Spinner /></Dialog>)}
    </StudioPage>
  );
}

export default function TermsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Terms orgId={orgId} />;
}
