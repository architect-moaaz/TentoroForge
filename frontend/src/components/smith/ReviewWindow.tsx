"use client";

/**
 * The render-review utility window.
 *
 * While Smith looks at the app it just built — screenshotting each page and
 * running a vision critic over them — this small window comes up bottom-right
 * and shows what Smith is seeing: the screenshots, then the critic's analysis,
 * then which pages are being re-composed. Smith narrates the same story in the
 * chat; this is the picture beside the words.
 *
 * State is fed live from `run.review` (SSE `review` events). It carries no
 * history: it means something only while the review is happening.
 */
import { useEffect, useState } from "react";
import type { ReviewState, ReviewFinding } from "@/hooks/useBlueprintRun";

const PHASE_LABEL: Record<ReviewState["phase"], string> = {
  start: "Opening the pages…",
  shots: "Looking at the render…",
  analysis: "Reviewing the design…",
  fixing: "Re-composing what needs work…",
  done: "Review complete",
};

const SEVERITY_STYLE: Record<string, string> = {
  error: "bg-rose-100 text-rose-700 dark:bg-rose-500/15 dark:text-rose-300",
  warn: "bg-amber-100 text-amber-700 dark:bg-amber-500/15 dark:text-amber-300",
  info: "bg-slate-100 text-slate-600 dark:bg-slate-700/40 dark:text-slate-300",
};

function findingsByRoute(findings: ReviewFinding[]): Map<string, ReviewFinding[]> {
  const m = new Map<string, ReviewFinding[]>();
  for (const f of findings) {
    const arr = m.get(f.route) ?? [];
    arr.push(f);
    m.set(f.route, arr);
  }
  return m;
}

type LiveNow = { journey?: string; step?: string; n?: number; of?: number };

/**
 * What the server's browser is showing right now, as pictures in a row (a plain `<img>` on a
 * multipart stream: no script, no install), with the journey and step under it. The step is asked
 * for once a second; if it cannot be reached the picture still plays.
 */
