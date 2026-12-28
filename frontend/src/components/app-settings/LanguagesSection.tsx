"use client";

/**
 * Languages: which languages the app is shown in, and every word it shows in each.
 *
 * - The language the app is written in, and the others a person can switch to
 *   (each marked when it reads right to left).
 * - Every word the app shows — its pages, menu, sign-in screen and choices —
 *   with its translation into one language: typed here, filled by the AI for
 *   the words that have none, or read back from a spreadsheet. A word a page
 *   translates itself is shown read-only: the page's own wins, and it is
 *   changed where the page is written (ask Smith).
 *
 * Every change is a version of the app's Blueprint. The preview shows it at
 * once; the live app with its next publish. The AI never replaces a word that
 * already has a translation.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Languages, Plus, Search, Sparkles, Upload, X } from "lucide-react";

import { api, authFetch } from "@/lib/api";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:6500";

export type LanguageRow = { tag: string; dir: "ltr" | "rtl" };
export type TranslationJob = {
  state: "running" | "done" | "failed"; languages: string[]; words: number;
  counts: Record<string, number>; said: string; problem?: string; started: number; ended?: number;
};
export type LanguagesView = {
  primary: LanguageRow; languages: LanguageRow[]; max: number;
  words: { total: number; missing: Record<string, number> };
  problem: string; job: TranslationJob | null;
};
/** `page`: the page's own translation; `shared`: other places show the word as it is, so it is still edited here. */
export type WordRow = { source: string; where: string[]; text: string; page: string; shared?: boolean; gone?: boolean };
export type WordsView = { tag: string; primary: string; rows: WordRow[]; total: number; missing: number };

export const languagesKey = (projectId: string) => ["app-languages", projectId];
export const wordsKey = (projectId: string, tag: string) => ["app-languages-words", projectId, tag];

/** Languages offered in the pickers; any other BCP-47 tag can be typed. */
export const COMMON_LANGUAGES = [
  "en", "ar", "fr", "es", "de", "it", "pt", "pt-BR", "nl", "sv", "nb", "da", "fi", "pl", "cs", "ro", "hu", "el",
  "tr", "ru", "uk", "he", "fa", "ur", "hi", "bn", "ta", "te", "mr", "gu", "pa", "ml", "th", "vi", "id", "ms",
  "fil", "zh-Hans", "zh-Hant", "ja", "ko", "sw", "am",
];
const RTL = new Set(["ar", "fa", "he", "ur", "ps", "yi", "dv", "ku", "sd", "ug", "ckb"]);
/** Rows drawn at once; the rest after "Show more". */
const PAGE = 200;

const input = "block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100";
const button = "inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-50 dark:hover:bg-slate-800";
const primaryButton = "inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-slate-900";

const base = (tag: string) => tag.replace("_", "-").split("-")[0].toLowerCase();

/** A language's name in English, then its own ("Arabic · العربية"); the tag when the browser cannot say. */
export function languageName(tag: string): string {
  try {
    const en = new Intl.DisplayNames(["en"], { type: "language" }).of(tag);
    const own = new Intl.DisplayNames([tag], { type: "language" }).of(tag);
    if (en && own && own !== en) return `${en} · ${own}`;
    if (en) return en;
  } catch { /* an unknown tag */ }
  return tag;
}

function errorText(err: unknown): string {
  const detail = (err as { detail?: unknown; message?: unknown } | null)?.detail ?? (err as { message?: unknown } | null)?.message;
  return typeof detail === "string" && detail ? detail : "That did not work. Try again.";
}

function Direction({ tag, dir }: { tag: string; dir?: "ltr" | "rtl" }) {
  const rtl = dir ? dir === "rtl" : RTL.has(base(tag));
  return rtl ? (
    <span className="rounded bg-sky-100 px-1.5 py-0.5 text-[11px] font-medium text-sky-800 dark:bg-sky-950 dark:text-sky-300">
      right to left
    </span>
  ) : null;
}

