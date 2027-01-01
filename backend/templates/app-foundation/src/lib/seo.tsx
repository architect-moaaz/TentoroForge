/**
 * HOW EACH PAGE APPEARS IN SEARCH AND WHEN A LINK TO IT IS SHARED.
 *
 * The platform's file (`services/blueprint/seo.py`); what it reads,
 * `contracts/seo.json`, is resolved from the Blueprint's `seo` (App settings →
 * SEO): every page's title already in the app's shape, its description, and
 * whether it may be indexed. This only finds the page a path is and says it.
 *
 * - The path comes from the middleware (`x-forge-path`); without it, the
 *   application's own title and description.
 * - The test version is never indexed, and a page behind sign-in never is.
 * - A head tag is put on the sides the owner chose (the live app by default);
 *   the preview carries none.
 */
import type { Metadata } from "next";
import Script from "next/script";
import { headers } from "next/headers";
import SEO_DOC from "@/contracts/seo.json";

type PageSeo = {
  page: string; route: string; pattern: string; title: string; public: boolean; index: boolean;
  description?: string; keywords?: string[]; image?: string; canonical?: string; schemaType?: string;
  /** A public page with a record in its address: the record type and the fields read from it. */
  record?: { entity: string; title: string; description: string; image: string };
};
type HeadTag = {
  id: string; kind: "script" | "meta" | "link"; src: string; code: string;
  attrs: Record<string, string>; environments: ("production" | "test")[];
};
type SeoDoc = {
  name: string; titleTemplate: string; description: string; keywords: string[]; image: string; favicon: string;
  siteUrl: string; index: boolean;
  verification: { google: string; bing: string; yandex: string; other: { name: string; content: string }[] };
  headTags: HeadTag[]; pages: PageSeo[];
};

const SEO = SEO_DOC as unknown as SeoDoc;
const BASE = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/+$/, "");
const PATTERNS = (SEO.pages ?? []).map((p) => ({ page: p, rx: new RegExp(p.pattern) }));

/** "test", "production", or "preview" (the platform's preview, which carries no head tags). */
export function side(): "test" | "production" | "preview" {
  if (process.env.FORGE_ENVIRONMENT === "test") return "test";
  return process.env.NODE_ENV === "production" ? "production" : "preview";
}

/** Where the live app is reached: the owner's address, else the one the host gives it. */
export function siteUrl(): string {
  const said = SEO.siteUrl || process.env.NEXT_PUBLIC_APP_URL || process.env.NEXTAUTH_URL || "";
  if (said) return said.replace(/\/+$/, "");
  const vercel = process.env.VERCEL_PROJECT_PRODUCTION_URL || process.env.VERCEL_URL || "";
  return vercel ? `https://${vercel.replace(/^https?:\/\//, "").replace(/\/+$/, "")}` : "";
}

export function pageFor(path: string | null | undefined): PageSeo | null {
  if (!path) return null;
  const clean = "/" + path.replace(/^\/+|\/+$/g, "");
  return PATTERNS.find((p) => p.rx.test(clean))?.page ?? null;
}

/** May this page be in a search engine's index? */
export function indexable(page: PageSeo | null): boolean {
  if (side() === "test" || !SEO.index) return false;
  return page ? page.index : true;
}

