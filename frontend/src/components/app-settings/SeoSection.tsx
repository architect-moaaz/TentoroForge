"use client";

/**
 * SEO: how the app appears in search and when a link to it is shared.
 *
 * - The title shape every page's title is put in, the description, the
 *   picture a shared link shows, the tab icon and the live app's address.
 * - Whether search engines may list the live app. The test version is never
 *   listed, and a page behind sign-in never is.
 * - The proofs search engines give that the site is yours, and tags put on
 *   every page (an analytics script, a meta or link tag), on the live app
 *   unless the test version is ticked too.
 * - Per page: its own title, description, picture, canonical address, kind,
 *   and whether it is listed. A preview shows how the chosen page appears in
 *   a search result and as a shared link.
 *
 * Every save is a version of the app's Blueprint: the preview shows it at
 * once, the live app with its next publish.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search, Share2, Trash2 } from "lucide-react";

import { api } from "@/lib/api";

export type HeadTag = {
  id: string; kind: "script" | "meta" | "link"; src?: string; code?: string;
  attrs: Record<string, string>; environments: ("production" | "test")[]; enabled: boolean;
};
export type PageSettings = {
  page: string; title?: string; description?: string; keywords?: string[]; image?: string;
  canonical?: string; index?: boolean; schemaType?: string;
  recordTitle?: string; recordDescription?: string; recordImage?: string;
};
export type SeoSettings = {
  titleTemplate: string; description: string; keywords: string[]; image: string; favicon: string;
  siteUrl: string; index: boolean;
  verification: { google: string; bing: string; yandex: string; other: { name: string; content: string }[] };
  headTags: HeadTag[];
};
export type SeoPageRow = {
  page: string; name: string; route: string; public: boolean; shownTitle: string;
  listed: boolean; whyNot: string; settings: PageSettings;
  /** A public page with a record in its address: the record's fields its title may come from. */
  recordFields?: string[];
  record?: { entity: string; title: string; description: string; image: string } | null;
};
export type SeoView = {
  settings: SeoSettings; pages: SeoPageRow[];
  defaults: { name: string; description: string; titleTemplate: string };
  schemaTypes: string[]; said?: string;
};

export const seoKey = (projectId: string) => ["app-seo", projectId];

const input = "block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100";
const label = "block space-y-1 text-sm";
const button = "inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-50 dark:hover:bg-slate-800";
const primaryButton = "inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-slate-900";

/** A page's title as the app shows it: in the shape, or the app's name where the page is called that. */
export function shownTitle(template: string, title: string, name: string): string {
  if (!title || title === name) return name || title;
  const shape = template.includes("%s") ? template : name ? `%s · ${name}` : "%s";
  return shape.replace("%s", title);
}

/** What a search result shows of a text: about this many characters, then "…". */
export function clip(text: string, max: number): string {
  const t = text.trim();
  return t.length > max ? `${t.slice(0, max - 1).trimEnd()}…` : t;
}

const words = (text: string) => text.split(",").map((w) => w.trim()).filter(Boolean);

function errorText(err: unknown): string {
  const detail = (err as { detail?: unknown; message?: unknown } | null)?.detail ?? (err as { message?: unknown } | null)?.message;
  return typeof detail === "string" && detail ? detail : "That did not work. Try again.";
}

function host(siteUrl: string): string {
  try {
    return new URL(siteUrl).host;
  } catch {
    return "your-app.example.com";
  }
}