function LanguagePicker({ label, exclude, onPick }: { label: string; exclude: string[]; onPick: (tag: string) => void }) {
  const [typed, setTyped] = useState("");
  const offered = COMMON_LANGUAGES.filter((t) => !exclude.some((x) => base(x) === base(t)));
  return (
    <div className="flex flex-wrap items-center gap-2">
      <select aria-label={label} className={input + " w-auto"} value=""
        onChange={(e) => { if (e.target.value) onPick(e.target.value); }}>
        <option value="">{label}…</option>
        {offered.map((t) => <option key={t} value={t}>{languageName(t)} ({t})</option>)}
      </select>
      <form className="flex items-center gap-1" onSubmit={(e) => { e.preventDefault(); if (typed.trim()) { onPick(typed.trim()); setTyped(""); } }}>
        <input aria-label="Language tag" placeholder="or a tag, like pt-BR" className={input + " w-40"} value={typed}
          onChange={(e) => setTyped(e.target.value)} />
        <button type="submit" className={button} disabled={!typed.trim()}><Plus className="h-4 w-4" /> Add</button>
      </form>
    </div>
  );
}

function ChooseLanguages({ projectId, view }: { projectId: string; view: LanguagesView }) {
  const qc = useQueryClient();
  const [primary, setPrimary] = useState(view.primary.tag);
  const [others, setOthers] = useState<string[]>(view.languages.map((l) => l.tag));
  useEffect(() => {
    setPrimary(view.primary.tag);
    setOthers(view.languages.map((l) => l.tag));
  }, [view.primary.tag, view.languages]);
  const dirOf = (tag: string) => [view.primary, ...view.languages].find((l) => l.tag === tag)?.dir;
  const dirty = primary !== view.primary.tag || others.join("|") !== view.languages.map((l) => l.tag).join("|");
  const save = useMutation({
    mutationFn: () => api.put<LanguagesView & { said: string }>(`/api/projects/${projectId}/languages`, { primary, others }),
    onSuccess: (out) => {
      qc.setQueryData(languagesKey(projectId), out);
      void qc.invalidateQueries({ queryKey: ["app-languages-words", projectId] });
    },
  });
  const removed = view.languages.filter((l) => !others.includes(l.tag) && (view.words.total - (view.words.missing[l.tag] ?? 0)) > 0);
  return (
    <div className="space-y-4 rounded-lg border p-4">
      <div className="space-y-1.5">
        <h4 className="text-sm font-medium">Written in</h4>
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm">{languageName(primary)} <span className="text-slate-500">({primary})</span></span>
          <Direction tag={primary} dir={dirOf(primary)} />
        </div>
        <LanguagePicker label="Change the language it is written in" exclude={[primary]}
          onPick={(t) => { setPrimary(t); setOthers((o) => o.filter((x) => base(x) !== base(t))); }} />
        <p className="text-xs text-slate-500">
          The words of the app&rsquo;s pages are in this language. Changing it does not rewrite them: ask Smith to.
        </p>
      </div>
      <div className="space-y-1.5">
        <h4 className="text-sm font-medium">Can also be shown in</h4>
        {others.length === 0 && <p className="text-sm text-slate-500">No other language: the app has no language switch.</p>}
        <ul className="flex flex-wrap gap-2">
          {others.map((t) => (
            <li key={t} className="flex items-center gap-1.5 rounded-md border px-2 py-1 text-sm">
              {languageName(t)} <span className="text-slate-500">({t})</span>
              <Direction tag={t} dir={dirOf(t)} />
              <button aria-label={`Remove ${t}`} className="rounded p-0.5 hover:bg-slate-100 dark:hover:bg-slate-800"
                onClick={() => setOthers((o) => o.filter((x) => x !== t))}><X className="h-3.5 w-3.5" /></button>
            </li>
          ))}
        </ul>
        {others.length < view.max && (
          <LanguagePicker label="Add a language" exclude={[primary, ...others]}
            onPick={(t) => setOthers((o) => (o.some((x) => base(x) === base(t)) ? o : [...o, t]))} />
        )}
      </div>
      {removed.length > 0 && (
        <p className="text-xs text-amber-700 dark:text-amber-300">
          Removing {removed.map((l) => l.tag).join(", ")} hides it from the app&rsquo;s switch. Its translations are kept,
          and come back if you add it again.
        </p>
      )}
      {save.error && <p role="alert" className="text-sm text-red-700 dark:text-red-300">{errorText(save.error)}</p>}
      <div className="flex items-center gap-2">
        <button className={primaryButton} disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? "Saving…" : "Save languages"}
        </button>
        {dirty && (
          <button className={button} disabled={save.isPending}
            onClick={() => { setPrimary(view.primary.tag); setOthers(view.languages.map((l) => l.tag)); }}>Undo</button>
        )}
        {!dirty && save.data?.said && <span className="text-sm text-slate-500">{save.data.said}</span>}
      </div>
    </div>
  );
}

