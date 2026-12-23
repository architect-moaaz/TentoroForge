"use client";
// A feed: Source → clean-up steps → destination (spec §3.6, §9.2), set out as
// the steps they are, with what will happen counted before anything is written.

import { use, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, CalendarClock, ChevronLeft, FlaskConical, Play, Rocket, Sparkles, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2 } from "@/lib/data-studio";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { Runs } from "@/components/data-studio/Runs";
import { useDebounced } from "@/components/data-studio/ReportBuilder";
import { Badge, btn, Busy, field, MenuItem, More, Notice, Spinner, StudioPage } from "@/components/data-studio/kit";

type Step = Record<string, any> & { kind: string };
type Body = { from: { record: string }; steps: Step[]; to: Record<string, any>; mapping: Record<string, string>; promoted?: boolean; paused?: boolean; on_change?: boolean };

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
  replace: (s) => `Replace ${s.whole === false ? "" : "the value "}“${s.find}” in “${s.column}” with “${s.with ?? ""}”`,
  unpivot: (s) => `Turn ${(s.columns ?? []).join(", ")} into rows of “${s.name ?? "Attribute"}” and “${s.value ?? "Value"}”`,
  group: (s) => `Group by ${(s.by ?? []).join(", ") || "nothing"} and add up ${(s.add ?? []).map((a: any) => `${a.how} of ${a.column ?? "rows"}`).join(", ") || "a count"}`,
  append: (s) => `Add the rows of ${s.dataset}`,
  fill_down: (s) => `Fill ${(s.columns ?? [s.column]).join(", ")} down from the row above`,
  sort: (s) => `Sort by ${(s.by ?? []).map((b: any) => `${b.column ?? b}${b.order === "desc" ? " (largest first)" : ""}`).join(", ")}`,
};

