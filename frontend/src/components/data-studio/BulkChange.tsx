"use client";
// Changing many records at once (plan 2026-12-27, part 2): say what to set — or that they go — see each record from
// what to what, then make the change through the app's own rules, with Undo for 30 days.

import { useEffect, useState } from "react";
import { ArrowRight } from "lucide-react";
import { ApiError } from "@/lib/api";
import { show, studio2, type BulkAsk, type BulkDone, type BulkPlan, type StudioField, type StudioRecord } from "@/lib/data-studio";
import { Badge, btn, Busy, Dialog, field as fieldCls, Label, Notice, pick } from "@/components/data-studio/kit";

/** The fields a change can set: never a sensitive one, an id or a file. */
export function settable(record: StudioRecord): StudioField[] {
  return record.fields.filter((f) => !f.sensitive && f.kind !== "id" && f.kind !== "file" && f.name !== "id");
}

function ValueInput({ f, value, onChange }: { f: StudioField; value: string; onChange: (v: string) => void }) {
  const id = "bulk-value";
  if (f.kind === "choice" && f.choices.length) {
    return (
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} className={`${pick} w-full`}>
        <option value="">Pick one</option>
        {f.choices.map((c) => <option key={c} value={c}>{show(c, "choice")}</option>)}
      </select>
    );
  }
  if (f.kind === "flag") {
    return (
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} className={`${pick} w-full`}>
        <option value="">Pick one</option><option value="yes">Yes</option><option value="no">No</option>
      </select>
    );
  }
  const type = f.kind === "date" ? "date" : f.kind === "time" ? "datetime-local" : f.kind === "number" || f.kind === "money" ? "number" : "text";
  return <input id={id} type={type} value={value} onChange={(e) => onChange(e.target.value)} className={fieldCls}
    placeholder={f.kind === "link" ? "Its name, as the app shows it" : undefined} />;
}

