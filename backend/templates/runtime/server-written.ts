/**
 * Fields only the server writes, per table: a write from the browser through
 * /api/data never sets them (the data route drops them from the body). A
 * route or process that establishes one writes them through the data engine
 * or its own steps, which this list does not touch.
 *
 * Forge runtime — an app lists its own; the platform's copy is empty.
 */
export const SERVER_WRITTEN: Record<string, readonly string[]> = {};


/** Drops the fields only the server writes from a body sent by the browser.
 *  `entity` is the route's name for it — a table name, slug or alias
 *  (`candidates`, `Candidate`, `candidate`): they are compared loosely. */
export function withoutServerWritten(entity: string, body: unknown, aliases: string[] = []): void {
  if (!body || typeof body !== "object" || Array.isArray(body)) return;
  const canon = (n: string) => n.toLowerCase().replace(/[^a-z0-9]/g, "");
  const asked = new Set([entity, ...aliases].map(canon).flatMap((n) => [n, n + "s", n.replace(/s$/, "")]));
  for (const [table, cols] of Object.entries(SERVER_WRITTEN)) {
    if (!asked.has(canon(table))) continue;
    for (const c of cols) delete (body as Record<string, unknown>)[c];
  }
}
