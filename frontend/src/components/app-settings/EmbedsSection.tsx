"use client";

/**
 * Embeds: the app's public face on another website, without a developer.
 *
 * - A public page as an `<iframe>`: the page is the app's own, served from the
 *   chosen side's address, so nothing secret is involved.
 * - A WordPress plugin for one of the app's data feeds. A feed answers only a
 *   key, so the plugin calls it from the WordPress server with a key pasted
 *   into its settings; the download never holds one.
 *
 * There is no script-tag embed of a feed: it would run in the visitor's
 * browser, where any key it carried could be read by anyone.
 */
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, Copy, Download, ExternalLink, FileCode2, Puzzle } from "lucide-react";

import { api, authFetch } from "@/lib/api";
import { useAppSettingsStore } from "@/stores/appSettings";

type Side = "test" | "production";
export type EmbedPage = { id: string; name: string; route: string; params: string[] };
export type FeedLayout = {
  title: string; subtitle: string; facts: string; description: string; tags: string; link: string; footer: string;
};
export type EmbedFeed = {
  name: string; path: string; summary: string; params: string[]; filters: string[];
  search: boolean; paging: boolean; layout: FeedLayout;
};
export type Embeds = {
  app: string;
  sides: Record<Side, { published: boolean; address: string | null }>;
  pages: EmbedPage[];
  feeds: EmbedFeed[];
};

export const embedsKey = (projectId: string) => ["embeds", projectId];
const SIDE: Record<Side, string> = { test: "Test", production: "Production" };
const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:6500";

const attr = (s: string) => s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");

/** The page's address on a side, with its `[param]` parts filled in. */
export function pageUrl(address: string, route: string, values: Record<string, string>): string {
  return address.replace(/\/+$/, "") + route.replace(/\[\.{0,3}([A-Za-z0-9_]+)\]/g, (_m, p: string) => encodeURIComponent(values[p] ?? ""));
}

export function iframeSnippet(src: string, title: string, width: string, height: number): string {
  return `<iframe src="${attr(src)}" title="${attr(title)}" width="${attr(width)}" height="${height}" ` +
    `style="border:0;max-width:100%" loading="lazy"></iframe>`;
}

