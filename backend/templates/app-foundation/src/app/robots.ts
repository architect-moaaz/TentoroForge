// @generated forge:seo — the platform's; App settings → SEO says what it allows.
import type { MetadataRoute } from "next";
import { indexable, siteUrl } from "@/lib/seo";

const BASE = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/+$/, "");
// READ WHEN ASKED, not at build: one build serves the test version and, promoted, the live app,
// and each says its own (the test version is never crawled; the live app's address is its own).
export const dynamic = "force-dynamic";

export default function robots(): MetadataRoute.Robots {
  const site = siteUrl();
  // The test version, or a live app its owner keeps out of search: nothing is crawled.
  if (!indexable(null)) return { rules: { userAgent: "*", disallow: "/" } };
  return {
    rules: { userAgent: "*", allow: `${BASE}/`, disallow: [`${BASE}/api/`] },
    sitemap: site ? `${site}${BASE}/sitemap.xml` : undefined,
  };
}