function Stage({ n, title, children, className = "" }: { n: number; title: string; children: React.ReactNode; className?: string }) {
  return (
    <section className={`space-y-3 rounded-2xl border border-ds-line bg-ds-paper p-5 ${className}`}>
      <h2 className="flex items-center gap-2.5 text-[15px] font-semibold text-ds-ink">
        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-ds-act-soft text-xs font-bold text-ds-act">{n}</span>{title}
      </h2>
      {children}
    </section>
  );
}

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
  // Databases and buckets brought in as sources can receive a feed's rows (data owners only; plan 2026-12-22 part 4).
  const { data: sourceItems } = useQuery({ queryKey: ["studio-items", orgId, "source"], queryFn: () => studio2.items(orgId, "source") });
  const receivers = (sourceItems ?? []).filter((x) => ["postgres", "redshift", "s3", "gcs"].includes(x.glance?.source_kind ?? ""));
  const isOwner = !!(overview?.me?.is_data_owner ?? overview?.me?.is_admin);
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
  if (!body) return <StudioPage orgId={orgId} wide><Spinner label="Opening the feed" /></StudioPage>;
  const setTo = (patch: Record<string, any>) => setBody({ ...body, to: { ...body.to, ...patch } });
  const fields: { name: string; label: string; required: boolean }[] = pv?.fields ?? [];
  const need = fields.filter((f) => f.required && !body.mapping[f.name]).length;
  const matched = Object.keys(body.mapping).filter((k) => body.mapping[k]).length;
  const side = body.to.side as string;
  const sideWord = side === "production" ? "Production" : side === "preview" ? "the preview" : "Test";
  const toApp = body.to.kind === "app";

  return (
    <StudioPage orgId={orgId} wide>
      <div className="space-y-3">
        <Link href={`/org/${orgId}/data-studio/feeds`} className="inline-flex items-center gap-1 text-[13px] font-medium text-ds-ink-2 hover:text-ds-ink">
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />Feeds
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <textarea rows={1} aria-label="Feed name" value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") e.preventDefault(); }}
              className="min-w-0 flex-1 resize-none [field-sizing:content] rounded-lg border border-transparent bg-transparent px-1.5 py-0.5 text-[28px] font-semibold tracking-[-0.015em] text-ds-ink hover:border-ds-line focus:border-ds-act focus:bg-ds-paper focus:outline-none" />
            {toApp && body.to.record && (side === "production" ? <Badge tone="bad">Writes to Production</Badge> : <Badge tone="info">Writes to {sideWord}</Badge>)}
            {body.paused && <Badge tone="warn">Paused</Badge>}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={() => save.mutate()} disabled={save.isPending} className={btn(isNew ? "primary" : "secondary")}>
              <Busy on={save.isPending} />{isNew ? "Save feed" : "Save"}
            </button>
            {!isNew && <>
              <button type="button" onClick={() => run.mutate(true)} disabled={run.isPending} className={btn("secondary")}>
                <Busy on={run.isPending && run.variables === true}><FlaskConical className="h-4 w-4" aria-hidden="true" /></Busy>Try it
              </button>
              <button type="button" disabled={run.isPending} className={btn("primary")}
                onClick={() => { if (confirm(`Write these rows into ${dest?.appName ?? "the destination"}${toApp ? ` (${sideWord})` : ""}? You can undo the run afterwards.`)) run.mutate(false); }}>
                <Busy on={run.isPending && run.variables === false}><Play className="h-4 w-4" aria-hidden="true" /></Busy>{toApp ? `Run on ${sideWord}` : "Run"}
              </button>
              <More>{(close) => (<>
                {toApp && side !== "production" && <MenuItem onClick={() => { close(); promote.mutate(); }}><Rocket className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />Move it to Production</MenuItem>}
                <MenuItem onClick={() => { close(); nightly.mutate(); }}><CalendarClock className="h-4 w-4 text-ds-ink-3" aria-hidden="true" />Run it every night</MenuItem>
              </>)}</More>
            </>}
          </div>
        </div>
        {!isNew && <p className="text-[13px] text-ds-ink-2">Try it shows what would happen and writes nothing. Run writes through the app’s own rules, and every run can be undone.</p>}
      </div>
      {[save, run, promote, nightly].map((m, i) => m.isError ? <Notice key={i} tone="bad">{m.error instanceof ApiError ? m.error.message : "That didn’t work."}</Notice> : null)}
      {nightly.data && <Notice tone="good">This feed now runs {nightly.data.words.toLowerCase()}.</Notice>}
      {result && <Notice tone={result.status === "done" ? "good" : "warn"}>{result.message}</Notice>}
      {body.paused && <Notice tone="warn">This feed is paused, so it won’t run on its own.</Notice>}

      <div className="grid gap-4 xl:grid-cols-[1fr_1.4fr_1fr]">
        <Stage n={1} title="Where the rows come from">
          <select aria-label="Where the rows come from" value={body.from.record} onChange={(e) => setBody({ ...body, from: { record: e.target.value }, mapping: {} })} className={field}>
            {(overview?.apps ?? []).map((a) => <optgroup key={a.short_id} label={a.name}>{a.records.map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}</optgroup>)}
          </select>
          {pv && (
            <div className="flex items-center gap-3 rounded-xl bg-ds-wash px-3.5 py-2.5 text-sm">
              <span><b className="tabular-nums text-ds-ink">{pv.rows_in?.toLocaleString()}</b> <span className="text-ds-ink-2">rows in</span></span>
              <ArrowRight className="h-3.5 w-3.5 text-ds-ink-3" aria-hidden="true" />
              <span><b className="tabular-nums text-ds-ink">{pv.rows_out?.toLocaleString()}</b> <span className="text-ds-ink-2">after tidying</span></span>
            </div>
          )}
        </Stage>
        <Stage n={2} title="Tidy them up">
          {!body.steps.length && <p className="text-[13px] text-ds-ink-2">Nothing to tidy yet. Say what you want done below, one thing at a time.</p>}
          <ol className="space-y-1.5">
            {body.steps.map((s, i) => (
              <li key={i} className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-sm transition-colors ${picked === i ? "border-ds-act bg-ds-act-soft/50" : "border-ds-line hover:border-ds-ink-3"}`}>
                <button type="button" aria-expanded={picked === i} onClick={() => setPicked(picked === i ? null : i)} className="min-w-0 flex-1 text-left text-ds-ink">
                  {(STEP_WORDS[s.kind] ?? ((x: Step) => x.kind))(s)}
                  <span className="ml-2 text-xs text-ds-act">{picked === i ? "Hide" : "Before and after"}</span>
                </button>
                <button type="button" aria-label="Remove this step" onClick={() => { setBody({ ...body, steps: body.steps.filter((_, k) => k !== i) }); setPicked(null); }}
                  className="rounded-md p-1 text-ds-ink-3 hover:bg-ds-bad-soft hover:text-ds-bad"><Trash2 className="h-3.5 w-3.5" /></button>
              </li>
            ))}
          </ol>
          <form className="flex items-center gap-2 rounded-xl bg-ds-wash p-1.5 pl-3" onSubmit={(e) => { e.preventDefault(); if (words.trim()) addStep.mutate(); }}>
            <Sparkles className="h-4 w-4 shrink-0 text-ds-act" aria-hidden="true" />
            <label htmlFor="step-words" className="sr-only">Add a step in words</label>
            <input id="step-words" value={words} onChange={(e) => setWords(e.target.value)} placeholder="For example: split the full name, turn the month columns into rows, fill the region down"
              className="h-9 min-w-0 flex-1 bg-transparent text-sm text-ds-ink outline-none placeholder:text-ds-ink-3" />
            <button type="submit" disabled={addStep.isPending || !words.trim()} className={btn("secondary", "sm")}><Busy on={addStep.isPending} />Add</button>
          </form>
          {addStep.data?.ask && <Notice tone="warn">{addStep.data.ask}</Notice>}
          {addStep.isError && <Notice tone="bad">{addStep.error instanceof ApiError ? addStep.error.message : "That step couldn’t be worked out. Try saying it another way."}</Notice>}
        </Stage>
        <Stage n={3} title="Where they go">
          <select aria-label="Where the rows go"
            value={body.to.kind === "dataset" ? "__dataset" : body.to.kind === "outside" ? `__out:${body.to.source}` : body.to.record ?? ""} onChange={(e) => {
              const v = e.target.value;
              setBody({ ...body, mapping: {}, to: v === "__dataset" ? { kind: "dataset", name: `${name} output` }
                : v.startsWith("__out:") ? { kind: "outside", source: v.slice(6), table: body.to.table || "studio_" + name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") }
                : { kind: "app", record: v, side: "test", match_on: "" } });
            }} className={field}>
            <option value="">Pick where</option>
            <option value="__dataset">A new dataset in Data Studio</option>
            {appRecords.map((r) => <option key={r.key} value={r.key}>{r.appName}: {r.name}</option>)}
            {isOwner && receivers.map((x) => <option key={x.id} value={`__out:${x.id}`}>Out to {x.name} (a table there)</option>)}
          </select>
          {body.to.kind === "outside" && <>
            <input aria-label="Table name there" value={body.to.table ?? ""} onChange={(e) => setTo({ table: e.target.value })} className={field} />
            <p className="text-[13px] leading-relaxed text-ds-ink-2">Each run replaces this table with the feed’s rows, so tools that read that database or bucket see Data Studio’s numbers. Data Studio only ever replaces a table it made: if one with this name is already there, the run stops and says so.</p>
          </>}
          {body.to.kind === "dataset" && <input aria-label="Dataset name" value={body.to.name ?? ""} onChange={(e) => setTo({ name: e.target.value })} className={field} />}
          {toApp && body.to.record && <>
            <p className="text-[13px] leading-relaxed text-ds-ink-2">{side === "production"
              ? "This writes real records in Production."
              : "It writes to the app’s Test side first. When that looks right, move it to Production."} The app’s rules and workflows run on every row.</p>
            <label className="block space-y-1.5">
              <span className="block text-[13px] font-medium text-ds-ink-2">A row is the same record when this matches</span>
              <select value={body.to.match_on ?? ""} onChange={(e) => setTo({ match_on: e.target.value })} className={field}>
                <option value="">Pick a field</option>{fields.map((f) => <option key={f.name} value={f.name}>{f.label}</option>)}
              </select>
            </label>
            <label className="flex items-start gap-2 text-[13px] text-ds-ink">
              <input type="checkbox" className="mt-0.5 accent-[var(--ds-bad)]" checked={!!body.to.remove_missing}
                onChange={(e) => { if (!e.target.checked || prompt(`Type “${dest?.name}” to remove records this source no longer has`) === dest?.name) setTo({ remove_missing: e.target.checked }); }} />
              Remove records the source no longer has
            </label>
          </>}
        </Stage>
      </div>

      {picked !== null && pv?.steps?.[picked] && <StepPreview step={pv.steps[picked]} words={(STEP_WORDS[body.steps[picked]?.kind] ?? ((x: Step) => x.kind))(body.steps[picked])} />}
      {pvError && <Notice tone="warn">{pvError instanceof ApiError ? pvError.message : "The preview couldn’t run with these settings."}</Notice>}

      {toApp && fields.length > 0 && (
        <Stage n={4} title={`Match the columns to ${dest?.name ?? "the app"}`}>
          <p className={`text-sm font-medium ${need ? "text-ds-warn" : "text-ds-good"}`}>
            {matched} matched{need ? `. ${need} more ${need === 1 ? "needs" : "need"} you.` : ". Everything required is matched."}
          </p>
          <div className="grid gap-x-6 gap-y-2 md:grid-cols-2">
            {fields.map((f) => (
              <label key={f.name} className="flex items-center gap-2 text-sm">
                <select aria-label={`Column for ${f.label}`} value={body.mapping[f.name] ?? ""} onChange={(e) => {
                  const m = { ...body.mapping }; if (e.target.value) m[f.name] = e.target.value; else delete m[f.name]; setBody({ ...body, mapping: m });
                }} className={`${field} min-w-0 flex-1 py-1.5 ${f.required && !body.mapping[f.name] ? "border-ds-warn bg-ds-warn-soft" : ""}`}>
                  <option value="">{f.required ? "Needs a column" : "Leave it out"}</option>
                  {(pv?.columns ?? []).map((c: string) => <option key={c} value={c}>{c}</option>)}
                </select>
                <ArrowRight className="h-3.5 w-3.5 shrink-0 text-ds-ink-3" aria-hidden="true" />
                <span className="w-44 shrink-0 truncate text-ds-ink">{f.label}{f.required && <span className="text-ds-warn"> *</span>}</span>
              </label>
            ))}
          </div>
        </Stage>
      )}

      {(pv?.plan || pv?.plan_problem) && (
        <Stage n={toApp && fields.length > 0 ? 5 : 4} title="What will happen">
          {isFetching && <span className="text-xs text-ds-ink-3">Counting again…</span>}
          {pv.plan_problem ? <Notice tone="warn">{pv.plan_problem}</Notice> : (
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              {([["new", "new records", "text-ds-good"], ["changed", "changed", "text-ds-act"], ["removed", "removed", "text-ds-ink-2"], ["refused", "set aside", "text-ds-warn"]] as const).map(([k, w, c]) => (
                <div key={k} className="rounded-xl bg-ds-wash p-4">
                  <div className={`text-3xl font-semibold tabular-nums tracking-tight ${(pv.plan[k] ?? 0) ? c : "text-ds-ink-3"}`}>{(pv.plan[k] ?? 0).toLocaleString()}</div>
                  <div className="mt-1 text-[13px] text-ds-ink-2">{w}</div>
                </div>
              ))}
            </div>
          )}
          {(pv.plan?.warnings ?? []).map((w: string) => <p key={w} className="text-[13px] text-ds-ink-2">{w}</p>)}
          {pv.plan?.refused_rows?.length > 0 && (
            <div className="space-y-1.5 rounded-xl bg-ds-warn-soft p-3.5 text-[13px] text-ds-warn">
              <p className="font-medium">Rows set aside for a look:</p>
              <ul className="space-y-1">{pv.plan.refused_rows.slice(0, 5).map((r: any, i: number) => <li key={i}><b>{r.reason}</b> <span className="opacity-80">{JSON.stringify(r.row).slice(0, 140)}</span></li>)}</ul>
            </div>
          )}
          {pv.plan?.changes?.length > 0 && (
            <details className="rounded-xl border border-ds-line bg-ds-paper p-3.5 text-[13px] text-ds-ink-2" data-testid="exact-changes">
              <summary className="cursor-pointer font-medium text-ds-ink">Exactly what would change ({pv.plan.changes.length}{pv.plan.changes_more ? ` of ${pv.plan.changes.length + pv.plan.changes_more}` : ""} shown)</summary>
              <p className="mt-1.5">Nothing is written by looking at this. The app’s own rules and workflows run only when the feed really runs.</p>
              <ul className="mt-2 space-y-2.5">
                {pv.plan.changes.map((c: any, i: number) => (
                  <li key={i}>
                    <b className="text-ds-ink">{c.action === "create" ? "New record" : c.action === "update" ? "Changed record" : "Removed record"}</b>
                    <ul className="mt-0.5 space-y-0.5">
                      {c.fields.map((f: any, j: number) => (
                        <li key={j}>{f.field}: {c.action === "create" ? <span className="text-ds-good">{String(f.after ?? "—")}</span>
                          : c.action === "delete" ? <span className="text-ds-bad">{String(f.before ?? "—")}</span>
                          : <><span className="line-through opacity-70">{String(f.before ?? "—")}</span> → <span className="text-ds-ink">{String(f.after ?? "—")}</span></>}</li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
            </details>
          )}
          {pv.workflows && (pv.workflows.created?.length || pv.workflows.updated?.length) ? (
            <p className="text-[13px] text-ds-ink-2">The app’s workflows that will run: {[...(pv.workflows.created ?? []).map((w: string) => `${w} (for each new record)`), ...(pv.workflows.updated ?? []).map((w: string) => `${w} (for each change)`)].join("; ")}.</p>
          ) : null}
        </Stage>
      )}
      <label className="flex items-start gap-2.5 rounded-xl border border-ds-line bg-ds-paper px-4 py-3 text-[14px] text-ds-ink-2">
        <input type="checkbox" className="mt-1 accent-[var(--ds-act)]" checked={!!body.on_change} onChange={(e) => setBody({ ...body, on_change: e.target.checked })} />
        <span>
          <span className="font-medium text-ds-ink">Run this when the app’s data changes</span>
          <span className="block text-[13px]">After each copy of your apps’ data, this runs if the rows it reads are new or changed. Turning it on writes nothing by itself. Save the feed to keep the choice.</span>
        </span>
      </label>
      {!isNew && <Runs orgId={orgId} itemId={feedId} canUndo />}
    </StudioPage>
  );
}

function StepPreview({ words, step }: { words: string; step: { step: number; before: Record<string, unknown>[]; after: Record<string, unknown>[]; rows_before: number; rows_after: number } }) {
  const table = (title: string, rows: Record<string, unknown>[], tint: string) => (
    <div className="min-w-0 space-y-1.5">
      <p className="text-[13px] font-medium text-ds-ink-2">{title}</p>
      <div className="overflow-x-auto rounded-xl border border-ds-line">
        <table className="w-full text-xs">
          <thead className="bg-ds-wash"><tr>{Object.keys(rows[0] ?? {}).map((k) => <th key={k} scope="col" className="whitespace-nowrap px-2.5 py-1.5 text-left font-semibold text-ds-ink-2">{k}</th>)}</tr></thead>
          <tbody className="divide-y divide-ds-line">{rows.map((r, i) => <tr key={i} className={tint}>{Object.values(r).map((v, j) => <td key={j} className="whitespace-nowrap px-2.5 py-1.5 text-ds-ink">{v === null || v === undefined ? "—" : String(v)}</td>)}</tr>)}</tbody>
        </table>
      </div>
    </div>
  );
  return (
    <section className="ds-rise space-y-3 rounded-2xl border border-ds-act/40 bg-ds-paper p-5">
      <h2 className="text-[15px] font-semibold text-ds-ink">{words}</h2>
      <div className="grid gap-4 xl:grid-cols-2">
        {table(`Before: ${step.rows_before.toLocaleString()} rows`, step.before, "")}
        {table(`After: ${step.rows_after.toLocaleString()} rows`, step.after, "bg-ds-good-soft/50")}
      </div>
    </section>
  );
}

export default function FeedPage({ params }: { params: Promise<{ orgId: string; feedId: string }> }) {
  const { orgId, feedId } = use(params);
  return <Feed orgId={orgId} feedId={feedId} />;
}