function CopyBox({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex items-start gap-2">
      <pre className="min-w-0 flex-1 whitespace-pre-wrap break-all rounded-md bg-slate-100 p-2 text-xs dark:bg-slate-900" data-embed-snippet="">{text}</pre>
      <button type="button" aria-label={label} className="rounded-md border px-2 py-1 text-xs"
        onClick={() => { void navigator.clipboard?.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
        {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
      </button>
    </div>
  );
}

const input = "block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100";

function IframeEmbed({ data, side }: { data: Embeds; side: Side }) {
  const [route, setRoute] = useState(data.pages[0]?.route ?? "");
  const [values, setValues] = useState<Record<string, string>>({});
  const [widthMode, setWidthMode] = useState<"full" | "fixed">("full");
  const [width, setWidth] = useState(800);
  const [height, setHeight] = useState(800);
  const page = data.pages.find((p) => p.route === route) ?? data.pages[0];
  const address = data.sides[side].address;
  if (!data.pages.length) {
    return <p className="text-sm text-slate-500">This app has no public pages: every page asks the visitor to sign in, so there is nothing to show on another site.</p>;
  }
  if (!page || !address) return null;
  const missing = page.params.filter((p) => !(values[p] ?? "").trim());
  const src = pageUrl(address, page.route, values);
  const w = widthMode === "full" ? "100%" : String(width);
  const snippet = iframeSnippet(src, page.name, w, height);
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-xs text-slate-500 sm:col-span-2">
          <span>Page</span>
          <select value={page.route} onChange={(e) => { setRoute(e.target.value); setValues({}); }} className={input}>
            {data.pages.map((p) => <option key={p.route} value={p.route}>{p.name} — {p.route}</option>)}
          </select>
        </label>
        {page.params.map((p) => (
          <label key={p} className="space-y-1 text-xs text-slate-500">
            <span>Which {p} (part of the page&rsquo;s address)</span>
            <input value={values[p] ?? ""} onChange={(e) => setValues({ ...values, [p]: e.target.value })} className={input} />
          </label>
        ))}
        <label className="space-y-1 text-xs text-slate-500">
          <span>Width</span>
          <span className="flex gap-2">
            <select value={widthMode} onChange={(e) => setWidthMode(e.target.value as "full" | "fixed")} className={input} aria-label="Width">
              <option value="full">Fill the space it is put in</option>
              <option value="fixed">Fixed, in pixels</option>
            </select>
            {widthMode === "fixed" && (
              <input type="number" min={240} max={2400} value={width} aria-label="Width in pixels"
                onChange={(e) => setWidth(Math.max(240, Math.min(2400, Number(e.target.value) || 800)))} className={`${input} w-28`} />
            )}
          </span>
        </label>
        <label className="space-y-1 text-xs text-slate-500">
          <span>Height, in pixels</span>
          <input type="number" min={200} max={4000} value={height} aria-label="Height in pixels"
            onChange={(e) => setHeight(Math.max(200, Math.min(4000, Number(e.target.value) || 800)))} className={input} />
        </label>
      </div>
      {missing.length > 0 && <p className="text-xs text-amber-700 dark:text-amber-300">Fill in {missing.join(", ")} to point at one record.</p>}
      <CopyBox text={snippet} label="Copy the iframe snippet" />
      <p className="text-xs text-slate-500">
        Paste it where the other site takes HTML (in WordPress, a Custom HTML block). Visitors see the page exactly as
        the {SIDE[side]} app shows it; a link that needs them to sign in opens the app.{" "}
        <a href={src} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 underline">Open the page <ExternalLink className="h-3 w-3" /></a>
      </p>
      <div className="space-y-1">
        <h5 className="text-xs font-medium text-slate-500">Preview</h5>
        <div className="max-h-[520px] overflow-auto rounded-md border bg-slate-50 p-2 dark:bg-slate-900">
          <iframe key={src} src={src} title={`Preview: ${page.name}`} width={w} height={height}
            style={{ border: 0, maxWidth: "100%", background: "white" }} loading="lazy" data-embed-preview="" />
        </div>
      </div>
    </div>
  );
}

const LAYOUT_FIELDS: { key: keyof FeedLayout; label: string; lines?: boolean; hint: string }[] = [
  { key: "title", label: "Title", hint: "{title}" },
  { key: "subtitle", label: "Line under the title", hint: "{employer.name}" },
  { key: "facts", label: "Facts, one per line", lines: true, hint: "{city}, {country}" },
  { key: "description", label: "Description field", hint: "description" },
  { key: "tags", label: "Tags field (a list)", hint: "skills" },
  { key: "footer", label: "Footer, one part per line", lines: true, hint: "Posted {publishedAt}" },
  { key: "link", label: "Link field", hint: "url" },
];

function WordPressPlugin({ projectId, data, side }: { projectId: string; data: Embeds; side: Side }) {
  const openSettings = useAppSettingsStore((s) => s.open);
  const [feedName, setFeedName] = useState(data.feeds[0]?.name ?? "");
  const feed = data.feeds.find((f) => f.name === feedName) ?? data.feeds[0];
  const [layouts, setLayouts] = useState<Record<string, FeedLayout>>({});
  const [menus, setMenus] = useState<Record<string, string[]>>({});
  const [button, setButton] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (!data.feeds.length || !feed) {
    return (
      <p className="text-sm text-slate-500">
        This app has no data feed yet. A feed is what another site&rsquo;s server reads, with a key, to list the app&rsquo;s
        records (for example its open jobs). Ask Smith for one, saying which records and which fields another site may
        show, and it appears here.
      </p>
    );
  }
  const layout = layouts[feed.name] ?? feed.layout;
  const chosenMenus = menus[feed.name] ?? feed.filters.slice(0, 1);
  const address = data.sides[side].address ?? "";

  const download = async () => {
    setBusy(true); setError("");
    try {
      const res = await authFetch(`${API_BASE}/api/projects/${projectId}/embeds/wordpress`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ feed: feed.name, environment: side, layout, menus: chosenMenus, button }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(typeof body?.detail === "string" ? body.detail : "The plugin could not be made. Try again.");
      }
      const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? `${feed.name}.zip`;
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url; a.download = name; a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "The plugin could not be made. Try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <label className="block space-y-1 text-xs text-slate-500">
        <span>Feed</span>
        <select value={feed.name} onChange={(e) => setFeedName(e.target.value)} className={input}>
          {data.feeds.map((f) => <option key={f.name} value={f.name}>{f.path}{f.summary ? ` — ${f.summary}` : ""}</option>)}
        </select>
      </label>
      <p className="text-xs text-slate-500">
        The plugin reads <code>{address}{feed.path}</code>
        {feed.params.length > 0 && <> and passes on <code>{feed.params.join(", ")}</code></>}.
        {feed.search && " Visitors get a search box."}{feed.paging && " Long lists come in pages."}
      </p>

      <fieldset className="space-y-2 rounded-md border p-3">
        <legend className="px-1 text-xs font-medium text-slate-500">What each card shows</legend>
        <p className="text-xs text-slate-500">
          A field&rsquo;s name in braces, like <code>{"{title}"}</code> or <code>{"{employer.name}"}</code>. A line whose
          fields are all empty is left out. All of this can be changed later in WordPress, where &ldquo;Test
          connection&rdquo; lists every field the feed sends.
        </p>
        <div className="grid gap-2 sm:grid-cols-2">
          {LAYOUT_FIELDS.map(({ key, label, lines, hint }) => (
            <label key={key} className={`space-y-1 text-xs text-slate-500 ${lines ? "sm:col-span-2" : ""}`}>
              <span>{label}</span>
              {lines ? (
                <textarea rows={2} value={layout[key]} placeholder={hint} className={`${input} font-mono text-xs`}
                  onChange={(e) => setLayouts({ ...layouts, [feed.name]: { ...layout, [key]: e.target.value } })} />
              ) : (
                <input value={layout[key]} placeholder={hint} className={`${input} font-mono text-xs`}
                  onChange={(e) => setLayouts({ ...layouts, [feed.name]: { ...layout, [key]: e.target.value } })} />
              )}
            </label>
          ))}
          <label className="space-y-1 text-xs text-slate-500">
            <span>Button text</span>
            <input value={button} onChange={(e) => setButton(e.target.value)} maxLength={40} placeholder="Open" className={input} />
          </label>
        </div>
        {feed.filters.length > 0 && (
          <div className="space-y-1 text-xs text-slate-500">
            <span>Drop-down filters on the board</span>
            <div className="flex flex-wrap gap-3">
              {feed.filters.map((f) => (
                <label key={f} className="flex items-center gap-1 text-sm text-slate-700 dark:text-slate-200">
                  <input type="checkbox" checked={chosenMenus.includes(f)}
                    onChange={(e) => setMenus({ ...menus, [feed.name]: e.target.checked ? [...chosenMenus, f] : chosenMenus.filter((m) => m !== f) })} />
                  {f}
                </label>
              ))}
            </div>
          </div>
        )}
      </fieldset>

      <button type="button" onClick={() => void download()} disabled={busy || !address}
        className="inline-flex items-center gap-2 rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-slate-900">
        <Download className="h-4 w-4" /> {busy ? "Making the plugin…" : `Download the WordPress plugin (${SIDE[side]})`}
      </button>
      {error && <p className="text-sm text-red-700 dark:text-red-300">{error}</p>}
      <ol className="list-decimal space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-300">
        <li>In WordPress: Plugins → Add New → Upload Plugin → choose the .zip → Activate.</li>
        <li>
          Make a key for {SIDE[side]} under{" "}
          <button type="button" className="underline" onClick={() => openSettings("api-keys")}>API keys</button>, acting as
          a role that may read this feed. The plugin has no key in it.
        </li>
        <li>In WordPress, open its page under Settings, paste the key and click Test connection. The key stays on the WordPress server; visitors never see it.</li>
        <li>Add a Shortcode block with the shortcode its settings page shows, or its sidebar widget.</li>
      </ol>
    </div>
  );
}

/** Why the read failed, in words a person can act on. */
export function readFailure(err: unknown): string {
  const e = err as { status?: number; detail?: unknown; message?: unknown } | null;
  if (e?.status === 429) return "Forge is answering too many requests just now. Wait a few seconds and try again.";
  if (e?.status === 401) return "Your sign-in has ended. Sign in again to see this.";
  if (e?.status === 403 || e?.status === 404) return "You cannot open this app's settings.";
  if (e instanceof TypeError || !e?.status) return "Forge could not be reached. Check your connection and try again.";
  const detail = typeof e.detail === "string" && e.detail ? e.detail : typeof e.message === "string" ? e.message : "";
  return detail || "Forge did not answer as expected. Try again.";
}

export function EmbedsSection({ projectId }: { projectId: string }) {
  const { data, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: embedsKey(projectId),
    queryFn: () => api.get<Embeds>(`/api/projects/${projectId}/embeds`),
  });
  const firstSide = useMemo<Side>(() => (data && !data.sides.test.published && data.sides.production.published ? "production" : "test"), [data]);
  const [chosen, setChosen] = useState<Side | null>(null);
  const side = chosen ?? firstSide;

  if (isLoading) return <p className="text-sm text-slate-500">Reading what the app can show on other sites…</p>;
  if (error || !data) {
    return (
      <div className="space-y-2" data-embeds-error="">
        <p className="text-sm text-red-700 dark:text-red-300">Could not read the app&rsquo;s embeds. {readFailure(error)}</p>
        <button type="button" onClick={() => void refetch()} disabled={isFetching}
          className="rounded-md border px-3 py-1.5 text-sm disabled:opacity-50">
          {isFetching ? "Trying again…" : "Try again"}
        </button>
      </div>
    );
  }
  const published = data.sides[side].published && !!data.sides[side].address;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-2" role="radiogroup" aria-label="Which version">
        {(["test", "production"] as const).map((s) => (
          <button key={s} type="button" role="radio" aria-checked={side === s} onClick={() => setChosen(s)}
            className={`rounded-md border px-3 py-1.5 text-sm ${side === s ? "border-slate-900 bg-slate-900 text-white dark:border-white dark:bg-white dark:text-slate-900" : "text-slate-600 dark:text-slate-300"}`}>
            {SIDE[s]}{data.sides[s].published ? "" : " (not published)"}
          </button>
        ))}
        {published && <span className="text-xs text-slate-500">{data.sides[side].address}</span>}
      </div>

      {!published ? (
        <p className="text-sm text-amber-700 dark:text-amber-300">
          Publish the app to {SIDE[side]} first: an embed shows the {SIDE[side]} app, from its own address.
        </p>
      ) : (
        <>
          <section className="space-y-3">
            <h4 className="flex items-center gap-2 text-sm font-medium"><FileCode2 className="h-4 w-4" /> A page, as HTML</h4>
            <IframeEmbed data={data} side={side} />
          </section>
          <section className="space-y-3">
            <h4 className="flex items-center gap-2 text-sm font-medium"><Puzzle className="h-4 w-4" /> A WordPress plugin for a feed</h4>
            <WordPressPlugin projectId={projectId} data={data} side={side} />
          </section>
        </>
      )}

      <p className="text-xs text-slate-500">
        There is no script-tag embed of a feed: it would run in each visitor&rsquo;s browser, and a feed opens only to a
        key, which anyone could read there. The plugin keeps the key on the WordPress server instead.
      </p>
    </div>
  );
}
