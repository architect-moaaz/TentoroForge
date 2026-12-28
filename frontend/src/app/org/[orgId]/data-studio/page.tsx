"use client";
// Data Studio — Ask: "What do you want to know?" (docs/plans/2026-12-09-data-studio.md §3.1–3.2).
// The answer leads with one sentence worked out from its rows; the chart backs it up.

import { use, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery } from "@tanstack/react-query";
import { BarChart3, ChevronDown, Download, LayoutGrid, Plus, RefreshCw, Sparkles } from "lucide-react";
import { ApiError } from "@/lib/api";
import { ago, download, FORMATS, sayText, studio, studio2, suggestions, type Answer, type Cannot, type Clarify, type ColourRule, namesApart } from "@/lib/data-studio";
import { RequestsWaiting } from "@/components/data-studio/AccessAsk";
import { ItemList } from "@/components/data-studio/ItemList";
import { useOverview, useRefresh } from "@/components/data-studio/StudioHeader";
import { AnswerChart, Insights, Sentence } from "@/components/data-studio/AnswerChart";
import { canExplain, Why } from "@/components/data-studio/Why";
import { Badge, btn, Busy, Empty, Notice, StudioPage } from "@/components/data-studio/kit";

type Reply = Answer | Clarify | Cannot;
type Turn = { question: string; answer: string };