export function LiveBrowser({ address }: { address: string }) {
  const [now, setNow] = useState<LiveNow>({});
  useEffect(() => {
    let stop = false;
    const tick = async () => {
      try {
        const r = await fetch(`${address}/now`, { cache: "no-store" });
        if (r.ok && !stop) setNow(await r.json());
      } catch { /* the picture still plays */ }
    };
    void tick();
    const id = setInterval(tick, 1000);
    return () => { stop = true; clearInterval(id); };
  }, [address]);
  const [full, setFull] = useState(false);

  // Escape closes the full screen.
  useEffect(() => {
    if (!full) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setFull(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [full]);

  const caption = now.journey ? (
    <>
      <span className="font-medium">{now.journey}</span>
      {now.step ? ` — ${now.step}` : ""}
      {now.n && now.of ? ` (${now.n}/${now.of})` : ""}
    </>
  ) : "Getting the app ready…";

  return (
    <>
      {full && (
        <div
          className="fixed inset-0 z-[80] flex flex-col bg-black/90"
          role="dialog"
          aria-label="The app, full screen"
        >
          <div className="flex items-center gap-3 px-4 py-2 text-[13px] text-slate-200">
            <span className="min-w-0 flex-1 truncate">{caption}</span>
            <button
              onClick={() => setFull(false)}
              className="rounded-md bg-white/10 px-3 py-1 text-[12px] hover:bg-white/20"
            >
              Close (Esc)
            </button>
          </div>
          <div className="flex min-h-0 flex-1 items-center justify-center p-3">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={`${address}/stream`} alt="The app, as the test uses it, full screen" className="max-h-full max-w-full rounded-lg bg-slate-900 object-contain shadow-2xl" />
          </div>
        </div>
      )}
      <div className="border-b border-slate-100 dark:border-slate-800">
        <div className="relative min-h-9">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          {!full && <img src={`${address}/stream`} alt="The app, as the test uses it" className="mx-auto block max-h-[34vh] w-full bg-slate-100 object-contain dark:bg-slate-800" />}
          <button
            onClick={() => setFull(true)}
            title="Full screen"
            aria-label="Full screen"
            className="absolute right-2 top-2 rounded-md bg-black/55 px-2 py-1 text-[11px] text-white hover:bg-black/75"
          >
            ⛶ Full screen
          </button>
        </div>
        <div className="px-3 py-1.5 text-[11px] text-slate-500 dark:text-slate-400">{caption}</div>
      </div>
    </>
  );
}

export function ReviewWindow({ review }: { review: ReviewState | null }) {
  const [dismissed, setDismissed] = useState(false);
  const [zoom, setZoom] = useState<string | null>(null);
  // Minimised: only the header bar stays (the picture stops playing until it is opened again).
  const [minimized, setMinimized] = useState(false);

  // A fresh review (back to phase "start") re-opens a window the user closed or folded away.
  useEffect(() => {
    if (review?.phase === "start") { setDismissed(false); setMinimized(false); }
  }, [review?.phase]);

  if (!review || !review.active || dismissed) return null;

  const working = review.phase !== "done";
  const byRoute = findingsByRoute(review.findings);
  const done = review.phase === "done";

  return (
    <>
      {zoom && (
        <div
          className="fixed inset-0 z-[70] flex items-center justify-center bg-black/70 p-6"
          onClick={() => setZoom(null)}
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={zoom} alt="page" className="max-h-full max-w-full rounded-lg shadow-2xl" />
        </div>
      )}

      <div className="fixed bottom-4 right-4 z-[60] w-[360px] max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xl dark:border-slate-700 dark:bg-slate-900">
        {/* Header */}
        <div className="flex items-center gap-2 border-b border-slate-100 px-3 py-2.5 dark:border-slate-800">
          <span className="relative flex h-2.5 w-2.5 shrink-0">
            {working && (
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-sky-400 opacity-70" />
            )}
            <span
              className={`relative inline-flex h-2.5 w-2.5 rounded-full ${
                working ? "bg-sky-500" : review.converged ? "bg-emerald-500" : "bg-amber-500"
              }`}
            />
          </span>
          <div className="min-w-0 flex-1">
            <div className="truncate text-[13px] font-semibold text-slate-800 dark:text-slate-100">
              {review.live ? "Trying out your app" : "Smith is reviewing the build"}
            </div>
            <div className="truncate text-[11px] text-slate-500 dark:text-slate-400">
              {PHASE_LABEL[review.phase]}
              {review.round > 0 && review.phase !== "done" ? ` · round ${review.round}` : ""}
            </div>
          </div>
          <button
            onClick={() => setMinimized((m) => !m)}
            title={minimized ? "Show the window" : "Minimise"}
            aria-label={minimized ? "Show the window" : "Minimise"}
            aria-expanded={!minimized}
            className="rounded-md px-1.5 py-0.5 text-[13px] leading-none text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800"
          >
            {minimized ? (
              // An arrow pointing up and out: "open it again". (A plain square read as "stop".)
              <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.6"
                   strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M3 10l5-5 5 5" />
              </svg>
            ) : "—"}
          </button>
          {done && (
            <button
              onClick={() => setDismissed(true)}
              className="rounded-md px-1.5 py-0.5 text-[11px] text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800"
            >
              Close
            </button>
          )}
        </div>

        {/* The live picture of the browser while the journeys are walked */}
        {!minimized && review.live && <LiveBrowser address={review.live} />}

        {/* Body */}
        {!minimized && <div className="max-h-[52vh] overflow-y-auto px-3 py-2.5">
          {review.shots.length === 0 && working && !review.live && (
            <div className="py-6 text-center text-[12px] text-slate-400">
              Capturing the pages…
            </div>
          )}

          <div className="flex flex-col gap-3">
            {review.shots.map((s) => {
              const fs = byRoute.get(s.route) ?? [];
              const fixing = review.fixing.includes(s.route);
              return (
                <div key={s.route} className="overflow-hidden rounded-lg border border-slate-200 dark:border-slate-700">
                  <button
                    onClick={() => setZoom(s.image)}
                    className="group relative block w-full"
                    title="Click to enlarge"
                  >
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img
                      src={s.image}
                      alt={s.route}
                      className="block max-h-40 w-full object-cover object-top transition group-hover:opacity-90"
                    />
                    {fixing && (
                      <span className="absolute inset-0 flex items-center justify-center bg-sky-900/40 text-[11px] font-medium text-white backdrop-blur-[1px]">
                        Re-composing…
                      </span>
                    )}
                  </button>
                  <div className="flex items-center justify-between gap-2 border-t border-slate-100 px-2.5 py-1.5 dark:border-slate-800">
                    <span className="truncate font-mono text-[11px] text-slate-500 dark:text-slate-400">
                      {s.route}
                    </span>
                    {review.phase === "analysis" || done ? (
                      fs.length === 0 ? (
                        <span className="shrink-0 rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-medium text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">
                          looks good
                        </span>
                      ) : (
                        <span className="shrink-0 text-[10px] text-slate-400">
                          {fs.length} issue{fs.length === 1 ? "" : "s"}
                        </span>
                      )
                    ) : null}
                  </div>
                  {fs.length > 0 && (
                    <ul className="space-y-1 border-t border-slate-100 px-2.5 py-2 dark:border-slate-800">
                      {fs.map((f, i) => (
                        <li key={i} className="flex items-start gap-1.5">
                          <span
                            className={`mt-0.5 shrink-0 rounded px-1 py-0.5 text-[9px] font-semibold uppercase tracking-wide ${
                              SEVERITY_STYLE[f.severity] ?? SEVERITY_STYLE.info
                            }`}
                          >
                            {f.kind.replace(/_/g, " ")}
                          </span>
                          <span className="text-[11px] leading-snug text-slate-600 dark:text-slate-300">
                            {f.note}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              );
            })}
          </div>
        </div>}

        {/* Footer — the outcome, once done */}
        {done && !minimized && (
          <div className="border-t border-slate-100 px-3 py-2 text-[11px] dark:border-slate-800">
            {review.converged ? (
              <span className="text-emerald-600 dark:text-emerald-400">
                ✓ Re-composed {review.recomposed?.length ?? 0} page
                {(review.recomposed?.length ?? 0) === 1 ? "" : "s"} — it looks right now.
              </span>
            ) : (
              <span className="text-amber-600 dark:text-amber-400">
                Re-composed {review.recomposed?.length ?? 0}; {review.remaining?.length ?? 0} still
                need a look.
              </span>
            )}
          </div>
        )}
      </div>
    </>
  );
}
