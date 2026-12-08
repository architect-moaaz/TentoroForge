/**
 * PATCH /api/data/[entity]/reorder — Spec E Wave 1.
 *
 * Body: { ids: string[], newOrder?: number[] }
 *   - `ids`      — the current visible ordering (top-first).
 *   - `newOrder` — optional explicit sort-order values, same length as `ids`.
 *                  Falls back to positional index * 1000 when omitted so
 *                  future inserts can slot between rows without a global renumber.
 *
 * The route relies on the Data Engine catch-all's registered entities +
 * assumes a `sortOrder` INTEGER column exists on the target entity —
 * `services/reorder_column_pass.py` adds it whenever the planner
 * declares a Table `reorderable`.
 *
 * Forge runtime — do not remove.
 */
import { NextRequest, NextResponse } from "next/server";
import { auth } from "@/auth";

export const runtime = "nodejs";

export async function PATCH(
  req: NextRequest,
  { params }: { params: Promise<{ entity?: string; path?: string[] }> | { entity?: string; path?: string[] } },
): Promise<Response> {
  try {
    const session = await auth().catch(() => null);
    if (!session?.user) {
      return NextResponse.json({ error: "unauthorized" }, { status: 401 });
    }

    // `[entity]` where the route sits under it; `[...path]` (reorder_column_pass) otherwise.
    const p = (await Promise.resolve(params)) as { entity?: string; path?: string[] };
    const entity = String(p.entity ?? (Array.isArray(p.path) ? p.path[0] : "") ?? "");
    // THE APPLICATION'S OWN SAY (`src/lib/app-hooks/access.ts`): a reorder is
    // an update, asked as the data route asks one (r19 review).
    const u = session.user as Record<string, unknown>;
    if (u?.id && entity) {
      let verdict: unknown = true;
      try {
        const hooks: any = await import("@/lib/app-hooks/access");
        if (typeof hooks?.mayUse === "function") {
          const de: any = await import("@/lib/data-engine").catch(() => null);
          const table = (typeof de?.entityTableName === "function" ? de.entityTableName(entity) : null) ?? entity;
          verdict = await hooks.mayUse(
            { id: String(u.id), email: u.email == null ? null : String(u.email), role: u.role == null ? null : String(u.role) },
            { kind: "entity", entity, table, op: "update" },
          );
        }
      } catch (hookErr) {
        console.warn(`[app-hooks] mayUse threw for update ${entity}; let through as by default:`, hookErr);
      }
      if (verdict && typeof verdict === "object" && "refused" in (verdict as object)) {
        const why = String((verdict as { refused?: unknown }).refused ?? "").trim() || "Not available to you";
        return NextResponse.json({ error: why, code: "APP_REFUSED" }, { status: 403 });
      }
    }
    const body = (await req.json().catch(() => ({}))) as {
      ids?: unknown;
      newOrder?: unknown;
    };
    const ids = Array.isArray(body.ids) ? (body.ids as unknown[]).map(String) : [];
    if (ids.length === 0) {
      return NextResponse.json({ error: "ids[] required" }, { status: 400 });
    }
    const newOrder =
      Array.isArray(body.newOrder) && body.newOrder.length === ids.length
        ? (body.newOrder as unknown[]).map((n) => Number(n) || 0)
        : ids.map((_, i) => (i + 1) * 1000);

    // Reflective update so this route stays entity-agnostic. Requires
    // the Data Engine's `update()` helper to accept a partial patch keyed
    // on the primary column.
    const engine = await import("@/lib/data-engine").catch(() => null);
    if (!engine || typeof (engine as any).update !== "function") {
      return NextResponse.json(
        { error: "data-engine unavailable" },
        { status: 500 },
      );
    }

    // A ROW THE PERSON MAY NOT CHANGE IS SAID, NEVER SKIPPED IN SILENCE. The
    // write is the signed-in person's (ownership rules hold), so a row outside
    // what they may update is refused by the engine; the answer names every
    // such row and why, and is not "ok" unless every row moved: 200 all moved,
    // 207 some, 403 none.
    const updated: Array<{ id: string; sortOrder: number }> = [];
    const refused: Array<{ id: string; error: string }> = [];
    for (let i = 0; i < ids.length; i += 1) {
      const id = ids[i];
      const sortOrder = newOrder[i];
      try {
        // As the signed-in person, so the entity's ownership rules hold here too.
        await (engine as any).update(entity, id, { sortOrder }, { user: session.user as any });
        updated.push({ id, sortOrder });
      } catch (err) {
        console.error("[api/data/reorder] update failed", entity, id, err);
        refused.push({ id, error: err instanceof Error ? err.message : String(err) });
      }
    }

    const status = refused.length === 0 ? 200 : updated.length ? 207 : 403;
    return NextResponse.json({ ok: refused.length === 0, entity, updated, refused,
      ...(refused.length ? { error: `${refused.length} of ${ids.length} could not be moved` } : {}) }, { status });
  } catch (err) {
    console.error("[api/data/reorder] PATCH", err);
    return NextResponse.json({ error: "internal_error" }, { status: 500 });
  }
}