function Ask({ orgId }: { orgId: string }) {
  const { data: overview } = useOverview(orgId);
  const refresh = useRefresh(orgId);
  const [text, setText] = useState("");
  const [history, setHistory] = useState<Turn[]>([]);
  const [asked, setAsked] = useState("");
  const [answers, setAnswers] = useState<Answer[]>([]);
  const [shown, setShown] = useState(0);
  const ask = useMutation({
    mutationFn: ({ q, h }: { q: string; h: Turn[] }) => studio.ask(orgId, q, h),
    onSuccess: (r) => { if (r.kind === "answer") { setAnswers((a) => [r, ...a].slice(0, 8)); setShown(0); } },
  });
  const reply = ask.data as Reply | undefined;
  const ready = (overview?.apps ?? []).some((a) => a.records.some((r) => r.rows));
  const copying = overview?.state === "copying" || refresh.isPending;
  const hints = suggestions(overview);
  const current = answers[shown];

  const go = (q: string, h: Turn[] = []) => {
    if (!q.trim() || ask.isPending) return;
    setAsked(q);
    setHistory(h);
    ask.mutate({ q, h });
  };

  return (
    <StudioPage orgId={orgId}>
      <section className="space-y-5">
        <div className="space-y-2">
          <h1 className="text-[34px] font-semibold leading-[1.1] tracking-[-0.025em] text-ds-ink sm:text-[40px]">What do you want to know?</h1>
          <p className="max-w-xl text-[15px] leading-relaxed text-ds-ink-2">Ask in your own words. I answer from your apps’ data and show you how I worked it out.</p>
        </div>
        <form onSubmit={(e) => { e.preventDefault(); go(text); }}
          className="flex items-center gap-2 rounded-2xl border border-ds-line bg-ds-paper p-2 pl-4 shadow-[0_10px_30px_-18px_rgba(27,42,64,0.35)] focus-within:border-ds-act focus-within:ring-4 focus-within:ring-ds-act/15">
          <Sparkles className="h-5 w-5 shrink-0 text-ds-act" aria-hidden="true" />
          <label htmlFor="studio-ask" className="sr-only">Your question</label>
          <input id="studio-ask" value={text} onChange={(e) => setText(e.target.value)} maxLength={600} autoComplete="off"
            placeholder={hints[0] ? `For example: ${hints[0]}` : "Ask about your data"}
            className="h-12 min-w-0 flex-1 bg-transparent text-[17px] text-ds-ink outline-none placeholder:text-ds-ink-3" />
          <button type="submit" disabled={!text.trim() || ask.isPending || !ready} className={`${btn("primary")} h-11 px-5`}>
            <Busy on={ask.isPending}>Ask</Busy>{ask.isPending && "Asking"}
          </button>
        </form>
        {!ready && (
          <Notice tone="warn" action={overview?.me?.is_admin ? (
            <button type="button" onClick={() => refresh.mutate()} disabled={copying} className={btn("secondary", "sm")}>
              <RefreshCw className={`h-3.5 w-3.5 ${copying ? "animate-spin" : ""}`} aria-hidden="true" />{copying ? "Copying…" : "Copy my apps’ data"}
            </button>) : undefined}>
            {copying ? "Copying your apps’ data now. Questions open up as soon as it’s done." : overview?.me?.is_admin
              ? "Your apps’ data hasn’t been copied into Data Studio yet. It takes a moment."
              : "Your organisation’s data hasn’t been copied into Data Studio yet. Ask an owner or admin to press Refresh data."}
          </Notice>
        )}
        {ready && hints.length > 0 && !ask.isPending && (
          <div className="flex flex-wrap items-center gap-2">
            <span className="mr-1 text-[13px] text-ds-ink-3">Try</span>
            {hints.map((h) => (
              <button key={h} type="button" onClick={() => { setText(h); go(h); }}
                className="rounded-full border border-ds-line bg-ds-paper px-3.5 py-1.5 text-[13px] text-ds-ink-2 transition-colors hover:border-ds-act hover:text-ds-ink">
                {h}
              </button>
            ))}
          </div>
        )}
      </section>

      {ask.isPending && (
        <article aria-busy="true" className="space-y-4 rounded-2xl border border-ds-line bg-ds-paper p-7">
          <p className="text-[15px] text-ds-ink-2">{asked}</p>
          <div className="h-7 w-2/3 animate-pulse rounded-md bg-ds-wash" />
          <div className="space-y-2.5 pt-2">{[88, 64, 40].map((w) => <div key={w} style={{ width: `${w}%` }} className="h-6 animate-pulse rounded-md bg-ds-wash" />)}</div>
        </article>
      )}
      {ask.isError && <Notice tone="bad">{ask.error instanceof ApiError ? ask.error.message : "That question could not be answered. Try asking it another way."}</Notice>}

      {reply?.kind === "clarify" && !ask.isPending && (
        <article className="ds-rise space-y-4 rounded-2xl border border-ds-line bg-ds-paper p-7">
          <p className="text-[15px] text-ds-ink-2">{reply.question}</p>
          <p className="text-xl font-semibold text-ds-ink">{reply.clarify.question}</p>
          <div className="flex flex-wrap gap-2">
            {reply.clarify.choices.map((c) => (
              <button key={c} type="button" onClick={() => go(reply.question, [...history, { question: reply.clarify.question, answer: c }])}
                className={btn("secondary")}>{c}</button>
            ))}
          </div>
        </article>
      )}
      {reply?.kind === "cannot" && !ask.isPending && (
        <article className="ds-rise space-y-2 rounded-2xl border border-ds-line bg-ds-paper p-7">
          <p className="text-[15px] text-ds-ink-2">{reply.question}</p>
          <p className="text-lg text-ds-ink">{reply.cannot}</p>
        </article>
      )}

      {current && !ask.isPending && (
        <AnswerCard key={`${shown}-${answers.length}`} orgId={orgId} answer={current} canCreate={!!overview?.me?.can_create} />
      )}

      {answers.length > 1 && !ask.isPending && (
        <section className="space-y-2">
          <h2 className="text-sm font-semibold text-ds-ink-2">Earlier</h2>
          <ul className="divide-y divide-ds-line overflow-hidden rounded-xl border border-ds-line bg-ds-paper">
            {answers.map((a, k) => k === shown ? null : (
              <li key={k}>
                <button type="button" onClick={() => setShown(k)} className="flex w-full flex-col gap-0.5 px-4 py-3 text-left hover:bg-ds-wash">
                  <span className="text-[13px] text-ds-ink-2">{a.question}</span>
                  <span className="text-sm font-medium text-ds-ink">{sayText(a)}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {!answers.length && !ask.isPending && (
        <div className="space-y-10 pt-2">
          <RequestsWaiting orgId={orgId} />
          <Shelf title="Boards" href={`/org/${orgId}/data-studio/boards`}>
            <ItemList orgId={orgId} kind="board" limit={3} hrefOf={(i) => `/org/${orgId}/data-studio/boards/${i.id}`}
              empty={<Empty icon={<LayoutGrid className="h-5 w-5" />} title="No boards yet"
                body="A board keeps the numbers you check often on one page. Ask a question, then add the answer to a board." />} />
          </Shelf>
          <Shelf title="Reports" href={`/org/${orgId}/data-studio/reports`}>
            <ItemList orgId={orgId} kind="report" limit={3} hrefOf={(i) => `/org/${orgId}/data-studio/reports/${i.id}`}
              empty={<Empty icon={<BarChart3 className="h-5 w-5" />} title="No reports yet"
                body="Ask a question above and press Save as report to keep the answer up to date." />} />
          </Shelf>
        </div>
      )}
    </StudioPage>
  );
}

function Shelf({ title, href, children }: { title: string; href: string; children: React.ReactNode }) {
  return (
    <section className="space-y-3">
      <div className="flex items-baseline justify-between">
        <h2 className="text-lg font-semibold text-ds-ink">{title}</h2>
        <Link href={href} className="text-sm font-medium text-ds-act hover:underline">See all {title.toLowerCase()}</Link>
      </div>
      {children}
    </section>
  );
}

function AnswerCard({ orgId, answer, canCreate }: { orgId: string; answer: Answer; canCreate: boolean }) {
  return (
    <article className="ds-rise overflow-hidden rounded-2xl border border-ds-line bg-ds-paper">
      <div className="space-y-6 p-7">
        <div className="space-y-2">
          <p className="text-[15px] text-ds-ink-2">{answer.question}</p>
          <Sentence answer={answer} />
        </div>
        <AnswerChart chart={answer.chart} columns={answer.columns} rows={answer.rows} rules={(answer.query as { rules?: ColourRule[] }).rules}
          analysis={answer.analysis} trend={!!(answer.query as { analyse?: { trend?: boolean } }).analyse?.trend} map={answer.map} matrix={answer.matrix} visual={answer.visual} />
        <Insights analysis={answer.analysis} />
        {canExplain(answer.query) && <Why key={JSON.stringify(answer.query)} orgId={orgId} query={answer.query} />}
      </div>
      <div className="space-y-4 border-t border-ds-line bg-ds-wash/50 px-7 py-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2 text-[13px] text-ds-ink-2">
            {answer.source === "production" ? <Badge tone="good">Live data</Badge> : <Badge tone="warn" title="This app isn’t published yet, so these are its preview rows.">Preview data</Badge>}
            {answer.synced_at ? <span>copied {ago(answer.synced_at)}</span> : null}
          </div>
          <AnswerActions orgId={orgId} answer={answer} canCreate={canCreate} />
        </div>
        <details className="group text-sm">
          <summary className="inline-flex cursor-pointer list-none items-center gap-1 font-medium text-ds-ink-2 hover:text-ds-ink">
            How I got this<ChevronDown className="h-4 w-4 transition-transform group-open:rotate-180" aria-hidden="true" />
          </summary>
          <p className="mt-2 max-w-2xl leading-relaxed text-ds-ink-2">{answer.how}</p>
          <Link href={`/org/${orgId}/data-studio/data`} className="mt-1 inline-block text-[13px] font-medium text-ds-act hover:underline">See the rows in Your data</Link>
        </details>
        {answer.keep_as_term && <KeepAsTerm orgId={orgId} term={answer.keep_as_term} />}
      </div>
    </article>
  );
}

function KeepAsTerm({ orgId, term }: { orgId: string; term: NonNullable<Answer["keep_as_term"]> }) {
  const [name, setName] = useState(term.name);
  const keep = useMutation({
    mutationFn: () => studio2.create(orgId, { kind: "term", name: name.trim(), body: { definition: term.definition, record: term.record, where: term.where, measure: term.measure } }),
  });
  if (keep.isSuccess) {
    // a term a data owner writes is agreed at once; anyone else's waits for a data owner to agree it (terms.new_body)
    const waiting = (keep.data.body as { status?: string } | undefined)?.status === "proposed";
    return <p className="text-[13px] text-ds-ink-2">{waiting
      ? <>Kept as a proposal. “{keep.data.name}” will mean this everywhere once a data owner agrees it. </>
      : <>Kept. “{keep.data.name}” now means this everywhere. </>}<Link href={`/org/${orgId}/data-studio/terms`} className="font-medium text-ds-act hover:underline">See your terms</Link></p>;
  }
  return (
    <div className="space-y-2 rounded-xl border border-ds-line bg-ds-paper p-3.5 text-[13px] text-ds-ink-2">
      <p>Keep what you chose as a term, so “<b className="font-semibold text-ds-ink">{name || term.name}</b>” means this the next time anyone asks: <i>{term.definition}</i></p>
      <div className="flex flex-wrap items-center gap-2">
        <label className="sr-only" htmlFor="keep-term-name">Name of the term</label>
        <input id="keep-term-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} className="h-9 min-w-0 flex-1 rounded-lg border border-ds-line bg-ds-paper px-3 text-[14px] text-ds-ink outline-none focus:border-ds-act" />
        <button type="button" className={btn("secondary", "sm")} disabled={!name.trim() || keep.isPending} onClick={() => keep.mutate()}><Busy on={keep.isPending} />Keep as a term</button>
      </div>
      {keep.isError && <Notice tone="bad">{keep.error instanceof ApiError ? keep.error.message : "That could not be kept."}</Notice>}
    </div>
  );
}

function AnswerActions({ orgId, answer, canCreate }: { orgId: string; answer: Answer; canCreate: boolean }) {
  const router = useRouter();
  const [panel, setPanel] = useState<"board" | "export" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const { data: boards } = useQuery({ queryKey: ["studio-items", orgId, "board"], queryFn: () => studio2.items(orgId, "board"), enabled: panel === "board" });
  const tile = () => ({ id: `t${Date.now().toString(36)}`, kind: "report", title: answer.question, query: answer.query, w: 2, h: 1 });
  const add = useMutation({
    mutationFn: async (boardId: string | null) => {
      if (!boardId) return studio2.create(orgId, { kind: "board", name: answer.question.slice(0, 80), body: { tiles: [tile()] } });
      const b = await studio2.item(orgId, boardId);
      return studio2.save(orgId, boardId, { body: { ...b.body, tiles: [...((b.body.tiles as unknown[]) ?? []), tile()] } });
    },
    onSuccess: (b) => router.push(`/org/${orgId}/data-studio/boards/${b.id}`),
  });
  const q = typeof window !== "undefined" ? btoa(unescape(encodeURIComponent(JSON.stringify(answer.query)))) : "";
  const mine = (boards ?? []).filter((b) => b.level !== "viewer");
  const boardName = namesApart(mine);
  return (
    <div className="flex flex-wrap items-center justify-end gap-2">
      <button type="button" aria-expanded={panel === "export"} className={btn("quiet", "sm")} onClick={() => setPanel(panel === "export" ? null : "export")}>
        <Download className="h-3.5 w-3.5" aria-hidden="true" />Export
      </button>
      {canCreate && (
        <button type="button" aria-expanded={panel === "board"} className={btn("secondary", "sm")} onClick={() => setPanel(panel === "board" ? null : "board")}>
          <LayoutGrid className="h-3.5 w-3.5" aria-hidden="true" />Add to a board
        </button>
      )}
      {canCreate && (
        <Link className={btn("primary", "sm")} href={`/org/${orgId}/data-studio/reports/new?q=${encodeURIComponent(q)}&name=${encodeURIComponent(answer.question)}`}>
          Save as report
        </Link>
      )}
      {panel === "board" && (
        <div className="ds-rise flex w-full flex-wrap items-center justify-end gap-2 pt-1">
          <span className="text-[13px] text-ds-ink-2">Add it to</span>
          {mine.map((b) => (
            <button key={b.id} type="button" disabled={add.isPending} onClick={() => add.mutate(b.id)}
              className="rounded-full border border-ds-line bg-ds-paper px-3 py-1 text-[13px] text-ds-ink hover:border-ds-act">{boardName(b)}</button>
          ))}
          <button type="button" disabled={add.isPending} onClick={() => add.mutate(null)} className="inline-flex items-center gap-1 rounded-full bg-ds-act-soft px-3 py-1 text-[13px] font-medium text-ds-act">
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />A new board
          </button>
        </div>
      )}
      {panel === "export" && (
        <div className="ds-rise flex w-full flex-wrap items-center justify-end gap-2 pt-1">
          <span className="text-[13px] text-ds-ink-2">Download as</span>
          {FORMATS.map((f) => (
            <button key={f.id} type="button" title={f.about} disabled={!!busy}
              className="inline-flex items-center gap-1.5 rounded-full border border-ds-line bg-ds-paper px-3 py-1 text-[13px] text-ds-ink hover:border-ds-act disabled:opacity-60"
              onClick={() => {
                setBusy(f.id); setError(null);
                download(`/api/orgs/${orgId}/studio/export`, { query: answer.query, format: f.id, title: answer.question.slice(0, 100) }, `answer.${f.id}`)
                  .catch((e) => setError((e as Error).message)).finally(() => setBusy(null));
              }}>
              <Busy on={busy === f.id} />{f.name}
            </button>
          ))}
        </div>
      )}
      {(error || add.isError) && <p className="w-full text-right text-sm text-ds-bad">{error ?? (add.error instanceof ApiError ? add.error.message : "Could not add it.")}</p>}
    </div>
  );
}

export default function DataStudioHome({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Ask orgId={orgId} />;
}
