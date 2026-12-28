"use client";
// Data Studio — Understand and predict (plan 2026-12-27, parts 4 and 6). A person names an outcome on a kind of record
// ("Status is Cancelled") and sees, worked out by code over only the rows they may read: what goes with it, the groups
// where it is most common, and which undecided records are likely to end that way, each with its reasons — after how
// good that is, tried on records it did not learn from. Every list opens its records.

import { use, useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowDownRight, ArrowUpRight, ChevronRight, Sparkles } from "lucide-react";
import { ApiError } from "@/lib/api";
import { outcomeFields, studio2, type Driver, type Outcome, type StudioField, type StudioRecord } from "@/lib/data-studio";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { Explore } from "@/components/data-studio/Explore";
import { Badge, btn, Empty, Label, Notice, PageHead, Panel, pick, Spinner, StudioPage } from "@/components/data-studio/kit";

const pct = (v: number) => `${Math.round(v * 100)}%`;
const fig = (v: number) => (Math.abs(v) >= 100 || Number.isInteger(v) ? Math.round(v).toLocaleString() : v.toLocaleString(undefined, { maximumFractionDigits: 2 }));

/** The values that most likely mean "not decided yet": the first of a choice's list when it reads like one. */
function likelyOpen(f: StudioField | undefined): string[] {
  const words = /^(open|new|pending|draft|in progress|active|waiting|requested|submitted|to do)$/i;
  return (f?.choices ?? []).filter((c) => words.test(c.trim()));
}

