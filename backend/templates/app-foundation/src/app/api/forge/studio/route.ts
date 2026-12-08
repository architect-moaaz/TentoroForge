/**
 * POST /api/forge/studio — Forge's Data Studio, acting as one of this app's
 * people (docs/plans/2026-12-09-data-studio.md §4.2, §9).
 *
 * Data Studio never reads around or writes around this app. To learn which
 * rows a person may see, or to add or change a record for them, it calls here
 * with the person's email; this signs that person in for the one call (the
 * same way the MCP route does, `lib/mcp/session`) and goes through the app's
 * own data route, so the access table, the rules, the workflows and the trail
 * all apply as they do on a screen.
 *
 * Only Forge can call it: the caller must hold this app's FORGE_STUDIO_KEY,
 * which the platform keeps sealed and gives the app with its settings. Without
 * the key set, this answers 404 as if it were not here.
 *
 * Platform file: every app carries it and the platform replaces it.
 */
import { NextResponse } from "next/server";
import { sql } from "drizzle-orm";
import { db } from "@/db";
import { users } from "@/db/schema/user";
import { signIn } from "@/lib/mcp/session";

export const dynamic = "force-dynamic";
export const maxDuration = 300;

const BASE = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/+$/, "");
const MAX_PAGES = 200;
const PAGE = 500;

function same(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

async function answer(res: Response): Promise<{ status: number; body: unknown }> {
  const text = await res.text();
  try { return { status: res.status, body: JSON.parse(text) }; } catch { return { status: res.status, body: text }; }
}

export async function POST(request: Request) {
  const key = process.env.FORGE_STUDIO_KEY || "";
  if (!key) return NextResponse.json({ error: "Not found" }, { status: 404 });
  if (!same(request.headers.get("x-forge-studio-key") || "", key)) {
    return NextResponse.json({ error: "Not found" }, { status: 404 });
  }
  let body: any;
  try { body = await request.json(); } catch { return NextResponse.json({ error: "bad_request" }, { status: 400 }); }
  const email = String(body?.as || "").trim().toLowerCase();
  const entity = String(body?.entity || "");
  const op = String(body?.op || "");
  if (!email || !entity || !["ids", "get", "create", "update", "delete"].includes(op)) {
    return NextResponse.json({ error: "bad_request" }, { status: 400 });
  }

  const [row] = await db.select().from(users).where(sql`lower(${(users as any).email}) = ${email}`).limit(1);
  if (!row) return NextResponse.json({ error: "no_account", message: "This person has no account in this app." }, { status: 403 });
  const signed = await signIn(String((row as any).id));
  if (!signed) return NextResponse.json({ error: "cannot_sign_in", message: "This person cannot sign in to this app right now." }, { status: 403 });

  const origin = new URL(request.url).origin;
  const headers = { cookie: signed.cookie, "content-type": "application/json", accept: "application/json" };
  const at = (id?: string, qs = "") =>
    `${origin}${BASE}/api/data/${encodeURIComponent(entity)}${id ? `/${encodeURIComponent(id)}` : ""}${qs}`;

  if (op === "ids") {
    // Every row this person may read, by id: the list route, page by page,
    // under the person's own session — the access table decides, not Forge.
    const ids: string[] = [];
    for (let page = 1; page <= MAX_PAGES; page++) {
      const got = await answer(await fetch(at(undefined, `?page=${page}&limit=${PAGE}&order=asc`), { headers, cache: "no-store" }));
      if (got.status !== 200) return NextResponse.json({ error: "refused", status: got.status, body: got.body }, { status: got.status });
      const b = got.body as any;
      const rows: any[] = Array.isArray(b) ? b : Array.isArray(b?.data) ? b.data : Array.isArray(b?.rows) ? b.rows : [];
      for (const r of rows) if (r && r.id != null) ids.push(String(r.id));
      // By the count the route gives, not by a short page: a page can come back
      // shorter than asked after its rows are filtered, with more still to come.
      const total = typeof b?.total === "number" ? b.total : null;
      const size = typeof b?.limit === "number" && b.limit > 0 ? b.limit : PAGE;
      const done = total !== null ? page * size >= total : rows.length < size;
      if (done) return NextResponse.json({ ids, role: signed.person.role, complete: true });
    }
    return NextResponse.json({ ids, role: signed.person.role, complete: false });
  }
  const id = body?.id != null ? String(body.id) : undefined;
  if (op !== "create" && !id) return NextResponse.json({ error: "bad_request", message: "id is required" }, { status: 400 });
  const method = { get: "GET", create: "POST", update: "PUT", delete: "DELETE" }[op] as string;
  const got = await answer(await fetch(at(op === "create" ? undefined : id), {
    method, headers, cache: "no-store",
    ...(op === "create" || op === "update" ? { body: JSON.stringify(body?.data ?? {}) } : {}),
  }));
  return NextResponse.json({ status: got.status, body: got.body, role: signed.person.role }, { status: 200 });
}
