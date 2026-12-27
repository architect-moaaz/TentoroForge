/**
 * WHAT THE APPLICATION HIDES FROM WHOEVER IS READING.
 *
 * A mask (`sensitive-columns.ts`) is decided by the reader's role and the row's
 * own columns. Some secrets hang on another record: the employer named on an
 * application is confidential because its JOB is, until the application reaches
 * the stage the job names. The application says so here, once, and the engine
 * holds every read to it: a page's own reads, /api/data, /api/read, the feeds,
 * the export, record labels, search, filters, sorting, charts and totals.
 *
 *   HIDEABLE     SQL table -> the fields this file may hide on it. The engine
 *                asks about no other table, and a table's fields all come back
 *                EMPTY to everyone when `hideOnRead` throws, answers something
 *                that is not a rule, or its condition cannot be run. Never raw.
 *   hideOnRead   the rules for this reader, or null for none. `reader` is null
 *                for a signed-out visitor. Not asked for a process's own steps.
 *
 * A rule: on the rows where `when` is true (SQL over the table's own columns,
 * `ask.columns`; `true` for every row; NULL counts as true), each of `fields`
 * is given the value beside it: null, a word to show instead, or a function of
 * the value and the row. `<foreignKey>Label` may be given too: the name shown
 * for a foreign key the rule empties.
 *
 *   export const HIDEABLE = { applications: ["employerSnapshot"] };
 *   export async function hideOnRead(reader, ask) {
 *     if (reader && reader.role !== "Candidate") return null;
 *     return [{ when: sql`EXISTS (SELECT 1 FROM jobs j WHERE j.id = ${ask.columns.jobId} AND j.confidential)`,
 *               fields: { employerSnapshot: "Confidential employer" } }];
 *   }
 *
 * A hidden field cannot be found by either: a filter, a search or a chart reads
 * it as empty on those rows, and a save of a row it is hidden on leaves it as
 * it was.
 *
 * This file is the APPLICATION'S, not the platform's: the platform writes this
 * default only where the application has none, and never replaces it.
 */
import type { SQL } from "drizzle-orm";

export type Reader = { id?: string; email?: string; role?: string; [column: string]: unknown } | null;
/* eslint-disable-next-line @typescript-eslint/no-explicit-any */
export type ReadAsk = { table: string; columns: Record<string, any> };
export type HideRule = {
  when: SQL | true;
  fields: Record<string, null | string | number | boolean | ((value: unknown, row: Record<string, unknown>) => unknown)>;
};

export const HIDEABLE: Record<string, readonly string[]> = {};

export async function hideOnRead(reader: Reader, ask: ReadAsk): Promise<HideRule[] | null> {
  void reader;
  void ask;
  return null;
}
