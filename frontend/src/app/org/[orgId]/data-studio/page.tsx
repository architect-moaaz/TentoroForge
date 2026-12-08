"use client";
// Data Studio — Home: "What do you want to know?" (docs/plans/2026-12-09-data-studio.md §3.1–3.2).

import { use, useState } from "react";
import Link from "next/link";
import { useMutation } from "@tanstack/react-query";
import { ArrowRight, Loader2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { freshness, studio, suggestions, type Answer, type Cannot, type Clarify } from "@/lib/data-studio";
import { StudioHeader, useOverview } from "@/components/data-studio/StudioHeader";
import { AnswerChart } from "@/components/data-studio/AnswerChart";

type Reply = Answer | Clarify | Cannot;

function Home({ orgId }: { orgId: string }) {
  const { data: overview } = useOverview(orgId);
  const [text, setText] = useState("");
  const [history, setHistory] = useState<{ question: string; answer: string }[]>([]);
  const [asked, setAsked] = useState("");
  const ask = useMutation({
    mutationFn: ({ q, h }: { q: string; h: { question: string; answer: string }[] }) => studio.ask(orgId, q, h),
  });
  const reply = ask.data as Reply | undefined;
  const ready = (overview?.apps ?? []).some((a) => a.records.some((r) => r.rows));
  const hints = suggestions(overview);

  const go = (q: string, h: { question: string; answer: string }[] = []) => {
    if (!q.trim() || ask.isPending) return;
    setAsked(q);
    setHistory(h);
    ask.mutate({ q, h });
  };

  return (
    <div className="flex min-h-full flex-col">
      <StudioHeader orgId={orgId} />
      <div className="mx-auto w-full max-w-4xl flex-1 space-y-8 px-6 py-10">
        <section className="space-y-4">
          <h1 className="text-4xl font-semibold tracking-tight text-slate-900 dark:text-white">What do you want to know?</h1>
          <p className="text-slate-600 dark:text-slate-400">
            Ask in your own words. I’ll answer from your apps’ data and show how I got it.
          </p>
          <form className="flex flex-wrap gap-2 rounded-xl border border-slate-300 bg-white p-2 shadow-sm dark:border-slate-700 dark:bg-slate-900"
            onSubmit={(e) => { e.preventDefault(); go(text); }}>
            <label htmlFor="studio-ask" className="sr-only">Your question</label>
            <input id="studio-ask" value={text} onChange={(e) => setText(e.target.value)} maxLength={600}
              placeholder={hints[0] ? `e.g. ${hints[0]}` : "Ask about your data"}
              className="min-w-0 flex-1 bg-transparent px-3 py-2.5 text-base text-slate-900 outline-none placeholder:text-slate-400 dark:text-white" />
            <button type="submit" disabled={!text.trim() || ask.isPending || !ready}
              className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50">
              {ask.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowRight className="h-4 w-4" />}Ask
            </button>
          </form>
          {!ready && (
            <p className="rounded-lg bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200">
              Your apps’ data hasn’t been copied yet. Press <b>Refresh data</b> above — it takes a moment.
            </p>
          )}
          {ready && hints.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {hints.map((h) => (
                <button key={h} type="button" onClick={() => { setText(h); go(h); }}
                  className="rounded-full border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-700 hover:border-blue-500 hover:text-blue-800 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300">
                  {h}
                </button>
              ))}
            </div>
          )}
        </section>

        {ask.isPending && (
          <div className="flex items-center gap-3 text-sm text-slate-500"><Loader2 className="h-4 w-4 animate-spin" />Working out “{asked}”…</div>
        )}
        {ask.isError && (
          <p className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-800 dark:bg-red-950 dark:text-red-200">
            {ask.error instanceof ApiError ? ask.error.message : "Something went wrong asking that."}
          </p>
        )}

        {reply?.kind === "clarify" && !ask.isPending && (
          <section className="space-y-3 rounded-xl border border-amber-200 bg-amber-50 p-5 dark:border-amber-900 dark:bg-amber-950">
            <p className="text-sm text-slate-900 dark:text-amber-100"><b>One thing to check.</b> {reply.clarify.question}</p>
            <div className="flex flex-wrap gap-2">
              {reply.clarify.choices.map((c) => (
                <button key={c} type="button" onClick={() => go(reply.question, [...history, { question: reply.clarify.question, answer: c }])}
                  className="rounded-lg border border-amber-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:border-amber-500 dark:bg-slate-900 dark:text-slate-100">
                  {c}
                </button>
              ))}
            </div>
          </section>
        )}

        {reply?.kind === "cannot" && !ask.isPending && (
          <p className="rounded-lg bg-slate-100 px-4 py-3 text-sm text-slate-700 dark:bg-slate-800 dark:text-slate-300">{reply.cannot}</p>
        )}

        {reply?.kind === "answer" && !ask.isPending && (
          <section className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_300px]">
            <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-6 dark:border-slate-800 dark:bg-slate-900">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="text-lg font-semibold text-slate-900 dark:text-white">{reply.question}</h2>
                <span className="text-xs text-slate-500">{freshness(reply)}</span>
              </div>
              <AnswerChart chart={reply.chart} columns={reply.columns} rows={reply.rows} />
            </div>
            <aside className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-5 text-sm dark:border-slate-800 dark:bg-slate-900">
              <h3 className="font-semibold text-slate-900 dark:text-white">How I got this</h3>
              <p className="leading-relaxed text-slate-700 dark:text-slate-300">{reply.how}</p>
              {reply.source === "preview" && (
                <p className="text-xs text-amber-800 dark:text-amber-300">This app isn’t published yet, so these are its preview (demo) rows.</p>
              )}
              <Link href={`/org/${orgId}/data-studio/data`} className="inline-block text-blue-700 hover:underline dark:text-blue-300">See the rows in Your data</Link>
            </aside>
          </section>
        )}
      </div>
    </div>
  );
}

export default function DataStudioHome({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Home orgId={orgId} />;
}