function Previews({ title, description, url, image }: { title: string; description: string; url: string; image: string }) {
  return (
    <div className="grid gap-3 md:grid-cols-2">
      <figure className="rounded-lg border p-3" aria-label="Search result preview">
        <figcaption className="mb-2 flex items-center gap-1.5 text-xs font-medium text-slate-500"><Search className="h-3.5 w-3.5" /> In a search result</figcaption>
        <p className="truncate text-xs text-slate-600 dark:text-slate-300">{url}</p>
        <p className="text-[17px] leading-snug text-blue-700 dark:text-blue-400">{clip(title, 60)}</p>
        <p className="text-[13px] text-slate-600 dark:text-slate-300">{clip(description || "No description: search engines pick words from the page.", 155)}</p>
      </figure>
      <figure className="overflow-hidden rounded-lg border" aria-label="Shared link preview">
        <figcaption className="flex items-center gap-1.5 px-3 pt-3 text-xs font-medium text-slate-500"><Share2 className="h-3.5 w-3.5" /> As a shared link</figcaption>
        <div className="m-3 overflow-hidden rounded-md border">
          {image ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={image} alt="" className="aspect-[1.91/1] w-full object-cover" />
          ) : (
            <div className="flex aspect-[1.91/1] items-center justify-center bg-slate-100 text-xs text-slate-500 dark:bg-slate-800">No picture: add one below</div>
          )}
          <div className="space-y-0.5 p-2">
            <p className="text-[11px] uppercase tracking-wide text-slate-500">{url.split("/")[0]}</p>
            <p className="text-sm font-semibold">{clip(title, 70)}</p>
            <p className="text-xs text-slate-600 dark:text-slate-300">{clip(description, 110)}</p>
          </div>
        </div>
      </figure>
    </div>
  );
}

function HeadTagRow({ tag, onChange, onRemove }: { tag: HeadTag; onChange: (t: HeadTag) => void; onRemove: () => void }) {
  const attr = (k: string) => tag.attrs[k] ?? "";
  const setAttr = (k: string, v: string) => onChange({ ...tag, attrs: { ...tag.attrs, [k]: v } });
  const side = (env: "production" | "test", on: boolean) => {
    const next = on ? Array.from(new Set([...tag.environments, env])) : tag.environments.filter((e) => e !== env);
    onChange({ ...tag, environments: next.length ? next : ["production"] });
  };
  return (
    <li className="space-y-2 rounded-md border p-3">
      <div className="flex flex-wrap items-center gap-2">
        <input aria-label="Tag name" className={input + " w-40"} value={tag.id} placeholder="analytics"
          onChange={(e) => onChange({ ...tag, id: e.target.value })} />
        <select aria-label="Kind of tag" className={input + " w-auto"} value={tag.kind}
          onChange={(e) => onChange({ ...tag, kind: e.target.value as HeadTag["kind"], attrs: {}, src: "", code: "" })}>
          <option value="script">Script</option>
          <option value="meta">Meta tag</option>
          <option value="link">Link tag</option>
        </select>
        <label className="flex items-center gap-1 text-sm">
          <input type="checkbox" checked={tag.environments.includes("production")} onChange={(e) => side("production", e.target.checked)} /> Live app
        </label>
        <label className="flex items-center gap-1 text-sm">
          <input type="checkbox" checked={tag.environments.includes("test")} onChange={(e) => side("test", e.target.checked)} /> Test version
        </label>
        <label className="flex items-center gap-1 text-sm">
          <input type="checkbox" checked={tag.enabled} onChange={(e) => onChange({ ...tag, enabled: e.target.checked })} /> On
        </label>
        <button type="button" className={button + " ml-auto"} onClick={onRemove} aria-label={`Remove ${tag.id || "tag"}`}><Trash2 className="h-4 w-4" /></button>
      </div>
      {tag.kind === "script" && (
        <>
          <input aria-label="Script address" className={input} placeholder="https://… (or paste its code below)" value={tag.src ?? ""}
            onChange={(e) => onChange({ ...tag, src: e.target.value })} />
          {!tag.src && (
            <textarea aria-label="Script code" className={input + " font-mono"} rows={3} value={tag.code ?? ""}
              placeholder="The script's code, without <script> tags" onChange={(e) => onChange({ ...tag, code: e.target.value })} />
          )}
        </>
      )}
      {tag.kind === "meta" && (
        <div className="grid gap-2 md:grid-cols-2">
          <input aria-label="Meta name" className={input} placeholder="name" value={attr("name")} onChange={(e) => setAttr("name", e.target.value)} />
          <input aria-label="Meta content" className={input} placeholder="content" value={attr("content")} onChange={(e) => setAttr("content", e.target.value)} />
        </div>
      )}
      {tag.kind === "link" && (
        <div className="grid gap-2 md:grid-cols-2">
          <input aria-label="Link rel" className={input} placeholder="rel" value={attr("rel")} onChange={(e) => setAttr("rel", e.target.value)} />
          <input aria-label="Link href" className={input} placeholder="href" value={attr("href")} onChange={(e) => setAttr("href", e.target.value)} />
        </div>
      )}
    </li>
  );
}