async function downloadSheet(projectId: string): Promise<void> {
  const res = await authFetch(`${API_BASE}/api/projects/${projectId}/languages/sheet`);
  if (!res.ok) throw new Error(`The spreadsheet could not be made (${res.status}).`);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? "words.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Translator({ projectId, view, tag }: { projectId: string; view: LanguagesView; tag: string }) {
  const qc = useQueryClient();
  const [asking, setAsking] = useState(false);
  const job = view.job;
  const running = job?.state === "running";
  const missing = view.words.missing[tag] ?? 0;
  const start = useMutation({
    mutationFn: () => api.post<{ job: TranslationJob }>(`/api/projects/${projectId}/languages/translate`, { language: tag }),
    onSuccess: (out) => {
      setAsking(false);
      qc.setQueryData<LanguagesView>(languagesKey(projectId), (v) => (v ? { ...v, job: out.job } : v));
    },
  });
  return (
    <div className="space-y-2">
      {!asking && (
        <button className={button} disabled={running || missing === 0} onClick={() => setAsking(true)}>
          <Sparkles className="h-4 w-4" />
          {missing === 0 ? "Every word has a translation" : `Translate ${missing} missing word${missing === 1 ? "" : "s"} with AI`}
        </button>
      )}
      {asking && (
        <div className="space-y-2 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm dark:border-amber-800 dark:bg-amber-950/40">
          <p>
            The AI will translate the {missing} word{missing === 1 ? "" : "s"} that have no {tag} translation yet, with the
            app&rsquo;s name and purpose as context. Words that already have one are not sent and not changed. This
            uses your organisation&rsquo;s AI credit. You can change every word afterwards.
          </p>
          <div className="flex gap-2">
            <button className={primaryButton} disabled={start.isPending} onClick={() => start.mutate()}>
              {start.isPending ? "Starting…" : "Translate"}
            </button>
            <button className={button} onClick={() => setAsking(false)}>Cancel</button>
          </div>
        </div>
      )}
      {start.error && <p role="alert" className="text-sm text-red-700 dark:text-red-300">{errorText(start.error)}</p>}
      {running && (
        <p role="status" className="text-sm text-slate-600 dark:text-slate-300">
          Translating {job.words} word{job.words === 1 ? "" : "s"} into {job.languages.join(", ")}… You can leave this page.
        </p>
      )}
      {job && !running && job.said && (
        <p role="status" className={"text-sm " + (job.state === "failed" ? "text-red-700 dark:text-red-300" : "text-slate-600 dark:text-slate-300")}>
          {job.said}
        </p>
      )}
    </div>
  );
}