function OutcomePicker({ records, value, onChange }: {
  records: StudioRecord[]; value: { record: string; outcome: Outcome } | null;
  onChange: (v: { record: string; outcome: Outcome } | null) => void;
}) {
  const [record, setRecord] = useState(value?.record ?? "");
  const rec = records.find((r) => r.key === record);
  const fields = outcomeFields(rec);
  const [fieldName, setFieldName] = useState(value?.outcome.field ?? "");
  const f = fields.find((x) => x.name === fieldName);
  const [is, setIs] = useState<string>(value?.outcome.is == null ? "" : String(value.outcome.is));
  const [open, setOpen] = useState<string[]>(value?.outcome.open ?? []);
  const numeric = f && f.kind !== "choice" && f.kind !== "flag";
  useEffect(() => { if (f?.kind === "choice") setOpen(likelyOpen(f)); else setOpen([]); setIs(f?.kind === "flag" ? "true" : ""); }, [fieldName]); // eslint-disable-line react-hooks/exhaustive-deps
  const ready = !!(rec && f && (numeric || is));
  const go = () => {
    if (!ready || !f) return;
    const outcome: Outcome = numeric ? { field: f.name } : f.kind === "flag" ? { field: f.name, is: is === "true" } : { field: f.name, is, open: open.filter((o) => o !== is) };
    onChange({ record, outcome });
  };
  return (
    <div className="flex flex-wrap items-end gap-3 rounded-2xl border border-ds-line bg-ds-paper px-5 py-4">
      <Label text="Of">
        <select className={pick} value={record} onChange={(e) => { setRecord(e.target.value); setFieldName(""); onChange(null); }} aria-label="Which kind of record">
          <option value="">Pick records…</option>
          {records.map((r) => <option key={r.key} value={r.key}>{r.name}{r.rows != null ? ` (${r.rows.toLocaleString()})` : ""}</option>)}
        </select>
      </Label>
      {rec && (
        <Label text="Understand">
          <select className={pick} value={fieldName} onChange={(e) => setFieldName(e.target.value)} aria-label="Which field">
            <option value="">Pick a field…</option>
            {fields.map((x) => <option key={x.name} value={x.name}>{x.label}</option>)}
          </select>
        </Label>
      )}
      {f?.kind === "choice" && (
        <Label text="being">
          <select className={pick} value={is} onChange={(e) => setIs(e.target.value)} aria-label={`Which ${f.label.toLowerCase()}`}>
            <option value="">Pick one…</option>
            {f.choices.filter((c) => !open.includes(c)).map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </Label>
      )}
      {f?.kind === "flag" && (
        <Label text="being">
          <select className={pick} value={is} onChange={(e) => setIs(e.target.value)} aria-label={`${f.label}: yes or no`}>
            <option value="true">Yes</option><option value="false">No</option>
          </select>
        </Label>
      )}
      <button type="button" onClick={go} disabled={!ready} className={btn("primary")}>Work it out</button>
      {f?.kind === "choice" && (
        <fieldset className="basis-full space-y-1.5">
          <legend className="text-[13px] text-ds-ink-2">Not decided yet — these are predicted for, not learned from:</legend>
          <div className="flex flex-wrap gap-2">
            {f.choices.filter((c) => c !== is).map((c) => (
              <label key={c} className="inline-flex items-center gap-1.5 rounded-full border border-ds-line px-2.5 py-1 text-[13px] text-ds-ink">
                <input type="checkbox" checked={open.includes(c)} onChange={(e) => setOpen((o) => e.target.checked ? [...o, c] : o.filter((x) => x !== c))} />
                {c}
              </label>
            ))}
          </div>
        </fieldset>
      )}
    </div>
  );
}

function Bar({ value, usual, max }: { value: number; usual: number; max: number }) {
  const w = (v: number) => `${Math.max(2, Math.min(100, (v / (max || 1)) * 100))}%`;
  return (
    <span className="relative block h-2 w-full overflow-hidden rounded-full bg-ds-wash" aria-hidden="true">
      <span className={`absolute inset-y-0 left-0 rounded-full ${value >= usual ? "bg-ds-act" : "bg-ds-ink-3/50"}`} style={{ width: w(value) }} />
      <span className="absolute inset-y-[-2px] w-px bg-ds-ink" style={{ left: w(usual) }} />
    </span>
  );
}

function DriverRow({ d, usual, max, yesNo, onShow }: { d: Driver; usual: number; max: number; yesNo: boolean; onShow: () => void }) {
  const up = d.value >= usual;
  return (
    <li className="grid grid-cols-[1fr_auto] items-center gap-x-4 gap-y-1.5 py-3 sm:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_auto]">
      <p className="min-w-0 space-y-0.5" title={d.said}>
        <span className="block text-sm font-medium text-ds-ink">
          {up ? <ArrowUpRight className="mr-1 inline h-4 w-4 text-ds-act" aria-hidden="true" /> : <ArrowDownRight className="mr-1 inline h-4 w-4 text-ds-ink-3" aria-hidden="true" />}
          {d.when}
        </span>
        <span className="block text-[13px] text-ds-ink-2">
          {yesNo ? (up && d.times != null ? `${d.times.toFixed(1)}× the usual ${pct(usual)}` : `less often than the usual ${pct(usual)}`)
            : `${up ? "higher" : "lower"} than the usual ${fig(usual)}`} · {d.count.toLocaleString()} records
        </span>
        <span className="sr-only">{d.said}</span>
      </p>
      <span className="col-span-2 flex items-center gap-2 sm:col-span-1">
        <span className="w-12 text-right text-sm font-semibold tabular-nums text-ds-ink">{yesNo ? pct(d.value) : fig(d.value)}</span>
        <Bar value={d.value} usual={usual} max={max} />
      </span>
      <button type="button" onClick={onShow} className={`${btn("quiet", "sm")} row-start-1 sm:row-auto col-start-2 sm:col-start-auto`}>Show {d.count.toLocaleString()}<ChevronRight className="h-3.5 w-3.5" aria-hidden="true" /></button>
    </li>
  );
}

type Shown = { said: string; ids: string[] };

function Understand({ orgId, record, outcome, onShow }: { orgId: string; record: string; outcome: Outcome; onShow: (s: Shown) => void }) {
  const { data, isLoading, error } = useQuery({ queryKey: ["studio-understand", orgId, record, outcome], queryFn: () => studio2.understand(orgId, record, outcome), retry: false });
  if (isLoading) return <Spinner label="Looking at what goes with it" />;
  if (error || !data) return <Notice tone="bad">{error instanceof ApiError ? error.message : "It could not be worked out."}</Notice>;
  const yesNo = data.outcome.kind === "yes_no";
  const max = Math.max(data.usual, ...data.drivers.map((d) => d.value)) * 1.05;
  return (
    <Panel title="What goes with it" aside={<span className="text-[13px] text-ds-ink-2">{data.usual_said}</span>}>
      {data.none ? <p className="py-2 text-sm text-ds-ink-2">Nothing in these records goes with it more than chance would give.</p> : (
        <div className="space-y-5">
          {data.drivers.length > 0 && (
            <ul className="divide-y divide-ds-line">
              {data.drivers.map((d, i) => <DriverRow key={i} d={d} usual={data.usual} max={max} yesNo={yesNo} onShow={() => onShow({ said: d.said, ids: d.ids })} />)}
            </ul>
          )}
          {data.segments.length > 0 && (
            <div className="space-y-2">
              <h3 className="text-[13px] font-semibold uppercase tracking-wide text-ds-ink-2">Where it is most common</h3>
              <ul className="grid gap-3 md:grid-cols-3">
                {data.segments.map((s, i) => (
                  <li key={i} className="flex flex-col justify-between gap-3 rounded-xl border border-ds-line bg-ds-wash/40 p-4">
                    <div className="space-y-2">
                      <p className="text-2xl font-semibold tabular-nums text-ds-ink">{yesNo ? pct(s.value) : fig(s.value)}
                        {s.times != null && yesNo && <span className="ml-2 text-sm font-medium text-ds-act">{s.times.toFixed(1)}× the usual</span>}</p>
                      <ul className="space-y-1">{s.when.map((c) => <li key={c} className="text-[13px] text-ds-ink">{c}</li>)}</ul>
                    </div>
                    <button type="button" onClick={() => onShow({ said: s.said, ids: s.ids })} className={`${btn("secondary", "sm")} self-start`}>Show {s.count.toLocaleString()}<ChevronRight className="h-3.5 w-3.5" aria-hidden="true" /></button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
      {data.left_out.map((n) => <p key={n} className="pt-3 text-[13px] text-ds-ink-3">{n}</p>)}
    </Panel>
  );
}

function Predict({ orgId, record, outcome, onShow }: { orgId: string; record: string; outcome: Outcome; onShow: (s: Shown) => void }) {
  const { data, isLoading, error } = useQuery({ queryKey: ["studio-predict", orgId, record, outcome], queryFn: () => studio2.predict(orgId, record, outcome), retry: false });
  const [all, setAll] = useState(false);
  if (isLoading) return <Spinner label="Learning from the decided records" />;
  if (error || !data) return <Notice tone="bad">{error instanceof ApiError ? error.message : "It could not be worked out."}</Notice>;
  const yesNo = data.outcome.kind === "yes_no";
  const rows = all ? data.rows : data.rows.slice(0, 12);
  const grade = { good: "good", fair: "warn", weak: "bad" } as const;
  return (
    <Panel title={yesNo ? "Which are likely to end that way" : "What to expect"} aside={<Badge tone={grade[data.quality.grade]}>{data.quality.grade === "good" ? "Good at telling them apart" : data.quality.grade === "fair" ? "Fair" : "Weak — a hint only"}</Badge>}>
      <div className="space-y-4">
        <p className="text-sm text-ds-ink-2">{data.quality.said}</p>
        {data.note ? <Notice>{data.note}</Notice> : (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm font-medium text-ds-ink">{data.said}</p>
              {!!data.ids?.length && <button type="button" onClick={() => onShow({ said: data.said ?? "", ids: data.ids ?? [] })} className={btn("secondary", "sm")}>Show them<ChevronRight className="h-3.5 w-3.5" aria-hidden="true" /></button>}
            </div>
            <div className="overflow-x-auto rounded-xl border border-ds-line">
              <table className="w-full text-sm">
                <thead className="bg-ds-wash/60 text-left text-[12px] font-medium text-ds-ink-2">
                  <tr><th className="px-3 py-2">{data.name}</th><th className="px-3 py-2">{yesNo ? "How likely" : `Expected ${data.outcome.label.toLowerCase()}`}</th><th className="px-3 py-2">Mostly because</th></tr>
                </thead>
                <tbody className="divide-y divide-ds-line">
                  {rows.map((r) => (
                    <tr key={r.id}>
                      <td className="whitespace-nowrap px-3 py-2 font-medium text-ds-ink">{r.name}</td>
                      <td className="px-3 py-2">
                        {yesNo ? (
                          <span className="flex items-center gap-2">
                            <span className="w-10 text-right tabular-nums">{pct(r.score)}</span>
                            <span className="h-1.5 w-24 overflow-hidden rounded-full bg-ds-wash" aria-hidden="true"><span className="block h-full rounded-full bg-ds-act" style={{ width: pct(r.score) }} /></span>
                          </span>
                        ) : <span className="tabular-nums">{fig(r.score)}</span>}
                      </td>
                      <td className="px-3 py-2 text-ds-ink-2">{r.why.map((w) => w.said).join(" · ") || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {data.rows.length > 12 && <button type="button" onClick={() => setAll((a) => !a)} className={btn("quiet", "sm")}>{all ? "Fewer" : `All ${data.rows.length.toLocaleString()}`}</button>}
            {!!data.weights?.length && (
              <p className="text-[13px] text-ds-ink-2">What it goes by: {data.weights.map((w) => `${w.label} (${Math.round(w.weight * 100)}%)`).join(", ")}. Learned from {data.learned_from.toLocaleString()} decided records.</p>
            )}
          </>
        )}
        {data.left_out.map((n) => <p key={n} className="text-[13px] text-ds-ink-3">{n}</p>)}
      </div>
    </Panel>
  );
}

export default function PredictPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  const { data: overview, isLoading } = useOverview(orgId);
  const records = useMemo(() => (overview?.apps ?? []).flatMap((a) => a.records).filter((r) => (r.rows ?? 0) > 0 && !r.combined && outcomeFields(r).length), [overview]);
  const [ask, setAsk] = useState<{ record: string; outcome: Outcome } | null>(null);
  const [shown, setShown] = useState<Shown | null>(null);
  useEffect(() => { setShown(null); }, [ask]);
  useEffect(() => { if (shown) document.getElementById("predict-records")?.scrollIntoView({ behavior: "smooth", block: "start" }); }, [shown]);
  const rec = records.find((r) => r.key === ask?.record);
  return (
    <StudioPage orgId={orgId} wide>
      <PageHead title="Understand and predict" lead="Pick something that happens to a kind of record — an order cancelled, a claim settled, a bill paid late — and see what goes with it, where it is most common, and which records still open are likely to end that way. Worked out from the records you can see." />
      {isLoading ? <Spinner /> : !records.length ? (
        <Empty icon={<Sparkles className="h-5 w-5" />} title="Nothing to work out yet" body="Once an app's records with a choice, a yes/no or a number have been copied here, you can understand and predict them." />
      ) : (
        <div className="space-y-6">
          <OutcomePicker records={records} value={ask} onChange={setAsk} />
          {ask && <Understand orgId={orgId} record={ask.record} outcome={ask.outcome} onShow={setShown} />}
          {ask && <Predict orgId={orgId} record={ask.record} outcome={ask.outcome} onShow={setShown} />}
          {shown && rec && (
            <div className="space-y-3" id="predict-records">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm font-medium text-ds-ink">{shown.said}</p>
                <button type="button" onClick={() => setShown(null)} className={btn("quiet", "sm")}>Close</button>
              </div>
              <Explore orgId={orgId} record={rec} canWrite={!!overview?.me?.can_write} ids={shown.ids} />
            </div>
          )}
        </div>
      )}
    </StudioPage>
  );
}