function absolute(src: string): string {
  if (!src || /^https?:\/\//i.test(src)) return src;
  const site = siteUrl();
  const at = `${BASE}/${src.replace(/^\/+/, "")}`;
  return site ? `${site}${at}` : at;
}

async function currentPath(): Promise<string | null> {
  try {
    return (await headers()).get("x-forge-path");
  } catch {
    return null;
  }
}

/** A page's title in the app's shape (`services/blueprint/seo.py::titled`, the same rule). */
export function titled(title: string): string {
  const name = SEO.name;
  if (!title || title === name) return name || title;
  const shape = SEO.titleTemplate?.includes("%s") ? SEO.titleTemplate : name ? `%s · ${name}` : "%s";
  return shape.replace("%s", title).slice(0, 120);
}

/** The record in a public page's address, as a signed-out visitor may read it; null otherwise. */
async function recordFor(page: PageSeo | null, path: string | null): Promise<Record<string, unknown> | null> {
  if (!page?.record || !page.public || !path) return null;
  const routeSegs = page.route.split("/").filter(Boolean);
  const pathSegs = path.split("/").filter(Boolean);
  const at = routeSegs.findIndex((s) => s.startsWith("["));
  const id = at >= 0 ? pathSegs[at] : "";
  if (!id) return null;
  try {
    const { ensureDataEngineInitialized } = await import("@/lib/data-init");
    await ensureDataEngineInitialized();
    const { findById } = await import("@/lib/data-engine");
    // No actor: the record's own access rules decide, as for anyone not signed in.
    return (await findById(page.record.entity, decodeURIComponent(id), {})) as Record<string, unknown>;
  } catch {
    return null;       // not there, or not public: the page's own title
  }
}

const said = (v: unknown, max: number) => (typeof v === "string" || typeof v === "number" ? String(v).trim().slice(0, max) : "");

/** The root layout's metadata for this request's page, over what the layout already says. */
export async function seoMetadata(base: Metadata): Promise<Metadata> {
  const path = await currentPath();
  const page = pageFor(path);
  const record = await recordFor(page, path);
  const own = page?.record && record
    ? { title: said(record[page.record.title], 100), description: said(record[page.record.description], 320),
        image: said(record[page.record.image], 2000) }
    : { title: "", description: "", image: "" };
  const title = (own.title && titled(own.title)) || page?.title || SEO.name || (typeof base.title === "string" ? base.title : undefined);
  const description = own.description || page?.description || SEO.description || base.description || undefined;
  const keywords = page?.keywords?.length ? page.keywords : SEO.keywords?.length ? SEO.keywords : undefined;
  const image = absolute(own.image || page?.image || SEO.image || "");
  const site = siteUrl();
  const index = indexable(page);
  const canonical = page?.canonical
    ? absolute(page.canonical)
    : site && path && page && index && (!page.route.includes("[") || record) ? `${site}${BASE}${path === "/" ? "" : path}` : undefined;
  const ver = SEO.verification ?? { google: "", bing: "", yandex: "", other: [] };
  const other: Record<string, string> = {};
  if (ver.bing) other["msvalidate.01"] = ver.bing;
  for (const o of ver.other ?? []) if (o.name) other[o.name] = o.content;
  for (const t of SEO.headTags ?? []) {
    if (t.kind === "meta" && t.attrs.name && t.environments.includes(side() as "production" | "test")) {
      other[t.attrs.name] = t.attrs.content ?? "";
    }
  }
  const out: Metadata = {
    ...base,
    title,
    description,
    keywords,
    robots: index ? { index: true, follow: true } : { index: false, follow: false },
    openGraph: {
      type: "website",
      siteName: SEO.name || undefined,
      title,
      description: description ?? undefined,
      url: canonical,
      images: image ? [{ url: image }] : undefined,
    },
    twitter: { card: image ? "summary_large_image" : "summary", title, description: description ?? undefined,
      images: image ? [image] : undefined },
    verification: {
      google: ver.google || undefined,
      yandex: ver.yandex || undefined,
      other: Object.keys(other).length ? other : undefined,
    },
  };
  if (site) out.metadataBase = new URL(site);
  if (canonical) out.alternates = { canonical };
  if (SEO.favicon) out.icons = { ...(typeof base.icons === "object" && base.icons && !Array.isArray(base.icons) ? base.icons : {}), icon: absolute(SEO.favicon) };
  if (out.appleWebApp && typeof out.appleWebApp === "object" && SEO.name) out.appleWebApp = { ...out.appleWebApp, title: SEO.name };
  return out;
}

/** JSON in a <script>: a `</script>` in a title cannot end it early. */
const safeJson = (v: unknown) => JSON.stringify(v).replace(/</g, "\\u003c");

/** The owner's tags (scripts, link tags) and the page's structured data. A server component. */
export async function SeoTags() {
  const now = side();
  const path = await currentPath();
  const page = pageFor(path);
  const tags = now === "preview" ? [] : (SEO.headTags ?? []).filter((t) => t.environments.includes(now) && t.kind !== "meta");
  const structured = page?.schemaType && indexable(page)
    ? { "@context": "https://schema.org", "@type": page.schemaType, name: page.title,
        description: page.description || SEO.description || undefined }
    : null;
  return (
    <>
      {tags.map((t) =>
        t.kind === "link" ? (
          <link key={t.id} {...t.attrs} />
        ) : t.src ? (
          <Script key={t.id} id={`seo-${t.id}`} src={t.src} strategy="afterInteractive" {...t.attrs} />
        ) : (
          <Script key={t.id} id={`seo-${t.id}`} strategy="afterInteractive" {...t.attrs}>{t.code}</Script>
        ),
      )}
      {structured ? (
        <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: safeJson(structured) }} />
      ) : null}
    </>
  );
}

/** For `app/robots.ts` and `app/sitemap.ts`. */
export const seoDoc = (): SeoDoc => SEO;
