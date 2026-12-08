"use client";
// A feed: Source → clean-up steps → destination (spec §3.6, §9.2).

import { use, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Loader2, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2 } from "@/lib/data-studio";
import { StudioHeader, useOverview } from "@/components/data-studio/StudioHeader";
import { Runs } from "@/components/data-studio/Runs";
import { useDebounced } from "@/components/data-studio/ReportBuilder";

type Step = Record<string, any> & { kind: string };
type Body = { from: { record: string }; steps: Step[]; to: Record<string, any>; mapping: Record<string, string>; promoted?: boolean; paused?: boolean };

const STEP_WORDS: Record<string, (s: Step) => string> = {
  keep_where: (s) => `Keep rows where ${(s.where ?? []).map((w: any) => `${w.column} ${w.op} ${w.value ?? ""}`).join(" and ")}`,
  rename: (s) => `Rename “${s.from}” to “${s.to}”`,
  split: (s) => `Split “${s.column}” into ${(s.into ?? []).map((x: string) => `“${x}”`).join(" and ")}`,
  join: (s) => `Join ${(s.columns ?? []).join(", ")} into “${s.into}”`,
  change_type: (s) => `Make “${s.column}” a ${s.to}`,
  convert_currency: (s) => `Convert “${s.column}” at ${s.rate}${s.note ? ` (${s.note})` : ""}`,
  lookup: (s) => `Look up ${s.take} by ${s.column}`,
  dedupe: (s) => `Remove duplicates by ${(s.by ?? []).join(", ") || "every column"}`,
  fill_empty: (s) => `Fill empty “${s.column}” with “${s.value}”`,
  calc: (s) => `Add “${s.into}” = ${s.expression}`,
};

