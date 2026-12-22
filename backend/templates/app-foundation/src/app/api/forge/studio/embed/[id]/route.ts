/**
 * GET /api/forge/studio/embed/<id> — a Data Studio board on one of this app's pages
 * (docs/plans/2026-12-22-data-studio-bi.md §4.4). The page's frame (`components/StudioBoard`) opens this; it reads who
 * is signed in here, signs that with the app's FORGE_STUDIO_KEY (`lib/studio-embed`), and sends the frame on to Data
 * Studio, which shows that person their own rows. A person who is not signed in is told to sign in, and nothing is
 * sent.
 *
 * Platform file: every app carries it and the platform replaces it.
 */
import { NextResponse } from "next/server";
import { auth } from "@/auth";
import { signEmbed } from "@/lib/studio-embed";

export const dynamic = "force-dynamic";

function say(words: string, status: number): NextResponse {
  return new NextResponse(
    `<!doctype html><html><head><meta charset="utf-8"><meta name="robots" content="noindex"></head>` +
    `<body style="margin:0;font:14px/1.5 system-ui,sans-serif;color:#555;padding:24px">${words}</body></html>`,
    { status, headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
}

export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }): Promise<Response> {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) return say("This board is not here.", 404);
  const key = process.env.FORGE_STUDIO_KEY || "";
  const forge = (process.env.FORGE_URL || "").replace(/\/+$/, "");
  if (!key || !forge) return say("This board can’t be shown until the app is published again.", 503);
  const session = await auth();
  const email = String((session?.user as Record<string, unknown> | undefined)?.email || "").trim();
  if (!email) return say("Sign in to see this board.", 401);
  const t = signEmbed(key, id.toLowerCase(), email);
  return NextResponse.redirect(`${forge}/api/studio-embeds/${id.toLowerCase()}/open?t=${encodeURIComponent(t)}`, {
    status: 303, headers: { "cache-control": "no-store", "referrer-policy": "no-referrer" } });
}