export function BulkChange({ orgId, record, ask, count, remove = false, startWith, onClose, onDone }: {
  orgId: string; record: StudioRecord; ask: BulkAsk; count: number; remove?: boolean;
  /** A field to start on (a quality problem's). */
  startWith?: string;
  onClose: () => void; onDone: (done: BulkDone) => void;
}) {
  const fields = settable(record);
  const [name, setName] = useState(startWith && fields.some((f) => f.name === startWith) ? startWith : fields[0]?.name ?? "");
  const [value, setValue] = useState("");
  const [empty, setEmpty] = useState(false);
  const [plan, setPlan] = useState<BulkPlan | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const f = fields.find((x) => x.name === name);
  const body: BulkAsk = remove ? { ...ask, remove: true } : { ...ask, set: { [name]: empty ? null : value } };

  const look = async () => {
    setBusy(true); setProblem(null);
    try { setPlan(await studio2.bulkPlan(orgId, body)); }
    catch (e) { setProblem(e instanceof ApiError ? e.message : "The change could not be worked out."); }
    finally { setBusy(false); }
  };
  useEffect(() => { if (remove) void look(); }, []);   // eslint-disable-line react-hooks/exhaustive-deps -- a removal has nothing to ask first

  const make = async () => {
    if (!plan) return;
    setBusy(true); setProblem(null);
    try { onDone(await studio2.bulkApply(orgId, { ...body, expect: plan.count })); }
    catch (e) { setProblem(e instanceof ApiError ? e.message : "The change could not be made."); setPlan(null); }
    finally { setBusy(false); }
  };

  const what = `${count.toLocaleString()} ${record.name.toLowerCase()} record${count === 1 ? "" : "s"}`;
  const where = plan ? (plan.side === "production" ? "the live app" : plan.side === "test" ? "Test" : "Preview") : null;
  return (
    <Dialog title={remove ? `Remove ${what}` : `Change ${what}`} onClose={onClose} width="max-w-2xl"
      footer={plan ? (
        <>
          {!remove && <button type="button" onClick={() => setPlan(null)} className={btn("quiet")}>Back</button>}
          <button type="button" onClick={onClose} className={btn("secondary")}>Cancel</button>
          <button type="button" disabled={busy || !plan.count} onClick={make} className={remove ? `${btn("primary")} !bg-ds-bad` : btn("primary")}>
            <Busy on={busy}>{remove ? `Remove ${plan.count.toLocaleString()}` : `Change ${plan.count.toLocaleString()}`}</Busy>
          </button>
        </>
      ) : remove ? null : (
        <>
          <button type="button" onClick={onClose} className={btn("secondary")}>Cancel</button>
          <button type="button" disabled={busy || !f || (!empty && !value.trim())} onClick={look} className={btn("primary")}>
            <Busy on={busy}>See the change</Busy>
          </button>
        </>
      )}>
      {!plan && !remove && f && (
        <div className="grid gap-4 sm:grid-cols-2">
          <Label text="Set">
            <select value={name} onChange={(e) => { setName(e.target.value); setValue(""); setEmpty(false); }} className={`${pick} w-full`} aria-label="The field to set">
              {fields.map((x) => <option key={x.name} value={x.name}>{x.label}</option>)}
            </select>
          </Label>
          <div className="space-y-1.5">
            <label htmlFor="bulk-value" className="block text-[13px] font-medium text-ds-ink-2">To</label>
            {!empty && <ValueInput f={f} value={value} onChange={setValue} />}
            <label className="flex items-center gap-2 text-[13px] text-ds-ink-2">
              <input type="checkbox" checked={empty} onChange={(e) => setEmpty(e.target.checked)} />Empty it instead
            </label>
          </div>
        </div>
      )}
      {!plan && !remove && !f && <Notice tone="warn">Nothing on these records can be changed here.</Notice>}
      {busy && !plan && remove && <p className="text-sm text-ds-ink-2">Working out what would go…</p>}
      {problem && <Notice tone="bad">{problem}</Notice>}
      {plan && (
        <div className="space-y-4">
          <p className="text-[15px] text-ds-ink">
            {plan.count
              ? <>{remove ? "This removes" : "This changes"} <strong>{plan.count.toLocaleString()}</strong> {record.name.toLowerCase()} record{plan.count === 1 ? "" : "s"} in <strong>{plan.app_name}</strong>{" "}<Badge tone={plan.side === "production" ? "warn" : "plain"}>{where}</Badge></>
              : "Nothing would change: these records already say that."}
          </p>
          {plan.already > 0 && plan.count > 0 && <p className="text-sm text-ds-ink-2">{plan.already.toLocaleString()} already say{plan.already === 1 ? "s" : ""} that and {plan.already === 1 ? "is" : "are"} left as {plan.already === 1 ? "it is" : "they are"}.</p>}
          {plan.sample.length > 0 && (
            <div className="max-h-72 overflow-auto rounded-xl border border-ds-line">
              <table className="w-full text-sm">
                <thead className="sticky top-0 bg-ds-wash text-left text-xs text-ds-ink-2">
                  <tr><th className="px-3 py-2 font-semibold">Record</th><th className="px-3 py-2 font-semibold">{remove ? "Now" : "Change"}</th></tr>
                </thead>
                <tbody className="divide-y divide-ds-line">
                  {plan.sample.map((x) => (
                    <tr key={x.id}>
                      <td className="whitespace-nowrap px-3 py-2 font-medium text-ds-ink">{x.name || x.id}</td>
                      <td className="px-3 py-2 text-ds-ink-2">
                        {x.fields.map((c, i) => (
                          <span key={i} className="mr-4 inline-flex items-center gap-1.5">
                            <span className="text-ds-ink-3">{c.field}</span>
                            <span className={remove ? "" : "line-through decoration-ds-ink-3/60"}>{show(c.before, undefined)}</span>
                            {!remove && <><ArrowRight className="h-3 w-3 text-ds-ink-3" aria-label="becomes" /><span className="font-medium text-ds-ink">{show(c.after, undefined)}</span></>}
                          </span>
                        ))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {plan.more > 0 && <p className="border-t border-ds-line px-3 py-2 text-xs text-ds-ink-3">and {plan.more.toLocaleString()} more like these</p>}
            </div>
          )}
          {plan.warnings.map((w) => <Notice key={w} tone="warn">{w}</Notice>)}
          {plan.count > 0 && <p className="text-[13px] text-ds-ink-3">Each record goes through {plan.app_name}’s own rules, as you. Anything it refuses is left as it was and said. You can undo the whole change for 30 days.</p>}
        </div>
      )}
    </Dialog>
  );
}