function Feed({ orgId, feedId }: { orgId: string; feedId: string }) {
  const isNew = feedId === "new";
  const router = useRouter();
  const qc = useQueryClient();
  const { data: overview } = useOverview(orgId);
  const { data: item } = useQuery({ queryKey: ["studio-item", orgId, feedId], queryFn: () => studio2.item(orgId, feedId), enabled: !isNew });
  const [name, setName] = useState("New feed");
  const [body, setBody] = useState<Body | null>(null);
  const [words, setWords] = useState("");
  const [picked, setPicked] = useState<number | null>(null);
  const [result, setResult] = useState<any>(null);
  useEffect(() => {
    if (body) return;
    if (item) { setBody(item.body as Body); setName(item.name); return; }
    if (isNew && overview) {
      const first = overview.apps.find((a) => a.kind === "source")?.records[0] ?? overview.apps[0]?.records[0];
      setBody({ from: { record: first?.key ?? "" }, steps: [], to: { kind: "app", record: "", side: "test", match_on: "" }, mapping: {} });
    }
  }, [item, isNew, overview, body]);

  const debounced = useDebounced(body, 500);
  const { data: pv, error: pvError, isFetching } = useQuery({
    queryKey: ["studio-feed-preview", orgId, JSON.stringify(debounced)],
    queryFn: () => studio2.previewFeed(orgId, debounced as unknown as Record<string, unknown>, !Object.keys(debounced?.mapping ?? {}).length),
    enabled: !!debounced?.from.record,
  });
  useEffect(() => {   // take the suggested matches once, when there are none yet
    if (pv?.suggested && body && !Object.keys(body.mapping).length && Object.keys(pv.suggested.mapping).length) {
      setBody({ ...body, mapping: pv.suggested.mapping });
    }
  }, [pv]);  // eslint-disable-line react-hooks/exhaustive-deps

  const addStep = useMutation({
    mutationFn: () => studio2.stepFromWords(orgId, words, pv?.columns ?? []),
    onSuccess: (r) => { if (r.step && body) { setBody({ ...body, steps: [...body.steps, r.step as Step] }); setWords(""); } },
  });
  const save = useMutation({
    mutationFn: () => (isNew ? studio2.makeFeed(orgId, name, body as any) : studio2.saveFeed(orgId, feedId, name, body as any)),
    onSuccess: (saved) => {
      qc.setQueryData(["studio-item", orgId, saved.id], saved);
      setBody(saved.body as Body);
      if (isNew) router.replace(`/org/${orgId}/data-studio/feeds/${saved.id}`);
    },
  });
  const run = useMutation({
    mutationFn: (dry: boolean) => studio2.runFeed(orgId, feedId, dry),
    onSuccess: (r) => { setResult(r); qc.invalidateQueries({ queryKey: ["studio-runs", orgId, feedId] }); },
  });
  const promote = useMutation({
    mutationFn: () => studio2.promote(orgId, feedId),
    onSuccess: (saved) => { setBody(saved.body as Body); qc.setQueryData(["studio-item", orgId, feedId], saved); },
  });
  const nightly = useMutation({ mutationFn: () => studio2.scheduleFeed(orgId, feedId, { kind: "daily", hour: 2, tz: Intl.DateTimeFormat().resolvedOptions().timeZone }) });

  const records = useMemo(() => (overview?.apps ?? []).flatMap((a) => a.records.map((r) => ({ ...r, appName: a.name, kind: a.kind }))), [overview]);
  const appRecords = records.filter((r) => r.kind !== "source");
  const dest = records.find((r) => r.key === body?.to.record);
  if (!body) return <div className="flex min-h-full flex-col"><StudioHeader orgId={orgId} /><Loader2 className="m-8 h-5 w-5 animate-spin text-slate-400" /></div>;
  const setTo = (patch: Record<string, any>) => setBody({ ...body, to: { ...body.to, ...patch } });
  const fields: { name: string; label: string; required: boolean }[] = pv?.fields ?? [];
  const need = fields.filter((f) => f.required && !body.mapping[f.name]).length;
  const matched = Object.keys(body.mapping).filter((k) => body.mapping[k]).length;
  const sel = "rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-950";
  const side = body.to.side as string;

  return (
    <div className="flex min-h-full flex-col">
      <StudioHeader orgId={orgId} />
      <div className="space-y-5 px-6 py-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <input aria-label="Feed name" value={name} onChange={(e) => setName(e.target.value)}
            className="min-w-0 rounded-md border border-transparent bg-transparent px-1 text-2xl font-semibold hover:border-slate-200 focus:border-blue-400 dark:text-white" />
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={() => save.mutate()} disabled={save.isPending}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium dark:border-slate-700">
              {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}Save
            </button>
            {!isNew && <>
              <button type="button" onClick={() => run.mutate(true)} disabled={run.isPending} className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium dark:border-slate-700">Try it (writes nothing)</button>
              <button type="button" onClick={() => { if (confirm(`Write these rows into ${dest?.appName ?? "the destination"}${body.to.kind === "app" ? ` (${side})` : ""}?`)) run.mutate(false); }} disabled={run.isPending}
                className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-60">
                {run.isPending && <Loader2 className="h-4 w-4 animate-spin" />}{body.to.kind === "app" ? `Run on ${side === "production" ? "Production" : side === "preview" ? "the preview" : "Test"}` : "Run"}
              </button>
              {body.to.kind === "app" && side !== "production" && <button type="button" onClick={() => promote.mutate()} className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium dark:border-slate-700">Promote to Production</button>}
              <button type="button" onClick={() => nightly.mutate()} className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium dark:border-slate-700">{nightly.data ? nightly.data.words : "Run every night"}</button>
            </>}
          </div>
        </div>
        {[save, run, promote].map((m, i) => m.isError ? <p key={i} className="text-sm text-red-700">{m.error instanceof ApiError ? m.error.message : "That did not work."}</p> : null)}
        {result && <p className={`rounded-lg px-4 py-2 text-sm ${result.status === "done" ? "bg-emerald-50 text-emerald-900" : "bg-amber-50 text-amber-900"}`}>{result.message}</p>}
        {body.paused && <p className="rounded-lg bg-amber-50 px-4 py-2 text-sm text-amber-900">This feed is paused.</p>}

        <div className="grid gap-4 lg:grid-cols-[1fr_1.4fr_1fr]">
          <section className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">From</h2>
            <select aria-label="Where the rows come from" value={body.from.record} onChange={(e) => setBody({ ...body, from: { record: e.target.value }, mapping: {} })} className={`${sel} w-full`}>
              {(overview?.apps ?? []).map((a) => <optgroup key={a.short_id} label={a.name}>{a.records.map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}</optgroup>)}
            </select>
            {pv && <p className="text-xs text-slate-500">{pv.rows_in?.toLocaleString()} rows in · {pv.rows_out?.toLocaleString()} after the steps</p>}
          </section>
          <section className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Clean up — click a step to see before and after</h2>
            {body.steps.map((s, i) => (
              <div key={i} className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-sm ${picked === i ? "border-blue-500" : "border-slate-200 dark:border-slate-700"}`}>
                <button type="button" onClick={() => setPicked(picked === i ? null : i)} className="flex-1 text-left">
                  <span className="mr-2 inline-flex h-5 w-5 items-center justify-center rounded-full bg-blue-50 text-xs font-bold text-blue-800">{i + 1}</span>{(STEP_WORDS[s.kind] ?? ((x: Step) => x.kind))(s)}
                </button>
                <button type="button" aria-label="Remove step" onClick={() => setBody({ ...body, steps: body.steps.filter((_, k) => k !== i) })}><Trash2 className="h-3.5 w-3.5 text-slate-500" /></button>
              </div>
            ))}
            <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (words.trim()) addStep.mutate(); }}>
              <label htmlFor="step-words" className="sr-only">Add a step in words</label>
              <input id="step-words" value={words} onChange={(e) => setWords(e.target.value)} placeholder="e.g. split the full name, keep only this year"
                className="min-w-0 flex-1 rounded-md border border-slate-300 px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-950" />
              <button type="submit" disabled={addStep.isPending || !words.trim()} className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-slate-900">Add</button>
            </form>
            {addStep.data?.ask && <p className="text-xs text-amber-800">{addStep.data.ask}</p>}
          </section>
          <section className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Into</h2>
            <select aria-label="Where the rows go" value={body.to.kind === "dataset" ? "__dataset" : body.to.record ?? ""} onChange={(e) =>
              setBody({ ...body, mapping: {}, to: e.target.value === "__dataset" ? { kind: "dataset", name: `${name} output` } : { kind: "app", record: e.target.value, side: "test", match_on: "" } })} className={`${sel} w-full`}>
              <option value="">Pick…</option>
              <option value="__dataset">A new dataset</option>
              {appRecords.map((r) => <option key={r.key} value={r.key}>{r.appName} › {r.name}</option>)}
            </select>
            {body.to.kind === "dataset" && <input aria-label="Dataset name" value={body.to.name ?? ""} onChange={(e) => setTo({ name: e.target.value })} className={`${sel} w-full`} />}
            {body.to.kind === "app" && body.to.record && <>
              <p className="text-xs text-slate-600 dark:text-slate-400">{side === "production" ? "Writing to Production — real records." : "Writing to the Test side first. When it looks right, promote it."} The app’s rules and workflows run on every row.</p>
              <label className="block text-xs text-slate-500">A row is the same record when this matches
                <select value={body.to.match_on ?? ""} onChange={(e) => setTo({ match_on: e.target.value })} className={`${sel} mt-1 w-full`}>
                  <option value="">Pick…</option>{fields.map((f) => <option key={f.name} value={f.name}>{f.label}</option>)}
                </select>
              </label>
              <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={!!body.to.remove_missing}
                onChange={(e) => { if (!e.target.checked || prompt(`Type “${dest?.name}” to remove records this source no longer has`) === dest?.name) setTo({ remove_missing: e.target.checked }); }} />
                Remove records the source no longer has</label>
            </>}
          </section>
        </div>

        {picked !== null && pv?.steps?.[picked] && <StepPreview step={pv.steps[picked]} />}
        {pvError && <p className="text-sm text-amber-800">{pvError instanceof ApiError ? pvError.message : "The preview could not run."}</p>}

        {body.to.kind === "app" && fields.length > 0 && (
          <section className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-baseline justify-between"><h2 className="text-sm font-semibold">Matching the columns to {dest?.name}</h2>
              <span className={`text-sm font-semibold ${need ? "text-amber-800" : "text-emerald-700"}`}>{matched} match{need ? `, ${need} need you` : ""}</span></div>
            <div className="grid gap-2 sm:grid-cols-2">
              {fields.map((f) => (
                <label key={f.name} className="flex items-center gap-2 text-sm">
                  <select aria-label={`Column for ${f.label}`} value={body.mapping[f.name] ?? ""} onChange={(e) => {
                    const m = { ...body.mapping }; if (e.target.value) m[f.name] = e.target.value; else delete m[f.name]; setBody({ ...body, mapping: m });
                  }} className={`${sel} min-w-0 flex-1 ${f.required && !body.mapping[f.name] ? "border-amber-400 bg-amber-50" : ""}`}>
                    <option value="">{f.required ? "Needs you — pick a column" : "Leave it out"}</option>
                    {(pv?.columns ?? []).map((c: string) => <option key={c} value={c}>{c}</option>)}
                  </select>
                  <ArrowRight className="h-3.5 w-3.5 shrink-0 text-slate-400" /><span className="w-40 shrink-0 truncate">{f.label}{f.required ? " *" : ""}</span>
                </label>
              ))}
            </div>
          </section>
        )}

        {(pv?.plan || pv?.plan_problem) && (
          <section className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
            <h2 className="flex items-center gap-2 text-sm font-semibold">What will happen {isFetching && <Loader2 className="h-3.5 w-3.5 animate-spin" />}</h2>
            {pv.plan_problem ? <p className="text-sm text-amber-800">{pv.plan_problem}</p> : (
              <div className="grid gap-2 sm:grid-cols-4">
                {[["new", "new records", "bg-emerald-50"], ["changed", "changed", "bg-blue-50"], ["removed", "removed", "bg-slate-50"], ["refused", "refused", "bg-amber-50"]].map(([k, w, c]) => (
                  <div key={k} className={`rounded-lg p-3 ${c} dark:bg-slate-800`}><div className="text-2xl font-semibold">{(pv.plan[k] ?? 0).toLocaleString()}</div><div className="text-xs text-slate-600">{w}</div></div>
                ))}
              </div>
            )}
            {(pv.plan?.warnings ?? []).map((w: string) => <p key={w} className="text-xs text-slate-600 dark:text-slate-400">{w}</p>)}
            {pv.plan?.refused_rows?.length > 0 && <ul className="space-y-1 text-xs text-amber-900">{pv.plan.refused_rows.slice(0, 5).map((r: any, i: number) => <li key={i}><b>{r.reason}</b> {JSON.stringify(r.row).slice(0, 140)}</li>)}</ul>}
            {pv.workflows && (pv.workflows.created?.length || pv.workflows.updated?.length) ? (
              <p className="text-xs text-slate-600 dark:text-slate-400">The app’s workflows that will run: {[...(pv.workflows.created ?? []).map((w: string) => `${w} (on each new record)`), ...(pv.workflows.updated ?? []).map((w: string) => `${w} (on each change)`)].join("; ")}.</p>
            ) : null}
          </section>
        )}
        {!isNew && <Runs orgId={orgId} itemId={feedId} canUndo />}
      </div>
    </div>
  );
}

function StepPreview({ step }: { step: { step: number; before: Record<string, unknown>[]; after: Record<string, unknown>[]; rows_before: number; rows_after: number } }) {
  const table = (rows: Record<string, unknown>[], tint: string) => (
    <div className="overflow-x-auto"><table className="w-full text-xs"><thead><tr>{Object.keys(rows[0] ?? {}).map((k) => <th key={k} className="px-2 py-1 text-left text-slate-500">{k}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i} className={tint}>{Object.values(r).map((v, j) => <td key={j} className="whitespace-nowrap px-2 py-1">{v === null || v === undefined ? "—" : String(v)}</td>)}</tr>)}</tbody></table></div>
  );
  return (
    <section className="space-y-2 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
      <h2 className="text-sm font-semibold">Step {step.step}: before ({step.rows_before.toLocaleString()} rows) and after ({step.rows_after.toLocaleString()} rows)</h2>
      {table(step.before, "")}{table(step.after, "bg-emerald-50 dark:bg-emerald-950")}
    </section>
  );
}

export default function FeedPage({ params }: { params: Promise<{ orgId: string; feedId: string }> }) {
  const { orgId, feedId } = use(params);
  return <Feed orgId={orgId} feedId={feedId} />;
}
