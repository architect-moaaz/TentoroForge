// @generated forge:seo — the platform's; the public pages App settings → SEO lets search engines list.
import type { MetadataRoute } from "next";
import { indexable, seoDoc, siteUrl } from "@/lib/seo";

const BASE = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/+$/, "");
// READ WHEN ASKED, not at build: one build serves the test version and, promoted, the live app,
// and each says its own (the test version is never crawled; the live app's address is its own).
export const dynamic = "force-dynamic";

export default function sitemap(): MetadataRoute.Sitemap {
  const site = siteUrl();
  if (!site || !indexable(null)) return [];
  // A page with a record in its address (`/jobs/[id]`) is not listed: its records are not read here.
  return seoDoc()
    .pages.filter((p) => indexable(p) && !p.route.includes("["))
    .map((p) => ({ url: `${site}${BASE}${p.route === "/" ? "" : p.route}` || site }));
}
