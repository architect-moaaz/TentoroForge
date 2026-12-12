"use client";
/**
 * WHAT THE APPLICATION SAYS IN ITS SHELL (`src/lib/app-hooks/shell.ts`):
 * a part of it closed to this person is shown as closed, in the
 * application's words, instead of the page; and its notices (what's new, a
 * planned outage) sit above the page until the person dismisses them on this
 * device. The layout asks the application once as the shell is drawn; the
 * page under it changes with every navigation, so which part is closed is
 * matched here, against the address, every time.
 */
import * as React from "react";
import { usePathname } from "next/navigation";
import { useT, type Text } from "@/sdk/i18n";

export type SayClosed = { path: string; title: Text; message?: Text };
export type SayNotice = { id: string; title: Text; body?: Text; href?: string; linkLabel?: Text };

const BASE = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
const KEY = "forge-dismissed-notices";

function under(path: string, area: string): boolean {
  const a = (area || "/").replace(/\/+$/, "") || "/";
  if (a === "/") return true;
  return path === a || path.startsWith(a + "/");
}

function dismissedIds(): string[] {
  try { return JSON.parse(localStorage.getItem(KEY) || "[]") as string[]; } catch { return []; }
}

export function AppSay({ closed = [], notices = [], children }: {
  closed?: SayClosed[]; notices?: SayNotice[]; children: React.ReactNode;
}) {
  const t = useT();
  const raw = usePathname() || "/";
  const path = BASE && raw.startsWith(BASE) ? raw.slice(BASE.length) || "/" : raw;
  // the most particular area wins: "/jobs/new" over "/"
  const shut = closed.filter((c) => under(path, c.path)).sort((a, b) => b.path.length - a.path.length)[0];
  const [gone, setGone] = React.useState<string[] | null>(null);
  React.useEffect(() => { setGone(dismissedIds()); }, []);
  const shown = gone == null ? [] : notices.filter((n) => !gone.includes(n.id));
  const dismiss = (id: string) => {
    const next = Array.from(new Set([...(gone ?? []), id])).slice(-200);
    setGone(next);
    try { localStorage.setItem(KEY, JSON.stringify(next)); } catch { /* storage refused: this visit only */ }
  };
  return (
    <>
      {shown.length > 0 && (
        <div data-app-notices="" className="mx-auto mb-3 flex w-full max-w-5xl flex-col gap-2 px-4 pt-3">
          {shown.map((n) => (
            <div key={n.id} role="status" data-app-notice={n.id}
                 className="flex items-start gap-3 rounded-lg border border-border bg-card px-4 py-3 text-card-foreground shadow-sm">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-semibold">{t(n.title)}</p>
                {n.body && <p className="mt-0.5 text-sm text-muted-foreground">{t(n.body)}</p>}
                {n.href && (
                  <a href={`${BASE}${n.href}`} onClick={() => dismiss(n.id)}
                     className="mt-1 inline-block text-sm font-medium text-primary underline-offset-2 hover:underline">
                    {n.linkLabel ? t(n.linkLabel) : t({ en: "Try it", ar: "جرّبه" })}
                  </a>
                )}
              </div>
              <button type="button" onClick={() => dismiss(n.id)} aria-label={t({ en: "Dismiss", ar: "إخفاء" })}
                      className="shrink-0 rounded px-2 py-1 text-sm text-muted-foreground hover:bg-muted">×</button>
            </div>
          ))}
        </div>
      )}
      {shut ? (
        <main id="main" role="main" data-app-closed={shut.path}
              className="mx-auto flex min-h-[50vh] w-full max-w-xl flex-col items-center justify-center gap-2 px-6 py-16 text-center">
          <h1 className="text-xl font-semibold">{t(shut.title)}</h1>
          {shut.message && <p className="text-sm text-muted-foreground">{t(shut.message)}</p>}
        </main>
      ) : children}
    </>
  );
}
