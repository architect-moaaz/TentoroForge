/**
 * THE APPLICATION'S OWN SAY AT A DOOR (`src/lib/app-hooks/access.ts`), asked
 * the same way at every HTTP door that hands a signed-in person data: the
 * export, the file and document routes, the live-event stream and the
 * phone's read API (the data and workflow routes ask it inline).
 *
 *   refusalFor(actor, ask)  null when the person may, else the hook's reason
 *   refusedResponse(why)    403 { error: why, code: "APP_REFUSED" }
 *   sessionActor()          the signed-in person, or null
 *
 * Asked only for a signed-in person; a hook that throws, or an application
 * without one, lets the request through (the default). The platform's file:
 * an application changes `app-hooks/access.ts`, never this.
 * Forge runtime — do not remove.
 */
export type Actor = { id: string; email: string | null; role: string | null };
export type EntityAsk = { kind: "entity"; entity: string; table: string; op: "read" | "create" | "update" | "delete" };

/** The person the session names, in the hook's shape — or null. */
export async function sessionActor(): Promise<Actor | null> {
  try {
    const { auth } = await import("@/auth");
    const u = (await auth())?.user as { id?: unknown; email?: unknown; role?: unknown } | undefined;
    return actorOf(u);
  } catch {
    return null;
  }
}

/** A session user (or the SDK's) in the hook's shape — or null without an id. */
export function actorOf(u: { id?: unknown; email?: unknown; role?: unknown } | null | undefined): Actor | null {
  if (!u || u.id == null || String(u.id) === "") return null;
  return { id: String(u.id), email: u.email == null ? null : String(u.email), role: u.role == null ? null : String(u.role) };
}

/** The SQL table an entity name resolves to, else the name itself. */
export async function tableOf(entity: string): Promise<string> {
  try {
    const de: any = await import("@/lib/data-engine");
    if (typeof de?.entityTableName === "function") return de.entityTableName(entity) ?? entity;
  } catch { /* the name stands */ }
  return entity;
}

/** null: the person may. A string: the application refused, and why. */
export async function refusalFor(actor: Actor | null, ask: EntityAsk): Promise<string | null> {
  if (!actor?.id) return null;
  let verdict: unknown = true;
  try {
    const hooks: any = await import("@/lib/app-hooks/access");
    if (typeof hooks?.mayUse !== "function") return null;
    verdict = await hooks.mayUse(actor, ask);
  } catch (err) {
    console.warn(`[app-hooks] mayUse threw for ${ask.op} ${ask.entity}; let through as by default:`, err);
    return null;
  }
  if (verdict && typeof verdict === "object" && "refused" in (verdict as object)) {
    return String((verdict as { refused?: unknown }).refused ?? "").trim() || "Not available to you";
  }
  return null;
}

let _bySlug: Map<string, { entity: string; table: string }> | null = null;

/** The entity a bus event names, as the data route knows it: a record event
 *  carries its table's name with the separators taken out (`jobapplications`,
 *  events/triggers.ts recordEventSlug); this is that table again — its schema
 *  export name and its SQL name — or null for an event that is not a record's. */
export async function entityOfEvent(slug: string | null | undefined): Promise<{ entity: string; table: string } | null> {
  const key = String(slug ?? "").replace(/[^a-z0-9]/gi, "").toLowerCase();
  if (!key) return null;
  if (!_bySlug) {
    _bySlug = new Map();
    try {
      const schema: Record<string, unknown> = await import("@/db/schema");
      const { getTableName } = await import("drizzle-orm");
      for (const [name, value] of Object.entries(schema)) {
        if (!value || typeof value !== "object" || name.endsWith("Relations")) continue;
        let table = "";
        try { table = getTableName(value as any); } catch { continue; }
        if (!table) continue;
        const s = table.replace(/[^a-z0-9]/gi, "").toLowerCase();
        if (!_bySlug.has(s)) _bySlug.set(s, { entity: name, table });
      }
    } catch { /* no schema: nothing is a record's */ }
  }
  return _bySlug.get(key) ?? null;
}

export function refusedResponse(why: string): Response {
  return Response.json({ error: why, code: "APP_REFUSED" }, { status: 403 });
}

/** The 403 to answer with, or null to go on: `refusalFor` and `refusedResponse` in one. */
export async function refusedAt(actor: Actor | null, entity: string, op: EntityAsk["op"], table?: string): Promise<Response | null> {
  if (!actor?.id || !entity) return null;
  const why = await refusalFor(actor, { kind: "entity", entity, table: table ?? (await tableOf(entity)), op });
  return why ? refusedResponse(why) : null;
}