function WordsTable({ projectId, view, tag }: { projectId: string; view: LanguagesView; tag: string }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: wordsKey(projectId, tag),
    queryFn: () => api.get<WordsView>(`/api/projects/${projectId}/languages/${encodeURIComponent(tag)}/words`),
  });
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [query, setQuery] = useState("");
  const [onlyMissing, setOnlyMissing] = useState(false);
  const [shown, setShown] = useState(PAGE);
  useEffect(() => { setEdits({}); setShown(PAGE); }, [tag]);
  const rtl = (view.languages.find((l) => l.tag === tag)?.dir ?? (RTL.has(base(tag)) ? "rtl" : "ltr")) === "rtl";

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (data?.rows ?? []).filter((r) => {
      if (onlyMissing && (r.text || (r.page && !r.shared) || r.gone)) return false;
      if (!q) return true;
      return r.source.toLowerCase().includes(q) || r.text.toLowerCase().includes(q) || r.page.toLowerCase().includes(q);
    });
  }, [data, query, onlyMissing]);
  const changed = Object.keys(edits).filter((k) => (data?.rows.find((r) => r.source === k)?.text ?? "") !== edits[k].trim());

  const save = useMutation({
    mutationFn: () => api.patch<{ said: string; skipped?: number }>(`/api/projects/${projectId}/languages/${encodeURIComponent(tag)}/words`,
      { changes: Object.fromEntries(changed.map((k) => [k, edits[k].trim()])) }),
    onSuccess: () => {
      setEdits({});
      void qc.invalidateQueries({ queryKey: wordsKey(projectId, tag) });
      void qc.invalidateQueries({ queryKey: languagesKey(projectId) });
    },
  });

  if (isLoading) return <p className="text-sm text-slate-500">Reading the app&rsquo;s words…</p>;
  if (error || !data) return <p className="text-sm text-red-700 dark:text-red-300">{errorText(error) || "Could not read the app's words."}</p>;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <label className="relative flex-1">
          <Search className="pointer-events-none absolute left-2 top-2 h-4 w-4 text-slate-400" />
          <input aria-label="Search words" placeholder="Search words" className={input + " pl-8"} value={query}
            onChange={(e) => { setQuery(e.target.value); setShown(PAGE); }} />
        </label>
        <label className="flex items-center gap-1.5 text-sm">
          <input type="checkbox" checked={onlyMissing} onChange={(e) => { setOnlyMissing(e.target.checked); setShown(PAGE); }} />
          Missing only
        </label>
        <span className="text-sm text-slate-500">
          {data.missing === 0 ? `All ${data.total} words translated` : `${data.missing} of ${data.total} missing`}
        </span>
      </div>
      <div className="overflow-hidden rounded-lg border">
        <table className="w-full table-fixed text-sm">
          <thead className="bg-slate-50 text-left text-xs text-slate-500 dark:bg-slate-900">
            <tr>
              <th className="w-1/2 px-3 py-2 font-medium">{languageName(data.primary)}</th>
              <th className="w-1/2 px-3 py-2 font-medium">{languageName(tag)}</th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, shown).map((r) => {
              const value = edits[r.source] ?? r.text;
              const pageOwns = !!r.page && !r.shared;
              const missing = !value.trim() && !pageOwns;
              return (
                <tr key={r.source} className="border-t align-top">
                  <td className="px-3 py-2">
                    <div className="break-words">{r.source}</div>
                    <div className="text-xs text-slate-500">
                      {r.gone ? "No longer shown in the app" : r.where.join(" · ")}
                    </div>
                  </td>
                  <td className="px-3 py-2">
                    {pageOwns ? (
                      <>
                        <div dir={rtl ? "rtl" : "ltr"} lang={tag} aria-label={`${tag} for ${r.source}`}
                          className="break-words rounded-md bg-slate-50 px-2 py-1.5 dark:bg-slate-900">{r.page}</div>
                        <div className="mt-0.5 text-xs text-slate-500">
                          The page translates this itself. To change it, ask Smith to edit the page.
                        </div>
                      </>
                    ) : (
                      <textarea aria-label={`${tag} for ${r.source}`} rows={1} dir={rtl ? "rtl" : "ltr"} lang={tag}
                        className={input + " min-h-[2rem] resize-y " + (missing ? "border-amber-400 dark:border-amber-700" : "")}
                        placeholder="Not translated" value={value}
                        onChange={(e) => setEdits((m) => ({ ...m, [r.source]: e.target.value }))} />
                    )}
                    {r.shared && (
                      <div className="mt-0.5 text-xs text-slate-500">
                        Some pages translate this themselves (&ldquo;{r.page}&rdquo;). This translation is shown where it appears
                        as it is.
                      </div>
                    )}
                  </td>
                </tr>
              );
            })}
            {rows.length === 0 && (
              <tr><td colSpan={2} className="px-3 py-6 text-center text-slate-500">
                {onlyMissing && !query ? "Every word has a translation." : "No word matches."}
              </td></tr>
            )}
          </tbody>
        </table>
      </div>
      {rows.length > shown && (
        <button className={button} onClick={() => setShown((n) => n + PAGE)}>
          Show more ({rows.length - shown} left)
        </button>
      )}
      <div className="sticky bottom-0 flex items-center gap-2 bg-white/90 py-2 backdrop-blur dark:bg-slate-950/90">
        <button className={primaryButton} disabled={changed.length === 0 || save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? "Saving…" : changed.length ? `Save ${changed.length} change${changed.length === 1 ? "" : "s"}` : "Saved"}
        </button>
        {changed.length > 0 && <button className={button} onClick={() => setEdits({})}>Undo</button>}
        {changed.length === 0 && save.data?.said && <span role="status" className="text-sm text-slate-500">{save.data.said}</span>}
        {save.error && <span role="alert" className="text-sm text-red-700 dark:text-red-300">{errorText(save.error)}</span>}
      </div>
    </div>
  );
}