function PageEditor({ row, value, schemaTypes, onChange }: {
  row: SeoPageRow; value: PageSettings; schemaTypes: string[]; onChange: (v: PageSettings) => void;
}) {
  const set = (patch: Partial<PageSettings>) => onChange({ ...value, ...patch });
  return (
    <div className="space-y-3 rounded-md border p-3">
      <label className={label}>
        <span>Title</span>
        <input className={input} value={value.title ?? ""} placeholder={row.name} maxLength={120}
          onChange={(e) => set({ title: e.target.value })} />
      </label>
      <label className={label}>
        <span>Description <span className="text-xs text-slate-500">({(value.description ?? "").length}/155 shown)</span></span>
        <textarea className={input} rows={2} value={value.description ?? ""} maxLength={320}
          placeholder="The app's description" onChange={(e) => set({ description: e.target.value })} />
      </label>
      <div className="grid gap-3 md:grid-cols-2">
        <label className={label}>
          <span>Shared picture</span>
          <input className={input} value={value.image ?? ""} placeholder="The app's picture" onChange={(e) => set({ image: e.target.value })} />
        </label>
        <label className={label}>
          <span>Canonical address</span>
          <input className={input} value={value.canonical ?? ""} placeholder="This page's own" onChange={(e) => set({ canonical: e.target.value })} />
        </label>
        <label className={label}>
          <span>Keywords (comma between)</span>
          <input className={input} value={(value.keywords ?? []).join(", ")} onChange={(e) => set({ keywords: words(e.target.value) })} />
        </label>
        <label className={label}>
          <span>Kind of page, for search engines</span>
          <select className={input} value={value.schemaType ?? ""} onChange={(e) => set({ schemaType: e.target.value || undefined })}>
            <option value="">Not said</option>
            {schemaTypes.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </label>
      </div>
      {row.recordFields && row.recordFields.length > 0 && (
        <div className="space-y-1">
          <p className="text-sm">From each {row.record?.entity ?? "record"} it shows</p>
          <div className="grid gap-3 md:grid-cols-3">
            {([["recordTitle", "Title", row.record?.title], ["recordDescription", "Description", row.record?.description],
               ["recordImage", "Picture", row.record?.image]] as const).map(([key, name, auto]) => (
              <label key={key} className={label}>
                <span>{name}</span>
                <select aria-label={`${name} from the record`} className={input} value={value[key] ?? ""}
                  onChange={(e) => set({ [key]: e.target.value || undefined } as Partial<PageSettings>)}>
                  <option value="">{auto ? `${auto} (chosen for you)` : "None"}</option>
                  {row.recordFields!.map((f) => <option key={f} value={f}>{f}</option>)}
                </select>
              </label>
            ))}
          </div>
        </div>
      )}
      {row.public && (
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={value.index !== false} onChange={(e) => set({ index: e.target.checked ? undefined : false })} />
          Search engines may list this page
        </label>
      )}
    </div>
  );
}

export function SeoSection({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: seoKey(projectId),
    queryFn: () => api.get<SeoView>(`/api/projects/${projectId}/seo`),
  });
  const [draft, setDraft] = useState<SeoSettings | null>(null);
  const [pages, setPages] = useState<Record<string, PageSettings>>({});
  const [chosen, setChosen] = useState<string>("");
  const [open, setOpen] = useState<string>("");

  useEffect(() => {
    if (!data) return;
    setDraft(data.settings);
    setPages(Object.fromEntries(data.pages.map((p) => [p.page, { ...p.settings, page: p.page }])));
    setChosen((c) => c || data.pages.find((p) => p.public)?.page || data.pages[0]?.page || "");
  }, [data]);

  const save = useMutation({
    mutationFn: () => api.put<SeoView>(`/api/projects/${projectId}/seo`, {
      ...draft,
      pages: Object.values(pages).map((p) => ({
        page: p.page, title: p.title ?? "", description: p.description ?? "", keywords: p.keywords ?? [],
        image: p.image ?? "", canonical: p.canonical ?? "", index: p.index !== false, schemaType: p.schemaType ?? "",
        recordTitle: p.recordTitle ?? "", recordDescription: p.recordDescription ?? "", recordImage: p.recordImage ?? "",
      })),
    }),
    onSuccess: (out) => qc.setQueryData(seoKey(projectId), out),
  });

  const row = useMemo(() => data?.pages.find((p) => p.page === chosen), [data, chosen]);
  if (isLoading) return <p className="text-sm text-slate-500">Reading how the app appears in search…</p>;
  if (error || !data || !draft) return <p className="text-sm text-red-700 dark:text-red-300">{errorText(error) || "Could not read the SEO settings."}</p>;

  const set = (patch: Partial<SeoSettings>) => setDraft({ ...draft, ...patch });
  const name = data.defaults.name;
  const mine = row ? pages[row.page] ?? { page: row.page } : null;
  const previewTitle = row ? shownTitle(draft.titleTemplate, mine?.title || row.name, name) : name;
  const previewDescription = mine?.description || draft.description || data.defaults.description;
  const previewUrl = `${host(draft.siteUrl)}${row && row.route !== "/" ? row.route.replace(/\[[^\]]+\]/g, "…") : ""}`;
  const previewImage = mine?.image || draft.image;

  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-slate-500">Preview</span>
          <select aria-label="Page to preview" className={input + " w-auto"} value={chosen} onChange={(e) => setChosen(e.target.value)}>
            {data.pages.map((p) => <option key={p.page} value={p.page}>{p.name} ({p.route})</option>)}
          </select>
          {row && !row.listed && <span className="rounded bg-amber-100 px-1.5 py-0.5 text-xs text-amber-900 dark:bg-amber-950 dark:text-amber-200">Not listed: {row.whyNot}</span>}
        </div>
        <Previews title={previewTitle} description={previewDescription} url={previewUrl} image={previewImage} />
      </div>

      <fieldset className="space-y-3">
        <legend className="text-sm font-semibold">The whole app</legend>
        <label className={label}>
          <span>Title shape <span className="text-xs text-slate-500">(%s is each page&rsquo;s title)</span></span>
          <input className={input} value={draft.titleTemplate} placeholder={data.defaults.titleTemplate} onChange={(e) => set({ titleTemplate: e.target.value })} />
        </label>
        <label className={label}>
          <span>Description <span className="text-xs text-slate-500">({draft.description.length}/155 shown)</span></span>
          <textarea className={input} rows={2} maxLength={320} value={draft.description} placeholder={data.defaults.description}
            onChange={(e) => set({ description: e.target.value })} />
        </label>
        <div className="grid gap-3 md:grid-cols-2">
          <label className={label}>
            <span>Shared picture (1200 × 630)</span>
            <input className={input} value={draft.image} placeholder="https://…" onChange={(e) => set({ image: e.target.value })} />
          </label>
          <label className={label}>
            <span>Tab icon</span>
            <input className={input} value={draft.favicon} placeholder="The app's own icon" onChange={(e) => set({ favicon: e.target.value })} />
          </label>
          <label className={label}>
            <span>Live address</span>
            <input className={input} value={draft.siteUrl} placeholder="Its main address" onChange={(e) => set({ siteUrl: e.target.value })} />
          </label>
          <label className={label}>
            <span>Keywords (comma between)</span>
            <input className={input} value={draft.keywords.join(", ")} onChange={(e) => set({ keywords: words(e.target.value) })} />
          </label>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={draft.index} onChange={(e) => set({ index: e.target.checked })} />
          Search engines may list the live app&rsquo;s public pages
        </label>
        <p className="text-xs text-slate-500">The test version and pages behind sign-in are never listed.</p>
      </fieldset>

      <fieldset className="space-y-3">
        <legend className="text-sm font-semibold">Proof the site is yours</legend>
        <p className="text-xs text-slate-500">Paste the code, or the whole tag, that Google Search Console, Bing or Yandex gives you.</p>
        <div className="grid gap-3 md:grid-cols-3">
          {(["google", "bing", "yandex"] as const).map((k) => (
            <label key={k} className={label}>
              <span className="capitalize">{k}</span>
              <input className={input} value={draft.verification[k]} onChange={(e) => set({ verification: { ...draft.verification, [k]: e.target.value } })} />
            </label>
          ))}
        </div>
      </fieldset>

      <fieldset className="space-y-3">
        <legend className="text-sm font-semibold">Tags on every page</legend>
        <p className="text-xs text-slate-500">An analytics or tag-manager script, or a meta or link tag. On the live app unless you tick the test version too; never in the preview.</p>
        <ul className="space-y-2">
          {draft.headTags.map((t, i) => (
            <HeadTagRow key={i} tag={t}
              onChange={(next) => set({ headTags: draft.headTags.map((x, j) => (j === i ? next : x)) })}
              onRemove={() => set({ headTags: draft.headTags.filter((_, j) => j !== i) })} />
          ))}
        </ul>
        <button type="button" className={button} disabled={draft.headTags.length >= 30}
          onClick={() => set({ headTags: [...draft.headTags, { id: `tag-${draft.headTags.length + 1}`, kind: "script", attrs: {}, environments: ["production"], enabled: true }] })}>
          <Plus className="h-4 w-4" /> Add a tag
        </button>
      </fieldset>

      <fieldset className="space-y-2">
        <legend className="text-sm font-semibold">Each page</legend>
        <p className="text-xs text-slate-500">A public page with a record in its address (like /jobs/[id]) takes each record&rsquo;s own title, description and picture; choose the fields under the page.</p>
        <ul className="divide-y rounded-md border">
          {data.pages.map((p) => (
            <li key={p.page} className="p-2">
              <button type="button" className="flex w-full items-center gap-2 text-left text-sm" aria-expanded={open === p.page}
                onClick={() => { setOpen(open === p.page ? "" : p.page); setChosen(p.page); }}>
                <span className="font-medium">{p.name}</span>
                <span className="text-xs text-slate-500">{p.route}</span>
                <span className={`ml-auto rounded px-1.5 py-0.5 text-[11px] ${p.listed ? "bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200" : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"}`}>
                  {p.listed ? "Listed" : p.public ? "Not listed" : "Behind sign-in"}
                </span>
              </button>
              {open === p.page && (
                <div className="mt-2">
                  <PageEditor row={p} value={pages[p.page] ?? { page: p.page }} schemaTypes={data.schemaTypes}
                    onChange={(v) => setPages({ ...pages, [p.page]: v })} />
                </div>
              )}
            </li>
          ))}
        </ul>
      </fieldset>

      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className={primaryButton} disabled={save.isPending} onClick={() => save.mutate()}>
          {save.isPending ? "Saving…" : "Save"}
        </button>
        {save.isError && <span className="text-sm text-red-700 dark:text-red-300" role="alert">{errorText(save.error)}</span>}
        {save.isSuccess && save.data?.said && <span className="text-sm text-slate-600 dark:text-slate-300" role="status">{save.data.said} The preview shows it now; the live app with its next publish.</span>}
      </div>
    </div>
  );
}