function Spreadsheet({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const file = useRef<HTMLInputElement>(null);
  const [problem, setProblem] = useState("");
  const upload = useMutation({
    mutationFn: async (f: File) => api.post<{ said: string }>(`/api/projects/${projectId}/languages/sheet`, { text: await f.text() }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["app-languages-words", projectId] });
      void qc.invalidateQueries({ queryKey: languagesKey(projectId) });
    },
  });
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap gap-2">
        <button className={button} onClick={() => { setProblem(""); downloadSheet(projectId).catch((e) => setProblem(errorText(e))); }}>
          <Download className="h-4 w-4" /> Download spreadsheet
        </button>
        <button className={button} disabled={upload.isPending} onClick={() => file.current?.click()}>
          <Upload className="h-4 w-4" /> {upload.isPending ? "Reading…" : "Upload spreadsheet"}
        </button>
        <input ref={file} type="file" accept=".csv,text/csv" className="hidden" aria-label="Spreadsheet file"
          onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) upload.mutate(f); }} />
      </div>
      <p className="text-xs text-slate-500">
        One row per word, one column per language. Fill it in Excel or Google Sheets, save it as CSV and upload it:
        filled cells are saved, empty ones change nothing.
      </p>
      {upload.data?.said && <p role="status" className="text-sm text-slate-600 dark:text-slate-300">{upload.data.said}</p>}
      {(upload.error || problem) && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">{problem || errorText(upload.error)}</p>
      )}
    </div>
  );
}

export function LanguagesSection({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: languagesKey(projectId),
    queryFn: () => api.get<LanguagesView>(`/api/projects/${projectId}/languages`),
    // While the AI translates, its progress is asked for.
    refetchInterval: (q) => ((q.state.data as LanguagesView | undefined)?.job?.state === "running" ? 2000 : false),
  });
  const [tag, setTag] = useState("");
  const others = data?.languages ?? [];
  const current = others.find((l) => l.tag === tag)?.tag ?? others[0]?.tag ?? "";
  const jobState = data?.job?.state;
  const wasRunning = useRef(false);
  useEffect(() => {
    if (jobState === "running") wasRunning.current = true;
    else if (wasRunning.current) {
      wasRunning.current = false;
      void qc.invalidateQueries({ queryKey: ["app-languages-words", projectId] });
    }
  }, [jobState, projectId, qc]);

  if (isLoading) return <p className="text-sm text-slate-500">Reading the app&rsquo;s languages…</p>;
  if (error || !data) return <p className="text-sm text-red-700 dark:text-red-300">{errorText(error)}</p>;
  return (
    <div className="space-y-6">
      <ChooseLanguages projectId={projectId} view={data} />
      {others.length > 0 && (
        <div className="space-y-4">
          <header className="space-y-1">
            <h4 className="flex items-center gap-2 text-sm font-medium"><Languages className="h-4 w-4" /> Words</h4>
            <p className="text-sm text-slate-500">
              Every word the app shows: its pages, menu, sign-in screen and choices. The preview shows a change at once;
              the live app with its next publish. Names, numbers and what people type are shown as they are.
            </p>
          </header>
          {data.problem && <p role="alert" className="text-sm text-red-700 dark:text-red-300">{data.problem}</p>}
          {others.length > 1 && (
            <div role="tablist" aria-label="Language" className="flex flex-wrap gap-1">
              {others.map((l) => (
                <button key={l.tag} role="tab" aria-selected={l.tag === current} onClick={() => setTag(l.tag)}
                  className={"rounded-md px-2.5 py-1 text-sm " + (l.tag === current
                    ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900"
                    : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800")}>
                  {languageName(l.tag)}
                  {(data.words.missing[l.tag] ?? 0) > 0 && <span className="ml-1.5 text-xs opacity-75">{data.words.missing[l.tag]} missing</span>}
                </button>
              ))}
            </div>
          )}
          <div className="flex flex-wrap items-start justify-between gap-4">
            <Translator projectId={projectId} view={data} tag={current} />
            <Spreadsheet projectId={projectId} />
          </div>
          <WordsTable key={current} projectId={projectId} view={data} tag={current} />
        </div>
      )}
    </div>
  );
}
