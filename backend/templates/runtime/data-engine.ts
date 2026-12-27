/**
 * Data Engine — generic CRUD operations for all entities.
 *
 * Every mutation goes through this engine, which handles:
 * 1. Validation (rules engine)
 * 2. Field-level access control (RBAC)
 * 3. Database operation (Drizzle ORM)
 * 4. Event emission (workflow engine listens)
 *
 * API routes become thin gateways — they call dataEngine.create/update/delete/query.
 */

import { db } from "@/db";
import { eq, isNull, ilike, or, and, desc, asc, count, countDistinct, sum, avg, min, max, gte, lt, inArray, sql, getTableName, getTableColumns, type SQL } from "drizzle-orm";
import { ne, gt, lte, isNotNull } from "drizzle-orm";
// FK-role authority — decides which columns to auto-fill from the current user.
// A `domain` FK (target != users) is NEVER user-filled; only `actor` columns are.
// Absent-table (registry-less app) → legacy name-based fallback below.
import { FK_ROLES, fkRole, isDomainFk } from "./fk-roles";
import type { PgTableWithColumns } from "drizzle-orm/pg-core";
import * as fs from "node:fs";
import * as path from "node:path";
import { windowStart, priorWindow } from "./data-engine/aggregate-window";
import { windowEnd } from "./data-engine/aggregate-window";
// Slice-4 encrypt-at-rest. sensitiveColumnsFor() returns {} for entities
// with no sensitive columns, so every helper below is a no-op fast-path on
// non-sensitive entities — zero overhead for plain CRUD.
import { sensitiveColumnsFor, type SensitiveColumnSpec } from "./sensitive-columns";
import { actorOf, auditOn, ready as auditReady, reasonRequired, recordAudit, recordAuditMany, regulated, withAudit, type AuditEntry } from "./audit";

/** Whether `entity` is a ledger — rows written once. The manifest is
 *  projected beside this module; an app built before it existed has none. */
async function isAppendOnly(entity: string): Promise<boolean> {
  try {
    const mod: any = await import("./append-only-entities");
    return Boolean(mod?.isAppendOnly?.(entity));
  } catch {
    return false;
  }
}
import { encryptSensitive, decryptSensitive, mask, looksMasked } from "./sensitive-crypto";
// SEARCH-2 op:"search" — the manifest lists which `_search` tsvector columns
// each entity carries. Empty for apps with no `search: true` columns, so
// resolveSearch fast-paths to [] on the miss.
import { searchableColumnsFor } from "./searchable-columns";
// Embedding columns: filled from their source field on every write, stripped
// from every read, ranked by op:"similar". Empty manifest → all three no-op.
import { embeddingColumnsFor } from "./embedding-columns";
import { embedQuery, embedWrittenRow, stripEmbeddings } from "./embeddings";
// What to do with a column that names the acting user. Projected from the
// Blueprint's `security.ownershipRules`: a kind:"scope" column decides who may
// reach the row, a kind:"attribution" column only records who acted. Both are
// filled from the session on create; only the first filters. An entity the
// manifest does not mention is unscoped, because the Blueprint declared no
// rule for it — empty for apps that authorise by role alone, so
// scopeConditions() fast-paths to [].
import { ownershipRulesFor, type OwnershipRule } from "./ownership-rules";
import { appliesTo, reachesNothing } from "./ownership-roles";
import { recordEventSlug } from "./events/triggers";
import { keepRunning } from "./events/keep-alive";

/**
 * FK-label expansion. A list row only carries the FK id (a UUID), so a table that
 * binds a column to `memberId` shows a raw UUID. `fk-labels.json` (emitted at
 * generation from the registry) maps each entity's FK columns to their target
 * entity + label field; for every list we batch-resolve those ids to labels and
 * attach a companion `<fkProp>Label` (the real id stays for row actions). Absent /
 * malformed metadata → no expansion, never an error.
 */
type FkMeta = { targetEntity: string; labelField: string };
let _fkMap: Record<string, Record<string, FkMeta>> | null = null;
function fkMap(): Record<string, Record<string, FkMeta>> {
  if (_fkMap) return _fkMap;
  try {
    const p = path.join(process.cwd(), "src", "lib", "fk-labels.json");
    _fkMap = JSON.parse(fs.readFileSync(p, "utf8"));
  } catch {
    _fkMap = {};
  }
  return _fkMap!;
}

/**
 * A label is data the caller reads, so it is held to what the caller may read of the TARGET record: its ownership and
 * row-access scope ride in the lookup (a row they may not see gets no name, exactly like a record that is gone), a
 * sealed or masked label field comes back as the mask unless their role may unmask it, and a field their role may not
 * view is left out. Without this a ticket's `ownerIdLabel` read around every rule the owner entity enforces.
 * The lookups are batched: one query per TARGET entity, however many foreign keys point at it.
 */
async function attachFkLabels(entityName: string, entity: any, rows: any[], ctx: DataEngineContext = {}): Promise<void> {
  if (!rows || rows.length === 0) return;
  // P1-O11: opt-out for API consumers that don't want `<fkProp>Label` bloat.
  // Set FORGE_FK_LABELS=false to skip label expansion globally (raw ids only).
  // The label expansion still runs by default because table dataSources bind
  // to <fkProp>Label to avoid rendering bare UUIDs.
  if (process.env.FORGE_FK_LABELS === "false") return;
  const all = fkMap();
  // The map is emitted with several aliases per entity (lowercase name, slug,
  // plural slug). Try those; if the route used a friendly name we didn't predict
  // (e.g. "bookings" for ClassBooking), fall back to the entry whose FK columns
  // all exist on the row — an unambiguous shape match.
  let map = all[entityName]
    || all[String(entityName).toLowerCase()]
    || (entity?.slug ? all[entity.slug] : undefined);
  if (!map) {
    const sample = rows[0] || {};
    for (const candidate of Object.values(all)) {
      const props = Object.keys(candidate);
      if (props.length && props.every((k) => k in sample)) { map = candidate; break; }
    }
  }
  if (!map) return;
  // Group the foreign keys by the entity they point at: one lookup each.
  const byTarget = new Map<string, { target: any; props: Array<[string, string]> }>();
  for (const [fkProp, meta] of Object.entries(map)) {
    const target = getEntity(meta.targetEntity);
    if (!target || !(target.table as any).id || !(target.table as any)[meta.labelField]) continue;
    if (!rows.some((r) => r[fkProp])) continue;
    const group = byTarget.get(meta.targetEntity) ?? { target, props: [] };
    group.props.push([fkProp, meta.labelField]);
    byTarget.set(meta.targetEntity, group);
  }
  for (const [targetName, { target, props }] of byTarget) {
    const cols = target.table as any;
    const ids = Array.from(new Set(props.flatMap(([fkProp]) => rows.map((r) => r[fkProp]).filter(Boolean))));
    try {
      // The label fields, plus the sealed pair of one that is sensitive (the plain column of a sealed field is empty).
      const specs = sensitiveColumnsFor(targetName);
      const shape: Record<string, any> = { id: cols.id };
      for (const [, field] of props) {
        shape[field] = cols[field];
        if (specs[field]) for (const k of [`${field}_encrypted`, `${field}_mask`, ..._maskWhereColumns(specs[field])]) if (cols[k]) shape[k] = cols[k];
      }
      const where = allOf([inArray(cols.id, ids as any), ...await accessConditions(targetName, target, ctx, "read")])!;
      const found: any[] = await db.select(shape).from(target.table).where(where);
      const byId = new Map<string, Record<string, any>>();
      const labelReads: ReadAudit = [];
      const read: any[] = [];
      for (const f of found) read.push(await _maskOrUnmaskOnRead(targetName, { ...f }, ctx, labelReads));
      await _hideOnRows(target.table, read, ctx);
      for (const seen of read) {
        let visible: Record<string, any> = seen;
        try {
          const { filterFields } = await import("@/lib/rules");
          visible = await filterFields(targetName, seen, { role: ctx.user?.role }) as Record<string, any>;
        } catch {
          /* rules not available: the row as read */
        }
        byId.set(String(seen.id), visible);
      }
      await _flushReadAudit(labelReads);
      for (const [fkProp, field] of props) {
        for (const r of rows) {
          if (r[fkProp] != null) r[`${fkProp}Label`] = byId.get(String(r[fkProp]))?.[field] ?? "";
        }
      }
    } catch {
      /* best-effort — a lookup must never break the list */
    }
  }
}

// Types
export interface DataEngineContext {
  /** The acting user. `workspaceId` is read by a scope:"workspace" ownership
   *  rule; a session that does not carry one cannot reach workspace-scoped
   *  rows, which is the safe direction to fail. */
  user?: { id: string; role?: string; email?: string; workspaceId?: string; [column: string]: unknown };
  /** Slice-4: column names the request named in `?unmask=`. No longer needed
   *  to see a value: a role in the column's `readers` reads it unmasked, and
   *  every other role reads the mask, whatever the request asks. Kept so the
   *  route's parsing stays harmless. */
  unmaskColumns?: string[];
  /** A signed-out visitor's guest token (the `forge-guest` cookie): the rows
   *  a rule's `guestColumn` marks as theirs are reachable with it. */
  guest?: string;
  /** Why this change is made — required on the records the audit policy
   *  names (`X-Change-Reason` on the request). */
  reason?: string;
  /** Where the write came from, for the trail: `api` (default),
   *  `workflow:<id>`, `event:<type>`, `seed`, `smith`. */
  via?: string;
  /** The run a workflow's write belongs to. */
  runId?: string;
}

// ─── Slice-4 encrypt-at-rest helpers ─────────────────────────────────────

/** The masked form of a value held in the clear, by the manifest's mask kind. */
function _maskPlain(value: unknown, mask: SensitiveColumnSpec["mask"]): string | null {
  if (value === null || value === undefined || value === "") return null;
  const s = String(value);
  if (mask === "last4") return s.length > 4 ? "•".repeat(4) + s.slice(-4) : "•".repeat(s.length);
  if (mask === "phone") return s.length > 4 ? "•".repeat(Math.max(0, s.length - 4)) + s.slice(-4) : "•".repeat(s.length);
  if (mask === "email") {
    const at = s.indexOf("@");
    return at > 0 ? s[0] + "•••" + s.slice(at) : "•••";
  }
  return null; // "full": nothing of it is shown
}

/** True when the caller's role may unmask this column. Empty readers = nobody
 *  (masked-only, even for admins). "*" wildcard = any authenticated user. */
function _canReaderUnmask(spec: SensitiveColumnSpec, role: string | undefined): boolean {
  if (!spec.readers || spec.readers.length === 0) return false;
  if (spec.readers.includes("*")) return true;
  if (!role) return false;
  return spec.readers.includes(role);
}

/** The roles that read a column on their own rows only (`ownReaders`). Read
 *  loosely: a manifest from an older projection does not declare the key. */
function _ownReaders(spec: SensitiveColumnSpec): string[] {
  return (spec as { ownReaders?: string[] }).ownReaders ?? [];
}

/**
 * MASKED ON SOME ROWS ONLY (`maskWhere`). An employer's name is public on the
 * job board, and is the one thing a confidential employer must keep from it:
 * readers were per column, so the name was either masked for every employer
 * or shown for the confidential ones too (DITANS, 2026-12-24). A column with
 * `maskWhere` is masked only on the rows whose columns hold one of those
 * values; on every other row anyone reads it. Its readers (and its own
 * readers, on their own rows) read it on every row.
 */
type MaskWhere = Record<string, unknown>;
function _maskWhere(spec: SensitiveColumnSpec | undefined): MaskWhere | undefined {
  const w = (spec as { maskWhere?: MaskWhere } | undefined)?.maskWhere;
  return w && typeof w === "object" && Object.keys(w).length ? w : undefined;
}

/** Whether a row is one its column is masked on. A column with no
 *  `maskWhere` is masked on every row; a row read without one of the columns
 *  the condition names is treated as matching — it fails closed. */
function _maskedOnRow(spec: SensitiveColumnSpec, row: Record<string, any>): boolean {
  const where = _maskWhere(spec);
  if (!where) return true;
  return Object.entries(where).every(([field, want]) => {
    if (!(field in row)) return true;
    const v = row[field];
    const wants = Array.isArray(want) ? want : [want];
    return wants.some((w) => w === v || (v !== null && v !== undefined && String(w) === String(v)));
  });
}

/** The same test in SQL, for an expression that groups rows (a dimension):
 *  true on the rows the column is masked on. A column the table lacks makes
 *  every row masked. */
function _maskedOnRowSql(cols: any, where: MaskWhere): SQL {
  const each = Object.entries(where).map(([field, want]) => {
    const c = cols[field];
    if (c === undefined) return sql`true`;
    // WRITTEN IN, NOT BOUND. The expression is in SELECT and in GROUP BY, where
    // two bound parameters would read to Postgres as two different expressions
    // and it refuses the query. The values are the Blueprint's, never a person's.
    const wants = (Array.isArray(want) ? want : [want]).map((v) => sql.raw(_sqlLiteral(v)));
    return wants.length ? sql`${c} IN (${sql.join(wants, sql`, `)})` : sql`false`;
  });
  return each.length === 1 ? each[0] : (and(...each) as SQL);
}

/** A string, number or boolean as SQL text, for an expression that must read
 *  the same wherever it appears. */
function _sqlLiteral(v: unknown): string {
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "number" && Number.isFinite(v)) return String(v);
  return `'${String(v).replace(/'/g, "''")}'`;
}

/** The columns a read must also fetch so `maskWhere` can be decided per row. */
function _maskWhereColumns(spec: SensitiveColumnSpec | undefined): string[] {
  return Object.keys(_maskWhere(spec) ?? {});
}

/** A field as this reader may chart it — group, bucket, band, order or total
 *  by: a column masked on some rows reads as empty on those rows, for a reader
 *  who may not read it there. A reader of every row, or a column not masked by
 *  row, is the column itself. Every chart shape goes through here: grouping
 *  alone did, and the same column by month, in bands, or as a tile's maximum
 *  still read the hidden rows. */
function _asRead(entityName: string, cols: any, field: string, ctx: DataEngineContext, hides: HideRule[]): any {
  return _unlessHidden(hides, field, _asMasked(entityName, cols, field, ctx), cols[field]);
}

function _asMasked(entityName: string, cols: any, field: string, ctx: DataEngineContext): any {
  const spec = sensitiveColumnsFor(entityName)[field];
  const where = _maskWhere(spec);
  const col = cols[field];
  if (!spec || !where || col === undefined || _canReaderUnmask(spec, ctx.user?.role)) return col;
  // mapWith: the value is still decoded as the column's own (a date stays a date).
  return sql`CASE WHEN ${_maskedOnRowSql(cols, where)} THEN NULL ELSE ${col} END`.mapWith(col);
}

// ─── What the application hides from this reader ─────────────────────────
//
// A SECRET THAT HANGS ON ANOTHER RECORD. `maskWhere` reads the row's own
// columns; an application's copy of its employer's name is confidential because
// its JOB is, and only until the stage that job names. Each of DITANS's 66
// pages would have had to remember that, and /api/read and /api/data showed
// what a page left out (2026-12-27). The application answers once, in
// `src/lib/app-hooks/reads.ts`, with a condition in SQL, so the rows, the
// filters, the search, the order and the charts are all held to the one answer.

type HideRule = { when: SQL | true; fields: Record<string, unknown> };
const NOTHING_HIDDEN: HideRule[] = [];

/** The application's hook file, or null for an app without one. One that is
 *  there and does not load fails the read: what it hides is not known. */
async function _readsHook(): Promise<any | null> {
  try {
    return await import("@/lib/app-hooks/reads");
  } catch (e: any) {
    const missing = /MODULE_NOT_FOUND/.test(String(e?.code ?? "")) && /app-hooks\/reads|'@\/lib'/.test(String(e?.message ?? ""));
    if (missing) return null;
    throw e;
  }
}

/** What is hidden from this reader on `table`. A hook that throws, or answers
 *  what is not a rule, hides every field it could have. */
async function _hidesFor(table: PgTableWithColumns<any>, ctx: DataEngineContext): Promise<HideRule[]> {
  if (String(ctx.via ?? "").startsWith("workflow")) return NOTHING_HIDDEN;
  const hook = await _readsHook();
  const name = getTableName(table as any);
  const may: readonly string[] = hook?.HIDEABLE?.[name] ?? [];
  if (!may.length) return NOTHING_HIDDEN;
  try {
    const rules = await hook.hideOnRead(ctx.user ?? null, { table: name, columns: getTableColumns(table as any) });
    if (rules === null || rules === undefined) return NOTHING_HIDDEN;
    if (!Array.isArray(rules)) throw new Error("hideOnRead answers a list of rules, or null");
    for (const rule of rules) {
      if (!rule?.fields || typeof rule.fields !== "object") throw new Error("a rule names its fields");
      if (rule.when !== true && typeof (rule.when as any)?.getSQL !== "function") throw new Error("a rule's `when` is SQL, or true");
      const strange = Object.keys(rule.fields).find((f) => !may.includes(f) && !f.endsWith("Label"));
      if (strange) throw new Error(`${strange} is not listed in HIDEABLE.${name}`);
    }
    return rules;
  } catch (err) {
    console.error(`[app-hooks] hideOnRead failed for ${name}; ${may.join(", ")} read as empty:`, err);
    return [{ when: true, fields: Object.fromEntries(may.map((f) => [f, null])) }];
  }
}

/** True, in SQL, on the rows `field` is hidden on; null when it never is. An
 *  answer of NULL is hidden. */
function _hiddenSql(hides: HideRule[], field: string | undefined): SQL | null {
  const on = field ? hides.filter((h) => field in h.fields) : [];
  if (!on.length) return null;
  if (on.some((h) => h.when === true)) return sql`true`;
  return sql`(${sql.join(on.map((h) => sql`COALESCE((${h.when as SQL}), true)`), sql` OR `)})`;
}

/** `read` (of the column `col`), empty on the rows it is hidden on. */
function _unlessHidden(hides: HideRule[], field: string | undefined, read: any, col: any = read): any {
  const hidden = read === undefined ? null : _hiddenSql(hides, field);
  return hidden ? sql`CASE WHEN ${hidden} THEN NULL ELSE ${read} END`.mapWith(col) : read;
}

/** What keeps a condition on these fields from finding the rows they are
 *  hidden on: asking for the value would tell what it is. */
function _notHidden(hides: HideRule[], fields: Iterable<string | undefined>): SQL[] {
  const out: SQL[] = [];
  for (const f of new Set(fields)) {
    const hidden = _hiddenSql(hides, f);
    if (hidden) out.push(sql`NOT ${hidden}`);
  }
  return out;
}

/** The rows with what is hidden from this reader replaced, in place. One query
 *  for the lot; a row that cannot be asked about is hidden. */
async function _hideOnRows<T extends Record<string, any>>(
  table: PgTableWithColumns<any>, rows: T[], ctx: DataEngineContext, known?: HideRule[],
): Promise<T[]> {
  if (!rows.length) return rows;
  const hides = known ?? await _hidesFor(table, ctx);
  if (!hides.length) return rows;
  const cols = getTableColumns(table as any) as Record<string, any>;
  // Per rule, the ids it does NOT hide.
  const shown = hides.map(() => new Set<string>());
  const ids = [...new Set(rows.map((r) => r?.id).filter((id) => id !== null && id !== undefined))];
  if (cols.id && ids.length && hides.some((h) => h.when !== true)) {
    try {
      const shape: Record<string, any> = { id: cols.id };
      hides.forEach((h, i) => { if (h.when !== true) shape[`h${i}`] = sql`(${sql`COALESCE((${h.when}), true)`})`; });
      const found: any[] = await (_testDb ?? db).select(shape).from(table).where(inArray(cols.id, ids as any));
      for (const f of found) hides.forEach((_, i) => { if (f[`h${i}`] === false) shown[i].add(String(f.id)); });
    } catch (err) {
      console.error(`[app-hooks] what is hidden on ${getTableName(table as any)} could not be read; its fields read as empty:`, err);
      for (const s of shown) s.clear();
    }
  }
  for (const row of rows) {
    hides.forEach((h, i) => {
      if (shown[i].has(String(row?.id))) return;
      for (const [field, instead] of Object.entries(h.fields)) {
        if (field in cols && !(field in row)) continue;
        let value: unknown = instead;
        if (typeof instead === "function") {
          try { value = instead((row as any)[field], row); } catch { value = null; }
        }
        (row as any)[field] = value === undefined ? null : value;
        for (const beside of [`${field}_mask`, `${field}_encrypted`, `${field}_search`]) delete (row as any)[beside];
      }
    });
  }
  return rows;
}

/** Rows a platform route read itself (a person's notifications), with what the
 *  application hides from them replaced. */
export async function hideFromReader<T extends Record<string, any>>(
  table: PgTableWithColumns<any>, rows: T[], ctx: DataEngineContext,
): Promise<T[]> {
  return _hideOnRows(table, rows, ctx);
}

/** The least or greatest of a field as this reader may read it, decoded as the
 *  column's own: over an expression, drizzle would hand a date back as text. */
function _extreme(fn: "min" | "max", col: any, read: any): any {
  const e = fn === "min" ? min(read) : max(read);
  return read === col ? e : (e as any).mapWith(col);
}

/**
 * READERS OF THEIR OWN ROWS. A field's `ownReaders` see its value on the rows
 * that are theirs and the mask on every other row. Readers were roles alone,
 * so a value an organisation's admin must see on its own record was read by
 * the admins of every organisation: on DITANS anyone who signed up as an
 * employer or agency read the other organisations' signatory names, emails,
 * phones and licence files (2026-12-22).
 *
 * A row is the actor's own when a scope rule that applies to their role gives
 * it to them to change: an organisation's members under a "member" rule, the
 * owner under an "owner" rule, the workspace's people under "workspace". A
 * role exempt from every rule, or an entity with no scope rule, owns no row by
 * this test: "own" is never "every row".
 *
 * The rows of one read are asked about together, one query per entity: every
 * row's check is made before the read's first wait, and the batch runs after.
 */
const _ownBatches = new WeakMap<DataEngineContext, Map<string, { ids: Set<string>; result: Promise<Set<string>> }>>();

function _isOwnRow(entityName: string, id: unknown, ctx: DataEngineContext): Promise<boolean> {
  if (id === null || id === undefined || id === "" || !ctx.user?.id) return Promise.resolve(false);
  let pending = _ownBatches.get(ctx);
  if (!pending) {
    pending = new Map();
    _ownBatches.set(ctx, pending);
  }
  let batch = pending.get(entityName);
  if (!batch) {
    const ids = new Set<string>();
    const open = pending;
    const result = Promise.resolve().then(() => {
      open.delete(entityName);
      return _ownRowsAmong(entityName, [...ids], ctx);
    });
    batch = { ids, result };
    pending.set(entityName, batch);
  }
  batch.ids.add(String(id));
  return batch.result.then((own) => own.has(String(id)));
}

/** Which of `ids` are the actor's own rows of `entityName` (see _isOwnRow). */
async function _ownRowsAmong(entityName: string, ids: string[], ctx: DataEngineContext): Promise<Set<string>> {
  const entity = getEntity(entityName);
  const idCol = (entity?.table as any)?.id;
  const role = ctx.user?.role;
  if (!entity || idCol === undefined || ids.length === 0) return new Set();
  const applying = ownershipRulesFor(entityName).filter((r) =>
    r.kind !== "attribution" && appliesTo(r, role) && !(role && (r.unscopedRoles || []).includes(role)));
  if (applying.length === 0) return new Set();
  const conds = scopeConditions(entityName, entity, ctx, 0, "write");
  if (conds.length === 0) return new Set();
  try {
    const rows: any[] = await db.select({ id: idCol }).from(entity.table).where(allOf([inArray(idCol, ids as any), ...conds])!);
    return new Set(rows.map((r) => String(r.id)));
  } catch (e) {
    console.error(`[data-engine] could not tell which ${entityName} rows are the reader's own — masking them`, e);
    return new Set();
  }
}

/** Structured audit line for every unmask decision the runtime honours.
 *  We deliberately log to console (picked up by Next.js / Vercel / your
 *  log drain) rather than writing to a table here — persisting the audit
 *  event needs an app-specific `forge_audit` schema that Slice 4 does not
 *  ship. Wiring it into that table is a one-line addition later when the
 *  table exists (call db.insert(forgeAudit).values(payload)).
 *  TODO(sensitive-audit-table): persist to forge_audit when the audit
 *  service ships in a future slice. */
function _auditUnmask(entity: string, column: string, ctx: DataEngineContext): void {
  const payload = {
    event: "sensitive_unmask",
    entity,
    column,
    userId: ctx.user?.id ?? null,
    role: ctx.user?.role ?? null,
    timestamp: new Date().toISOString(),
  };
  // JSON on one line keeps this trivially grep-able + parseable by log
  // aggregators. `console.info` is chosen so a debug filter can drop it
  // in dev without losing warnings/errors.
  console.info("[sensitive-unmask]", JSON.stringify(payload));
}

// ─── Totals over sealed values ───────────────────────────────────────────
//
// A SEALED NUMBER IS TOTALLED HERE, NOT IN THE DATABASE. A sealed field's
// value lives only in `<field>_encrypted`; its plain column is empty. Every
// SUM(amount) a chart or a tile asked Postgres for came back NULL, and
// Personal Finance's twenty widgets over transaction amounts read 0 or NaN
// (pcn4owv7, 2026-10-14). The database cannot add ciphertexts, so a measure
// over a sealed field reads the rows it would have grouped — under the same
// access, filters and period — and the engine opens and folds them.

/** The column a sealed field's value is kept in, or null for a field the
 *  table keeps in the clear (or does not seal at all). */
function _sealedColumn(entityName: string, cols: any, field: string | undefined): any | null {
  if (!field || !sensitiveColumnsFor(entityName)[field]) return null;
  return cols?.[`${field}_encrypted`] ?? null;
}

/** The most rows one total over sealed values reads. */
const _SEALED_SCAN_ROWS = 50_000;

/** Sealed values opened as numbers for this reader: a role outside the
 *  field's `readers` gets nothing to total — as the empty plain column always
 *  gave it — and a value that is not a number counts as absent. */
async function _openSealedNumbers(
  entityName: string, field: string, blobs: unknown[], ctx: DataEngineContext,
): Promise<Array<number | null>> {
  const spec = sensitiveColumnsFor(entityName)[field];
  if (!spec || !_canReaderUnmask(spec, ctx.user?.role)) return blobs.map(() => null);
  if (blobs.length) {
    _auditUnmask(entityName, field, ctx);
    if (regulated()) {
      await recordAudit(db, { action: "read_sensitive", entity: entityName, entityId: null, changed: [field],
        actor: actorOf(ctx.user, ctx.guest), via: ctx.via ?? "api" }).catch((e: unknown) =>
          console.warn("[audit] a sensitive total could not be recorded:", e));
    }
  }
  return Promise.all(blobs.map(async (b) => {
    if (b === null || b === undefined || b === "") return null;
    try {
      const n = Number(await decryptSensitive(String(b)));
      return Number.isFinite(n) ? n : null;
    } catch {
      return null;
    }
  }));
}

/** An aggregate over values, as SQL computes it: absent values ignored, a
 *  sum of nothing 0, any other fold of nothing null. */
function _fold(fn: string, values: unknown[]): number | null {
  const present = values.filter((v) => v !== null && v !== undefined);
  if (fn === "count") return present.length;
  if (fn === "count_distinct" || fn === "countDistinct") return new Set(present.map(String)).size;
  const nums = present.map(Number).filter(Number.isFinite);
  if (fn === "sum") return nums.reduce((a, b) => a + b, 0);
  if (!nums.length) return null;
  if (fn === "avg") return nums.reduce((a, b) => a + b, 0) / nums.length;
  if (fn === "median") {
    const sorted = [...nums].sort((a, b) => a - b);
    const mid = Math.floor(sorted.length / 2);
    return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
  }
  return fn === "min" ? Math.min(...nums) : Math.max(...nums);
}

/** A row as the trail keeps it: every sensitive value as its mask, never
 *  the plaintext or the ciphertext. */
export function _snapshotForAudit(entityName: string, row: Record<string, any> | null | undefined): Record<string, any> | null {
  if (!row || typeof row !== "object") return null;
  const specs = sensitiveColumnsFor(entityName);
  const out: Record<string, any> = { ...row };
  for (const col of Object.keys(specs)) {
    const encKey = `${col}_encrypted`;
    const maskKey = `${col}_mask`;
    if (encKey in out) delete out[encKey];
    if (col in out && out[col] != null) out[col] = out[maskKey] ?? _maskPlain(out[col], specs[col].mask);
  }
  return out;
}

/** The change to `entity` needs a reason the request did not carry. */
async function _requireReason(entityName: string, ctx: DataEngineContext): Promise<void> {
  await auditReady();
  if (!auditOn() || !reasonRequired(entityName)) return;
  if (!String(ctx.reason ?? "").trim()) {
    throw new ValidationError([`A reason is required to change a ${entityName}: say why (X-Change-Reason).`]);
  }
}

/** Write path: convert every plaintext sensitive value in `data` into the
 *  encrypted + mask column pair the DB actually holds. Idempotent — a
 *  round-tripped masked value (edit form submitted unchanged) is skipped,
 *  never re-encrypted as if it were fresh plaintext. */
async function _encryptSensitiveOnWrite(
  entityName: string,
  data: Record<string, any>,
): Promise<void> {
  const specs = sensitiveColumnsFor(entityName);
  const keys = Object.keys(specs);
  if (keys.length === 0) return;   // no sensitive columns — fast path.
  // A GUEST COLUMN IS A KEY, NOT A SECRET TO HIDE IN THE TABLE: rows are found
  // by it, so it is stored as it is. TCommerce marked its cart's guestToken
  // sensitive; encrypted, it would match no visitor ever again.
  const guestCols = new Set(ownershipRulesFor(entityName).map((r) => r.guestColumn).filter(Boolean));
  // SEALED ONLY WHERE THE TABLE HOLDS THE SEAL. A field the table keeps in
  // the clear (a sign-in email, a column rows are found by, an app built
  // before its fields were sealed) was "sealed" into columns that did not
  // exist and its value dropped: a create through the data API lost it, an
  // edit changed nothing (60v142ju, 2026-10-12). It stays as written now, and
  // is masked when read.
  const tbl: any = getEntity(entityName)?.table;
  for (const col of keys) {
    if (!(col in data) || guestCols.has(col)) continue;
    // AND ONLY WHERE THE TABLE IS KNOWN. Sign-up sealed before the record
    // types were registered, the table was not found, and a new person's email
    // went into columns the table does not have: every sign-up failed with
    // `null value in column "email"` (DITANS, found by Smith's newcomers check,
    // 2026-11-02). An unknown table leaves the value as written.
    if (!tbl || !(`${col}_encrypted` in tbl)) continue;
    const raw = data[col];
    // Empty / undefined = "keep existing" on update, "no value" on create.
    // Either way, we must not overwrite _encrypted / _mask with an empty
    // encrypt (which would blow away the existing sensitive value silently).
    if (raw === undefined || raw === null || raw === "") {
      delete data[col];
      continue;
    }
    // Round-tripped masked value from an edit form → treat as "no change".
    if (looksMasked(raw)) {
      delete data[col];
      continue;
    }
    const spec = specs[col];
    const str = String(raw);
    data[`${col}_encrypted`] = await encryptSensitive(str);
    data[`${col}_mask`] = mask(str, spec.mask);
    delete data[col];  // the plaintext key is never persisted.
  }
}

/** The same seal, for a writer outside the engine (a process step, the
 *  seeder): plain sensitive values become their `_encrypted` + `_mask` pair,
 *  in place. Returns the plain values it took out, for the caller's own use. */
export async function sealSensitive(entityName: string, data: Record<string, any>): Promise<Record<string, unknown>> {
  const specs = sensitiveColumnsFor(entityName);
  const plain: Record<string, unknown> = {};
  for (const col of Object.keys(specs)) if (col in data) plain[col] = data[col];
  await _encryptSensitiveOnWrite(entityName, data);
  return plain;
}

/** Read path: for every sensitive column on this entity, replace the
 *  `_encrypted` blob with EITHER the decrypted plaintext (when the reader's
 *  role is one of the column's `readers`) OR the pre-computed `_mask` value
 *  (everyone else). The `_encrypted` blob itself is ALWAYS stripped from the
 *  response — nothing gains from exposing a ciphertext the client can't do
 *  anything with.
 *
 *  A READER SEES WHAT THEY MAY READ, WITHOUT ASKING. The value used to be
 *  decrypted only when the request also named the column in `?unmask=`, and
 *  no page the build writes ever asks: Personal Finance's Consumer — the one
 *  role allowed to read a transaction's amount — got "••••••••" for every
 *  amount, and every page that showed one printed ₹NaN (pcn4owv7, 2026-10-14).
 *  `readers` is the decision; the mask is for the roles it leaves out.
 */
/**
 * THE SIGN-IN'S OWN COLUMNS ARE NOT DATA. The platform's users table carries
 * the password hash, the digests of codes in flight, the sign-in pause and
 * the list of a person's sessions (`lib/sign-in-guard.ts`); none of it
 * leaves the engine, whatever the manifest says, and no write through it sets
 * them. `GET /api/data/users` answered any signed-in person with every
 * account's bcrypt hash and code digest (DITANS, 2026-11-12). A role's own
 * sign-in rules (2026-12-08) add the authenticator's sealed secret, its
 * backup-code digests and last step, and the browsers a person is known on.
 */
const SIGN_IN_COLUMNS = ["password", "passwordHash", "emailCodeHash", "emailCodeExpiresAt", "emailCodeSentAt", "emailCodeAttempts",
  "signInCodeHash", "signInCodeFor", "signInCodeExpiresAt", "signInCodeSentAt", "signInCodeAttempts",
  "failedSignIns", "signInPausedUntil", "signedInDevices", "sessionVersion",
  "authenticatorSecret", "authenticatorBackupCodes", "authenticatorLastStep", "authenticatorFailures", "knownDevices"];
/** Written only by the sign-in routes: two-step and the authenticator go on or off with a code, and
 *  a sign-in says when it was. Read freely: an administrator's list may show them. */
const SIGN_IN_WRITTEN_ONLY = [...SIGN_IN_COLUMNS, "twoStep", "authenticatorOn", "lastSignInAt"];
function isUsersTable(entityName: string): boolean {
  const t = getEntity(entityName)?.table;
  return (t ? getTableName(t as any) : entityName) === "users";
}
function withoutSignInColumns(entityName: string, data: Record<string, any>): void {
  if (data && isUsersTable(entityName)) for (const c of SIGN_IN_WRITTEN_ONLY) delete data[c];
}

// ── WHAT A READ SAW, WRITTEN ONCE (17 Nov 2026) ─────────────────────────────
// A regulated app records every sensitive value a reader may see. It used to write
// one audit entry per field per row, each taking the chain's lock in turn: a screen
// of fifty guests wrote three hundred entries one by one and took a minute. Now a
// row's fields make ONE entry, and the rows of one read are written together.
type ReadAudit = AuditEntry[];
async function _flushReadAudit(sink: ReadAudit): Promise<void> {
  if (!sink.length) return;
  await recordAuditMany(db, sink.splice(0, sink.length)).catch((e: unknown) =>
    console.warn("[audit] sensitive reads could not be recorded:", e));
}

async function _maskOrUnmaskOnRead<T extends Record<string, any>>(
  entityName: string,
  record: T,
  ctx: DataEngineContext,
  sink?: ReadAudit,
): Promise<T> {
  // Every read passes through here, so this is also where the vectors leave
  // the row: they are the engine's to rank by, not anyone's to read.
  if (record != null) {
    const t = getEntity(entityName)?.table;
    stripEmbeddings(t ? getTableName(t as any) : entityName, record);
    if ((t ? getTableName(t as any) : entityName) === "users") for (const c of SIGN_IN_COLUMNS) delete (record as any)[c];
  }
  const specs = sensitiveColumnsFor(entityName);
  const keys = Object.keys(specs);
  if (keys.length === 0 || record == null) return record;
  // Asked once per row, and only when one of its columns is read by this
  // role on its own rows alone — asked before this read's first wait, so the
  // rows of one list are answered by one query.
  const role = ctx.user?.role;
  const ownAsked = !!role && keys.some((c) => !_canReaderUnmask(specs[c], role) && _ownReaders(specs[c]).includes(role));
  const own = ownAsked ? await _isOwnRow(entityName, (record as any).id, ctx) : false;
  const seen: string[] = [];
  for (const col of keys) {
    const spec = specs[col];
    const encKey = `${col}_encrypted`;
    const maskKey = `${col}_mask`;
    const allowed = _canReaderUnmask(spec, role) || (own && !!role && _ownReaders(spec).includes(role))
      || !_maskedOnRow(spec, record);
    // A ROW NOT SEALED YET IS STILL HELD IN THE CLEAR. Sign-up wrote a new
    // professional's name in the plain column and the seal pass only runs at
    // the next start; this read took the empty `_encrypted` and returned
    // null, so every new account had no name — the CV builder crashed on
    // `fullName.split` and onboarding showed the name field empty (DITANS
    // QA, 2026-11-02). A plain value with no seal beside it is read as one.
    const unsealed = record[encKey] == null && record[col] != null && record[col] !== "";
    if (unsealed) delete (record as any)[encKey];
    if (unsealed || (!(encKey in record) && !(maskKey in record))) {
      // STORED IN THE CLEAR, STILL SENSITIVE. A column the manifest names
      // but that was written without the encrypt-at-rest siblings — the
      // platform's bcrypt `password`, a row loaded by SQL — used to fall
      // through here untouched, and `GET /api/data/users` answered every
      // caller with the hash. The manifest is the rule, not the siblings:
      // the value leaves the engine masked unless this caller may unmask.
      if (col in record && !allowed) {
        (record as any)[col] = _maskPlain((record as any)[col], spec.mask);
      } else if (col in record && allowed && regulated()) {
        // LOOKING IS ON THE RECORD here too: a value held in the clear (a
        // seeded row) was shown unmasked and nothing was written, so the
        // trail of a regulated app missed every such read (60v142ju).
        seen.push(col);
      }
      continue;
    }
    let display: string | null;
    if (allowed) {
      // Honour the unmask — decrypt the blob. A decrypt failure (tampered
      // ciphertext, key rotated without re-encrypt) surfaces the masked
      // value rather than throwing; the audit line is still emitted so
      // the incident is visible in logs.
      const blob = record[encKey];
      _auditUnmask(entityName, col, ctx);
      // LOOKING IS ON THE RECORD: who saw which column of which row.
      if (regulated()) seen.push(col);
      try {
        display = blob ? await decryptSensitive(String(blob)) : null;
      } catch (e) {
        console.error("[sensitive-unmask] decrypt failed", { entity: entityName, col, e });
        display = record[maskKey] ?? null;
      }
    } else {
      display = record[maskKey] ?? null;
    }
    (record as any)[col] = display;
    // Never leak the ciphertext downstream. Keep `_mask` around — some
    // callers (a Table cell that shows the mask + an eye toggle to
    // request unmask on-demand) rely on the field being labelled as such.
    delete (record as any)[encKey];
  }
  if (seen.length) {
    const entry: AuditEntry = { action: "read_sensitive", entity: entityName,
      entityId: (record as any)?.id != null ? String((record as any).id) : null, changed: seen,
      actor: actorOf(ctx.user, ctx.guest), via: ctx.via ?? "api" };
    if (sink) sink.push(entry);
    else await _flushReadAudit([entry]);
  }
  return record;
}


// ─── The reader in a filter ──────────────────────────────────────────────

/** Matches no row: a well-formed id nothing has. */
const NO_READER = "00000000-0000-0000-0000-000000000000";

/** A filter with `$user.id` read as the person reading — the same sentinel a
 *  workflow step writes. "My children by gender" is a widget filter on the
 *  parent's own id; sent to the database as the literal text it failed on
 *  every uuid column, and the chart was empty (aszjcc2k, 2026-09-27). With no
 *  one signed in it matches nothing, never everything. */
export function withReader(
  filter: Record<string, any> | undefined | null,
  ctx: DataEngineContext,
  table?: Record<string, any>,
): Record<string, any> {
  const out: Record<string, any> = {};
  for (const [k, v] of Object.entries(filter || {})) {
    const value = v === "$user.id" ? (ctx?.user?.id ?? NO_READER)
      : v === "$user.email" ? ((ctx?.user as { email?: string } | undefined)?.email ?? NO_READER) : v;
    out[k] = table ? asColumnValue(table[k], value) : value;
  }
  return out;
}

/**
 * A FILTER VALUE IN THE COLUMN'S OWN TYPE. A filter arrives as text — the
 * SDK's `where` is stringified on its way here and a query string is text —
 * and the Postgres driver writes a yes/no parameter as `x === true ? 't' :
 * 'f'`, so the TEXT "true" became false. `where: { isActive: true }` listed
 * exactly the inactive products on both live shops, TCommerce and ToroCommerce
 * (forge-v3, 2026-10-07). Yes/no and number columns take their own type;
 * anything else is left as it came.
 */
export function asColumnValue(col: any, value: unknown): unknown {
  if (typeof value !== "string" || !col) return value;
  const kind = String(col.columnType || col.dataType || "").toLowerCase();
  if (kind.includes("boolean")) {
    const v = value.trim().toLowerCase();
    if (v === "true" || v === "1" || v === "t" || v === "yes") return true;
    if (v === "false" || v === "0" || v === "f" || v === "no") return false;
    return value;
  }
  if (col.dataType === "number" && /^\s*-?\d+(\.\d+)?\s*$/.test(value)) return Number(value);
  return value;
}


// ─── Row-level scoping ───────────────────────────────────────────────────

/** The actor value a rule compares against, or undefined when we have none. */
function actorValue(rule: OwnershipRule, ctx: DataEngineContext): unknown {
  // THE RULE SAYS WHICH USERS COLUMN IS THE WORKSPACE. `actorColumn` names it
  // (homePropertyId, organisationId); the session carries the user's row, so
  // the value is read off it. A rule without one falls back to the session's
  // `workspaceId`, which a session may still not carry — the safe direction.
  const user = ctx.user as Record<string, unknown> | undefined;
  // IN AN APPLICATION OF SEVERAL ORGANISATIONS the workspace is the one the
  // person acts in (`activeOrgId`, from their membership); a rule naming an
  // `actorColumn` reads that column of the users row instead.
  let v: unknown = rule.scope === "workspace"
    ? (rule.actorColumn ? user?.[rule.actorColumn] : (user?.activeOrgId ?? user?.workspaceId))
    : ctx.user?.id;
  // SEVERAL WORKSPACES. An `actorColumn` that holds a list — the properties a
  // person is assigned to — is the set of workspaces they reach, stored as a
  // list or as its JSON text. An empty list reaches nothing (fails closed).
  if (typeof v === "string" && v.trim().startsWith("[")) {
    try { v = JSON.parse(v); } catch { /* a value that only looks like a list */ }
  }
  if (Array.isArray(v)) {
    const many = v.filter((x) => x !== null && x !== undefined && x !== "");
    return many.length ? many : undefined;
  }
  return v === undefined || v === null || v === "" ? undefined : v;
}

/**
 * WHERE A "member" RULE READS WHO BELONGS: the membership table, its
 * organisation column and the column naming the person. `null` when the
 * Blueprint and the schema have drifted, which fails closed like a missing
 * column.
 */
function memberSource(rule: OwnershipRule): { table: PgTableWithColumns<any>; org: any; who: any; byEmail: boolean } | null {
  const members = rule.members ? getEntity(rule.members) : undefined;
  const t = members?.table as any;
  const org = rule.memberColumn ? t?.[rule.memberColumn] : undefined;
  const who = rule.memberUserColumn ? t?.[rule.memberUserColumn]
    : rule.memberEmailColumn ? t?.[rule.memberEmailColumn] : undefined;
  if (!members || org === undefined || who === undefined) {
    console.error(
      `[data-engine] a member rule reads ${rule.members}.${rule.memberColumn} by ` +
      `${rule.memberUserColumn ?? rule.memberEmailColumn}, which the schema does not carry — ` +
      `returning no rows rather than every row.`,
    );
    return null;
  }
  return { table: members.table, org, who, byEmail: !rule.memberUserColumn };
}

/** The actor's own membership rows: by their sign-in email (any case) or their
 *  id. `null` with nobody signed in — a visitor belongs to no organisation. */
function memberMatch(src: { who: any; byEmail: boolean }, ctx: DataEngineContext): SQL | null {
  const user = ctx.user as { id?: unknown; email?: unknown } | undefined;
  if (src.byEmail) {
    const email = typeof user?.email === "string" ? user.email.trim() : "";
    return email ? sql`lower(${src.who}) = lower(${email})` : null;
  }
  return user?.id ? eq(src.who, user.id as any) : null;
}

/** The organisations the actor is a member of, under a "member" rule. */
async function memberOrganisations(rule: OwnershipRule, ctx: DataEngineContext): Promise<string[]> {
  const src = memberSource(rule);
  const match = src ? memberMatch(src, ctx) : null;
  if (!src || !match) return [];
  const rows = await db.select({ v: src.org }).from(src.table).where(match);
  return [...new Set(rows.map((r: any) => r.v).filter((v: unknown) => v !== null && v !== undefined && v !== "").map(String))];
}

/**
 * A FOUNDING MEMBER. Whoever registers an organisation is its first member
 * before they are anyone's member: their membership row names an
 * organisation they do not yet belong to. It is admitted while that
 * organisation has no member at all — never into one that has.
 */
async function foundsOrganisation(rule: OwnershipRule, entity: { table: PgTableWithColumns<any> }, value: unknown): Promise<boolean> {
  const src = memberSource(rule);
  if (!src || src.table !== entity.table) return false;
  const [any] = await db.select({ v: src.org }).from(src.table).where(eq(src.org, value as any)).limit(1);
  return !any;
}

/**
 * The WHERE conditions that limit `entityName` to the rows this actor may reach.
 *
 * Every read and every write funnels through this engine: the catch-all API
 * route calls it, and so does the server render, directly, without passing
 * through that route. That is why the predicate is built here rather than in a
 * route handler — a control on the route would leave every server-rendered
 * list, KPI tile and chart unscoped, which is a longer way of saying unscoped.
 *
 * Only kind:"scope" rules produce a predicate. A kind:"attribution" column
 * records WHO ACTED, not who may look: an ATS fills `createdByUserId` on every
 * candidate and still means every recruiter to see every row, so filtering on
 * it would narrow an application designed to be shared. Both kinds are still
 * filled from the session in create() — the difference is only whether the
 * column also gates reads.
 *
 * Returns [] when the Blueprint declared no scoping rule for the entity. That
 * is the correct answer for an application authorised by role rather than by
 * record, and it is why nothing here infers a rule from a column name.
 *
 * Returns a false predicate — matching nothing — when a rule EXISTS but cannot
 * be applied: no actor on the context, or a column the table does not carry.
 * Both mean the Blueprint and the schema have drifted, and a scoped entity that
 * quietly reverts to unscoped is the failure this whole function exists to
 * prevent, so it fails closed and says so.
 */
function scopeConditions(
  entityName: string,
  entity: { table: PgTableWithColumns<any> },
  ctx: DataEngineContext,
  depth = 0,
  op: "read" | "write" = "write",
): SQL[] {
  // Tested for "not attribution" rather than "is scope" deliberately: a
  // manifest from an older projection carries no `kind`, and the safe reading
  // of a missing one is that the column scopes.
  const rules: OwnershipRule[] = ownershipRulesFor(entityName)
    .filter((r) => r.kind !== "attribution");
  if (rules.length === 0) return [];
  const role = ctx.user?.role;
  const cols = entity.table as any;
  const conds: SQL[] = [];
  // RULES ADDRESSED TO ROLES. An order is a customer's by `customerId`, a restaurant's by `restaurantId` and the driver's by
  // `driverId`: three rules on one entity, each applying to its own role. A person in none of those roles reaches nothing.
  // A rule that lets everyone READ (a menu, a catalogue) shuts nobody out of reading; it still binds who may write.
  if (reachesNothing(rules.filter((r) => !(op === "read" && r.reads === "everyone")), role)) return [sql`false`];
  for (const rule of rules) {
    if (!appliesTo(rule, role)) continue;
    // EVERYONE READS, THE OWNER WRITES. A catalogue is browsed by visitors
    // who hold no role at all; scoped to its vendor, a marketplace showed a
    // guest no products and every category "0 products" (Ecom L1,
    // 2026-10-11). `reads: "everyone"` lifts the rule from reads only.
    // A VISITOR READS WHAT IS PUBLISHED (`visitorsWhere`). A rule that lifts for
    // visitors lifted for every row: DITANS's public job board is "visitors",
    // and a signed-out read of a job by id returned drafts, internal jobs and
    // their agency fees (2026-12-24). Named states keep a visitor to them.
    // Read loosely: rules projected before the key existed do not declare it.
    const visitorsWhere = (rule as { visitorsWhere?: Record<string, unknown> }).visitorsWhere;
    if (op === "read" && !ctx.user?.id && (rule.reads === "everyone" || rule.reads === "visitors")
        && visitorsWhere && Object.keys(visitorsWhere).length) {
      conds.push(_statesCondition(entityName, cols, visitorsWhere, "visitorsWhere"));
      continue;
    }
    if (op === "read" && rule.reads === "everyone") continue;
    // A PUBLIC LISTING IN A SCOPED WORKSPACE. DITANS's job board is browsed
    // signed out, while an employer's workspace lists only its own jobs; scoped
    // to members alone, the public board showed no job at all (2026-11-03).
    if (op === "read" && rule.reads === "visitors" && !ctx.user?.id) continue;
    // AN EXEMPT ROLE THAT STILL READS ONLY SOME ROWS (`readsFor`). DITANS's
    // candidates were exempt from the organisation scope on jobs so they could
    // browse the board, and so read every job: drafts, confidential ones,
    // agency fees (2026-12-17). For reads they reach the rows in the states the
    // rule names and the rows one of their own records points at; their writes
    // keep the exemption (the processes that act on a job for them still run).
    // A PROCESS ACTING FOR THEM KEEPS IT. A candidate's Submit Application
    // looks up the employer's hiring people to tell them; narrowed to the
    // people a candidate's own records name, it would tell no one (DITANS,
    // 2026-12-24). A process's reads go back to no one but its own steps —
    // its reply is a receipt — so `readsFor` narrows what a person reads, and
    // a process acting for them reads as their role's exemption allows.
    const inProcess = String(ctx.via ?? "").startsWith("workflow");
    const narrowed = op === "read" && role && !inProcess ? rule.readsFor?.[role] : undefined;
    if (narrowed) {
      conds.push(readsForCondition(entityName, cols, narrowed, ctx, depth));
      continue;
    }
    if (role && (rule.unscopedRoles || []).includes(role)) continue;
    const col = cols[rule.column];
    if (col === undefined) {
      console.error(
        `[data-engine] ownership rule for ${entityName} names column ` +
        `"${rule.column}", which the table does not carry — returning no rows ` +
        `rather than every row.`,
      );
      conds.push(sql`false`);
      continue;
    }
    if (rule.through) {
      // OWNED THROUGH ANOTHER RECORD. An appointment is a parent's because its
      // child is: `childId` must be one of the children this actor reaches
      // under Child's own rule. A target the actor reaches unscoped (no rule,
      // or a role the rule exempts) adds nothing.
      const inner = throughConditions(rule, ctx, depth, op);
      if (inner === null) {
        conds.push(sql`false`);
        continue;
      }
      if (inner.where) conds.push(inArray(col, db.select({ id: inner.id }).from(inner.table).where(inner.where)));
      continue;
    }
    if (rule.scope === "member") {
      // AN ORGANISATION'S ROWS ARE ITS MEMBERS'. The row's organisation must be
      // one the actor has a membership row in; someone in none reaches none —
      // a new employer's Home listed every organisation's offers (DITANS QA
      // D-59, 2026-11-02).
      const src = memberSource(rule);
      const match = src ? memberMatch(src, ctx) : null;
      if (!src || !match) {
        conds.push(sql`false`);
        continue;
      }
      // ONE ID, TWO TYPES. DITANS's jobs keep the organisation as text and
      // its memberships as a uuid; compared as they are, Postgres refused
      // (`text = uuid`) and every employer's job list was an error. Columns
      // of different types are compared as text.
      const differ = String(col?.columnType ?? "") !== String(src.org?.columnType ?? "");
      const mine = db.select({ v: differ ? sql`${src.org}::text` : src.org }).from(src.table).where(match);
      conds.push(inArray(differ ? sql`${col}::text` : col, mine));
      continue;
    }
    const actor = actorValue(rule, ctx);
    // A VISITOR'S OWN GUEST ROWS. A rule with a `guestColumn` also admits the
    // rows carrying this visitor's guest token — before they sign in (a
    // guest's cart has no customer yet) and after (the cart they filled as a
    // guest is still theirs). TCommerce's guests added to a bag they could
    // never read back (2026-10-06).
    const guestCol = rule.guestColumn ? cols[rule.guestColumn] : undefined;
    const guest = guestCol !== undefined && ctx.guest ? eq(guestCol, ctx.guest as any) : undefined;
    if (actor === undefined) {
      conds.push(guest ?? sql`false`);
      continue;
    }
    // A person of several workspaces reaches a row in any of them; compared
    // with `=` a list matched nothing, and Refund And Chargeback's staff, each
    // assigned a list of properties, saw no case at all (pah7lhfz, 2026-10-21).
    let mine = Array.isArray(actor) ? inArray(col, actor as any[]) : eq(col, actor as any);
    // WORK OFFERED BEFORE IT IS HELD. A ride request is offered to every driver until one takes it: reads reach the
    // rows that are mine AND the rows nobody holds yet; once held, only the holder reads it. A WORKFLOW may also
    // claim a row nobody holds (its own steps check who may take it: "accept ride"); a direct write over the data API
    // stays mine only, so nobody can reach into a request that is not theirs.
    // ONLY THE UNCLAIMED ROWS IN THESE STATES (`unclaimedWhere`): a driver reads an order nobody holds once it is READY for
    // pickup, not while it is only placed or being cooked — those carry a customer's name, number and address that no driver
    // has any business with yet (Zomato, 2026-11-16: every driver read every unclaimed order in every state).
    const unclaimedStates = rule.unclaimedWhere
      ? Object.entries(rule.unclaimedWhere).map(([field, want]) => {
          const c = cols[field];
          return c === undefined ? sql`false` : inArray(c, (Array.isArray(want) ? want : [want]) as any[]); // a missing column fails closed
        })
      : undefined;
    if (rule.readsUnclaimed === true && (op === "read" || String(ctx.via ?? "").startsWith("workflow"))) mine = or(mine, unclaimedStates ? and(isNull(col), ...unclaimedStates) : isNull(col)) as SQL;
    conds.push(guest ? (or(mine, guest) as SQL) : mine);
  }
  return conds;
}

/** The rows whose columns each hold one of the named values. A column the
 *  table does not carry matches nothing: it fails closed, and says so. */
function _statesCondition(entityName: string, cols: any, where: Record<string, unknown>, label: string): SQL {
  const each = Object.entries(where).map(([field, want]) => {
    const c = cols[field];
    if (c === undefined) {
      console.error(`[data-engine] ${label} on ${entityName} names "${field}", which the table does not carry.`);
      return sql`false`;
    }
    return inArray(c, (Array.isArray(want) ? want : [want]) as any[]);
  });
  return each.length === 1 ? each[0] : (and(...each) as SQL);
}

/**
 * The rows a `readsFor` entry lets its role read: those in the named states, or
 * pointed at by a record that is this person's under that record's own rule. A
 * pointing record the person reaches unscoped (no rule, or a role it exempts)
 * makes nothing theirs; a column a table lacks, or a record the engine does not
 * know, adds nothing. With nothing left the role reads no row — it fails closed.
 */
function readsForCondition(
  entityName: string,
  cols: any,
  spec: NonNullable<OwnershipRule["readsFor"]>[string],
  ctx: DataEngineContext,
  depth: number,
): SQL {
  const parts: SQL[] = [];
  if (Object.keys(spec.where ?? {}).length) parts.push(_statesCondition(entityName, cols, spec.where!, "readsFor"));
  const idCol = cols.id;
  for (const ref of depth < 3 && idCol !== undefined ? spec.referencedBy ?? [] : []) {
    const target = getEntity(ref.table);
    const refCol = (target?.table as any)?.[ref.column];
    if (!target || refCol === undefined) {
      console.error(`[data-engine] readsFor on ${entityName} reaches ${ref.table}.${ref.column}, which the engine does not know.`);
      continue;
    }
    const mine = allOf(scopeConditions(ref.table, target, ctx, depth + 1, "read"));
    if (!mine) continue;
    // ONE ID, TWO TYPES: compared as text where the columns' types differ.
    const differ = String(idCol?.columnType ?? "") !== String(refCol?.columnType ?? "");
    const pointed = db.select({ v: differ ? sql`${refCol}::text` : refCol }).from(target.table).where(mine);
    parts.push(inArray(differ ? sql`${idCol}::text` : idCol, pointed));
  }
  if (!parts.length) return sql`false`;
  return parts.length === 1 ? parts[0] : (or(...parts) as SQL);
}

/**
 * What reaching a `through` rule's target means for this actor: the target's
 * table, its id column and the WHERE its own scope rules give — `where`
 * undefined when the actor reaches every row of it. `null` when the target
 * cannot be resolved (or the chain runs deeper than any real ownership does),
 * which fails closed like a missing column.
 */
function throughConditions(
  rule: OwnershipRule,
  ctx: DataEngineContext,
  depth: number,
  op: "read" | "write" = "write",
): { table: PgTableWithColumns<any>; id: any; where: SQL | undefined } | null {
  const target = depth < 3 && rule.through ? getEntity(rule.through) : undefined;
  const id = (target?.table as any)?.id;
  if (!target || id === undefined) {
    console.error(
      `[data-engine] ownership rule reaches ${rule.through} through "${rule.column}", ` +
      `which is not a record the engine knows — returning no rows rather than every row.`,
    );
    return null;
  }
  return { table: target.table, id, where: allOf(scopeConditions(rule.through!, target, ctx, depth + 1, op)) };
}

/**
 * A row written with a `through` column must point at a record the actor
 * reaches: a parent books for their own child, not for anyone's. Reads are
 * already narrowed by scopeConditions; this is the write side of the same rule.
 */
async function assertReachableThrough(
  entityName: string,
  data: Record<string, any>,
  ctx: DataEngineContext,
): Promise<void> {
  for (const rule of ownershipRulesFor(entityName)) {
    if (!rule.through || rule.kind === "attribution") continue;
    if (!appliesTo(rule, ctx.user?.role)) continue;
    if (ctx.user?.role && (rule.unscopedRoles || []).includes(ctx.user.role)) continue;
    const value = data[rule.column];
    if (value === undefined || value === null || value === "") continue;
    const inner = throughConditions(rule, ctx, 0);
    if (inner && !inner.where) continue;
    const hit = inner
      ? await db.select({ id: inner.id }).from(inner.table).where(and(eq(inner.id, value), inner.where!)).limit(1)
      : [];
    if (!hit.length) {
      throw new ValidationError([`That ${String(rule.through).toLowerCase()} is not one of yours.`]);
    }
  }
}

/**
 * The conditions contributed by `row_access` rules — the configurable half.
 *
 * `scopeConditions` above covers what the Blueprint declares structurally: a
 * column that equals the actor. This covers what somebody authored in the
 * rules builder, which is where a rule with a shape nobody anticipated belongs
 * — "readable while it is at offer stage and still active, or where this
 * manager recorded the decision" is not an ownership column, and hard-coding a
 * predicate for it would make the next such rule another code change.
 *
 * Each rule is a GRANT, and grants union: an actor reaches a row if ANY rule
 * addressed to them admits it. A model with rules but none addressed to this
 * actor yields FALSE — the same fail-closed reading `canAccessField` uses, so
 * a role is never handed every row by having been left out.
 *
 * A rule whose condition will not compile to SQL also yields FALSE, loudly. It
 * is the one honest option: evaluating it per row would hide rows from the
 * page while `total`, the pager and every aggregate still counted them.
 */
async function rowAccessConditions(
  entityName: string,
  entity: { table: PgTableWithColumns<any> },
  ctx: DataEngineContext,
): Promise<SQL[]> {
  let rules: Array<{ name?: string; config?: any }>;
  try {
    const { rowAccessRulesFor } = await import("@/lib/rules");
    rules = await rowAccessRulesFor(entityName);
  } catch (e: any) {
    // No rules module is a legitimate app shape — it can hold no row rules, so
    // there is nothing to enforce. A module that THREW is a broken app, and
    // must not be read as one that simply has no rules.
    rethrowIfRulesEngineFailed(e, entityName, "row access");
    return [];
  }
  if (!rules || rules.length === 0) return [];

  const role = ctx.user?.role;
  const applicable = rules.filter((r) => {
    const roles: string[] = r.config?.roles ?? [];
    return roles.length === 0 || (!!role && roles.includes(role));
  });
  if (applicable.length === 0) {
    console.info(
      `[data-engine] ${entityName} has row_access rules but none addressed to ` +
      `role "${role ?? "(none)"}" — no rows.`,
    );
    return [sql`false`];
  }

  const { compileRowAccess } = await import("@/lib/rules/row-access-sql");
  const grants: SQL[] = [];
  for (const rule of applicable) {
    const compiled = compileRowAccess(
      String(rule.config?.whenFeel ?? ""),
      entity.table as any,
      ctx.user as any,
    );
    if (!compiled.ok) {
      console.error(
        `[data-engine] row_access rule "${rule.name ?? "(unnamed)"}" on ` +
        `${entityName} cannot be enforced: ${compiled.reason}. Returning no ` +
        `rows rather than every row.`,
      );
      return [sql`false`];
    }
    grants.push(compiled.where);
  }
  return [grants.length === 1 ? grants[0] : (or(...grants) as SQL)];
}

/**
 * Everything that narrows a read of `entityName` for this actor: what the
 * Blueprint declares as ownership, and what the rules builder declares as row
 * access. One list, so both end up in the same WHERE and the same count.
 */
export async function accessConditions(
  entityName: string,
  entity: { table: PgTableWithColumns<any> },
  ctx: DataEngineContext,
  op: "read" | "write" = "write",
): Promise<SQL[]> {
  return [
    ...scopeConditions(entityName, entity, ctx, 0, op),
    ...(await rowAccessConditions(entityName, entity, ctx)),
  ];
}

/** Fold conditions into one WHERE, or undefined when there are none. */
function allOf(conds: SQL[]): SQL | undefined {
  if (conds.length === 0) return undefined;
  return conds.length === 1 ? conds[0] : (and(...conds) as SQL);
}

/**
 * The WHERE that keeps `table` to what `user` may reach, or undefined when
 * nothing scopes it.
 *
 * For a workflow's own database steps. They built their WHERE from the step's
 * config alone and never asked the ownership rules, so a process read and
 * changed rows across people while the pages of the same application could
 * not (2026-10-12). The rules are the same rules, read the same way as the
 * data API reads them. A run with no acting person — a schedule, another
 * system's event — is the application's own and is not scoped.
 */
export async function scopeForTable(
  table: PgTableWithColumns<any>,
  user: DataEngineContext["user"],
  op: "read" | "write" = "write",
  via?: string,
): Promise<SQL | undefined> {
  if (!user?.id) return undefined;
  if (!_initialized) {
    const init = await import("./data-init");
    await init.ensureDataEngineInitialized();
  }
  for (const [name, rec] of _entities) {
    if (rec.table !== table) continue;
    return allOf(await accessConditions(name, rec, { user, via }, op));
  }
  return undefined;
}


/**
 * The rows of `table` this reader may have in a file, as their pages would show
 * them: the same ownership, and the same fields hidden. Null for a table that is
 * no record of the application's. The export read the table itself, so a role
 * that may read ONE of its rows downloaded everybody's (2026-12-27).
 */
export async function rowsForExport(
  table: PgTableWithColumns<any>, ctx: DataEngineContext, limit: number,
): Promise<Record<string, any>[] | null> {
  if (!_initialized) {
    const init = await import("./data-init");
    await init.ensureDataEngineInitialized();
  }
  for (const [name, rec] of _entities) {
    if (rec.table !== table) continue;
    const where = allOf(await accessConditions(name, rec, ctx, "read"));
    const q: any = db.select().from(table);
    const rows: any[] = await (where ? q.where(where) : q).limit(limit);
    return _hideOnRows(table, rows, ctx);
  }
  return null;
}

export interface QueryOptions {
  search?: string;
  searchFields?: string[];
  filters?: Record<string, string | undefined>;
  sort?: string;
  order?: "asc" | "desc";
  page?: number;
  limit?: number;
}

export interface MutationResult<T = Record<string, any>> {
  data: T;
  event: string;
}

export interface QueryResult<T = Record<string, any>> {
  data: T[];
  total: number;
  page: number;
  limit: number;
}

// Entity registry — populated at startup by reading schema
const _entities: Map<string, {
  table: PgTableWithColumns<any>;
  slug: string;
  searchFields: string[];
}> = new Map();

let _initialized = false;

/** A table the platform keeps for itself, by its SQL name. */
export function isPlatformTable(name: string | undefined): boolean {
  return !!name && (/^_?forge_/.test(name) || name === "workflow_execution_log" || name === "workflow_tasks");
}

/**
 * Register an entity with the data engine.
 * Called once at startup for each entity.
 */
export function registerEntity(
  name: string,
  table: PgTableWithColumns<any>,
  opts?: { slug?: string; searchFields?: string[]; aliases?: string[] }
) {
  // THE PLATFORM'S OWN TABLES ARE NOT THE APPLICATION'S RECORDS. The data route
  // registers whatever the schema exports, and an entity no page names is open
  // to any signed-in role: the event bus, the trail and everyone's
  // notifications answered whoever asked for them by name (2026-12-27). Their
  // own routes read them.
  if (isPlatformTable(getTableName(table as any))) return;
  const columns = Object.keys(table);
  const slug = opts?.slug || name.replace(/([A-Z])/g, "-$1").toLowerCase().replace(/^-/, "");
  // WHAT A SEARCH BOX SEARCHES IS DECLARED, NOT GUESSED. The Blueprint's
  // searchable columns are projected to `searchable-columns.ts`; every
  // registration used to skip it and fall back to six column names, so a
  // Record whose text column is `fullName` matched every search with every
  // row — the box was there and did nothing (22lzrc2p, 2026-09-19). The
  // manifest first (by export name, then by the entity's own name), the
  // old guess only for a table the manifest does not know.
  const declared = searchableColumnsFor(name).filter((c) => columns.includes(c));
  const searchFields = opts?.searchFields || (declared.length ? declared : columns.filter(c =>
    ["name", "title", "email", "description", "firstName", "lastName"].includes(c)
  ));
  const rec = { table, slug, searchFields };
  _entities.set(name.toLowerCase(), rec);
  _entities.set(slug, rec);
  // Register every KNOWN form of this entity as an exact key. `aliases` comes
  // from the canonical resource registry (name / table / slug / camel), so the
  // authority — not a heuristic — declares which strings are this entity. That
  // closes the irregular-plural gap (Person↔people, staff) the fuzzer below
  // cannot bridge. For each form we also index the separator-stripped canonical
  // key (+ its plurality) so a snake export ("recruitment_drives") is reachable
  // from a Pascal/camel query ("RecruitmentDrive" / "recruitmentDrives"), which
  // collapse to "recruitmentdrive(s)" with no underscore.
  for (const raw of [name, slug, ...(opts?.aliases || [])]) {
    const lower = String(raw || "").toLowerCase();
    if (lower && !_entities.has(lower)) _entities.set(lower, rec);
    const c = lower.replace(/[^a-z0-9]/gi, "");
    if (!c) continue;
    if (!_entities.has(c)) _entities.set(c, rec);
    const alt = c.endsWith("s") ? c.slice(0, -1) : c + "s";
    if (!_entities.has(alt)) _entities.set(alt, rec);
  }
}

/**
 * Get the registered entity by name or slug.
 */
function getEntity(nameOrSlug: string) {
  // Schemas reference entities in the SINGULAR ("Property", "RentPayment") but
  // tables are registered under their PLURAL export name ("properties",
  // "rentPayments"). Resolve across kebab/camel AND singular↔plural so the SSR
  // data path + Create/Update workflows find the table either way.
  const base = nameOrSlug.toLowerCase();
  const candidates = new Set<string>([base]);
  candidates.add(nameOrSlug.replace(/-([a-z])/g, (_, c) => c.toUpperCase()).toLowerCase());
  // pluralise
  if (/[^aeiou]y$/.test(base)) candidates.add(base.slice(0, -1) + "ies");
  else if (/(s|x|z|ch|sh)$/.test(base)) candidates.add(base + "es");
  else candidates.add(base + "s");
  // singularise
  if (base.endsWith("ies")) candidates.add(base.slice(0, -3) + "y");
  else if (base.endsWith("es")) candidates.add(base.slice(0, -2));
  if (base.endsWith("s")) candidates.add(base.slice(0, -1));
  // Separator-INSENSITIVE canonical (snake/camel/Pascal/kebab all collapse here),
  // plus its plurality — matches the canonical keys registerEntity indexes.
  const canon = nameOrSlug.replace(/[^a-z0-9]/gi, "").toLowerCase();
  candidates.add(canon);
  if (canon.endsWith("ies")) candidates.add(canon.slice(0, -3) + "y");
  else if (canon.endsWith("es")) candidates.add(canon.slice(0, -2));
  if (canon.endsWith("s")) candidates.add(canon.slice(0, -1));
  else candidates.add(canon + "s");
  for (const key of candidates) {
    const entity = _entities.get(key);
    if (entity) return entity;
  }
  return undefined;
}

/** The SQL table an entity name or slug resolves to, or null — what the
 * application's access hook (`src/lib/app-hooks/access.ts`) is told beside the
 * name in the address. */
export function entityTableName(nameOrSlug: string): string | null {
  const rec = nameOrSlug ? getEntity(nameOrSlug) : undefined;
  return rec ? getTableName(rec.table as any) : null;
}

// Event bus — workflow engine subscribes to these
type EventHandler = (event: string, payload: any) => void | Promise<void>;
const _listeners: EventHandler[] = [];

export function onDataEvent(handler: EventHandler) {
  _listeners.push(handler);
}

async function emit(event: string, payload: any) {
  for (const handler of _listeners) {
    try {
      await handler(event, payload);
    } catch (e) {
      console.error(`[DataEngine] Event handler error for ${event}:`, e);
    }
  }
}

/**
 * R1: durable event-bus emission — the persistent counterpart to the
 * in-process emit() above. Writes a forge_events row typed
 * "<entitySlug>.created|updated|deleted" and kicks inline processing
 * (event-triggered workflows + wait_for_event resumes).
 *
 * STRICTLY non-fatal and fire-and-forget: a bus failure (missing table on
 * an older app, DB hiccup) must never fail the write that emitted it.
 * Called from the ONE choke point per operation — the tail of
 * create()/update()/remove(), which every CRUD path funnels through.
 */
function _persistEvent(
  op: "created" | "updated" | "deleted",
  entityName: string,
  payload: Record<string, any>,
  table?: unknown,
): void {
  try {
    // Named from the TABLE, as the Blueprint's db_change triggers are
    // (events/triggers.ts recordEventType) — not from whatever the caller
    // called the record, which announced `application.updated` to a
    // process waiting on `applications.updated`.
    const slug = table ? recordEventSlug(getTableName(table as any)) : String(entityName).toLowerCase();
    const work = import("./events/bus")
      .then((bus) =>
        bus.emitEventAndProcess(`${slug}.${op}`, {
          entity: slug,
          entityId: payload?.entity?.id != null ? String(payload.entity.id) : null,
          // WHO ACTED rides under the bus's own key (`__actor`), which no caller
          // can write: `user` beside it is only the record's data (r19 review).
          payload: { ...payload, __actor: payload?.user ?? null },
        }),
      )
      .catch((e) =>
        console.warn(`[DataEngine] event bus emit failed for ${slug}.${op} (non-fatal):`, e),
      );
    // Not awaited — the write does not wait for the bus — but on a host that
    // freezes after the reply the event is still written and processed
    // (events/keep-alive.ts).
    void keepRunning(work);
  } catch (e) {
    console.warn("[DataEngine] event bus emit failed (non-fatal):", e);
  }
}

/**
 * Fire the deferred side effects a business rule requested (trigger_workflow /
 * send_notification) AFTER a successful write. Dispatched onto the same event
 * bus the workflow engine subscribes to; best-effort so a missing subscriber
 * never fails the write.
 */
async function fireRuleEffects(
  effects: Array<{ type: string; workflow?: string; message?: string }>,
  record: any,
  ctx: DataEngineContext,
  table?: string,
): Promise<void> {
  // The rule's workflow starts and its notification is stored — the events
  // below are kept for anything that listens, but they were all that
  // happened, and nothing listened.
  try {
    const wf = await import("@/lib/workflows");
    if (typeof (wf as any).runRuleEffects === "function") {
      await (wf as any).runRuleEffects(effects, record, ctx.user, table);
    }
  } catch (e) {
    console.error("[DataEngine] rule side effects could not run:", e);
  }
  for (const eff of effects ?? []) {
    try {
      if (eff.type === "trigger_workflow" && eff.workflow) {
        await emit("rule:trigger_workflow", {
          workflow: eff.workflow,
          entity: record,
          user: ctx.user,
        });
      } else if (eff.type === "send_notification" && eff.message) {
        await emit("rule:notification", {
          message: eff.message,
          entity: record,
          user: ctx.user,
        });
      }
    } catch (e) {
      console.error(`[DataEngine] rule side effect (${eff.type}) failed:`, e);
    }
  }
}

// ─── CRUD Operations ───

/**
 * postgres-js cannot serialize a Date for a STRING-typed column (a `date()` in
 * string mode, or a text/varchar column) — it throws `The "string" argument
 * must be of type string ... Received an instance of Date` and fails the whole
 * write. Coerce any Date destined for a string column to text before the query,
 * mirroring the workflow write path (DEFECT-DEPLOY-CREATE). Date-object columns
 * (`timestamp()` in date mode) are left alone — Drizzle serialises those.
 */
function stringifyDatesForStringColumns(table: any, data: Record<string, any>): void {
  for (const [k, v] of Object.entries(data)) {
    if (!(v instanceof Date)) continue;
    const col = table?.[k];
    if (!col || col.dataType !== "string") continue;
    const ct = String(col.columnType || "");
    data[k] = /timestamp|date|time/i.test(ct)
      ? (/time/i.test(ct) ? v.toISOString() : v.toISOString().slice(0, 10))
      : v.toISOString();
  }
}

/**
 * A container-mode (FormData) KeyValueInput submits its jsonb column as a JSON
 * STRING. Drizzle's json/jsonb columns expect an object/array, so parse any
 * string value destined for a json/jsonb column back into a value before insert.
 * Non-JSON strings and non-json columns are left untouched.
 */
function coerceJsonColumns(table: any, data: Record<string, any>): void {
  for (const [k, v] of Object.entries(data)) {
    if (typeof v !== "string") continue;
    const col = table?.[k];
    const ctype = String(col?.columnType || col?.dataType || "").toLowerCase();
    if (!ctype.includes("json")) continue;
    const s = v.trim();
    if (!(s.startsWith("{") || s.startsWith("["))) continue;
    try { data[k] = JSON.parse(s); } catch { /* leave the raw string */ }
  }
}

// Legacy name-based owner-FK list — used ONLY as a fallback when a table is absent
// from the FK-role authority (registry-less apps). The authoritative path reads roles.
const _LEGACY_OWNER_FKS = ["landlordId", "ownerId", "userId", "createdById", "authorId"];

/**
 * A rules-engine failure must never be mistaken for a rules engine that is
 * simply not installed.
 *
 * A generated app without a rules module is a legitimate configuration. A
 * rules engine that THREW — a bad regex, a malformed rules/index.json, a bug
 * in an expression — is a broken app. Both used to land in the same bare
 * `catch`, so the write proceeded UNVALIDATED with nothing in the logs and a
 * success returned to the caller: every required/pattern/min/max and
 * show_error rule for that entity silently stopped applying.
 *
 * Rethrows anything that is not a missing module, after saying what was lost.
 */
function rethrowIfRulesEngineFailed(e: any, entityName: string, op: string): void {
  const missing =
    e?.code === "MODULE_NOT_FOUND" ||
    e?.code === "ERR_MODULE_NOT_FOUND" ||
    /Cannot find module|Failed to resolve/i.test(String(e?.message ?? ""));
  if (missing) return;
  console.error(
    `[data-engine] rules engine FAILED for ${entityName} ${op} — refusing to ` +
    `write without validation. Every validation and condition_action rule for ` +
    `this entity would otherwise be inert for this write.`,
    e,
  );
  throw e;
}

export async function create(
  entityName: string,
  data: Record<string, any>,
  ctx: DataEngineContext = {}
): Promise<MutationResult> {
  const entity = getEntity(entityName);
  if (!entity) throw new Error(`Unknown entity: ${entityName}`);

  // Strip system / audit fields the DB manages itself.
  const { id, createdAt, updatedAt, created_at, updated_at,
          deletedAt, deleted_at, ...rest } = data;

  // Keep only keys that are real columns on the table — drops hallucinated form
  // fields (e.g. has_gym, year_built) that would otherwise break the insert.
  const cleanData: Record<string, any> = {};
  for (const [k, v] of Object.entries(rest)) {
    if (k in entity.table && v !== "" && v !== undefined) cleanData[k] = v;
  }
  withoutSignInColumns(entityName, cleanData);
  // Default an ACTOR foreign key (a FK to the users table naming who is acting) to
  // the current user when the form didn't collect it. The FK-role authority tells
  // us which columns those are — a `domain` FK (e.g. pets.ownerId → owners) is NEVER
  // filled with the actor's id, which used to cause `*_fk` constraint violations.
  const _uid = ctx.user?.id;
  if (_uid) {
    const _tableName = getTableName(entity.table as any);
    if (_tableName in FK_ROLES) {
      for (const col of Object.keys(entity.table)) {
        if (cleanData[col] != null) continue;
        if (isDomainFk(_tableName, col)) continue;         // never stuff the actor into a domain FK
        if (fkRole(_tableName, col) === "actor") cleanData[col] = _uid;
      }
    } else {
      // No FK-role authority for this table (registry-less app) — preserve the
      // legacy name-based owner-FK fill so those apps don't regress.
      for (const fk of _LEGACY_OWNER_FKS) {
        if (fk in entity.table && cleanData[fk] == null) cleanData[fk] = _uid;
      }
    }
  }
  // Tenancy scoping: fill a NOT NULL workspace/tenant FK server-side (it's no
  // longer a form field) from the user's own workspace, falling back to the
  // single workspace row — so a create still satisfies the NOT NULL constraint.
  // THE ORGANISATION A ROW BELONGS TO IS THE ACTOR'S ACTIVE ONE — never the
  // first row of some table. The old fallback picked "the single workspace"
  // and, with two, put a new row in someone else's. A tenancy column with no
  // active organisation is refused, not guessed.
  const _tenancyFks = new Set(["workspaceId", "tenantId", "orgId", "organizationId"]);
  try {
    const ten: any = await import("./tenancy");
    const pol = await ten.policy();
    const col = pol?.columns?.[getTableName(entity.table as any)] ?? pol?.columns?.[entityName] ?? pol?.columns?.[entityName.toLowerCase()];
    if (col) _tenancyFks.add(col);
  } catch { /* no policy */ }
  const _needTenancy = [..._tenancyFks].filter((fk) => fk in entity.table && cleanData[fk] == null);
  if (_needTenancy.length) {
    let _wsId: any = (ctx.user as any)?.activeOrgId ?? (ctx.user as any)?.workspaceId ?? null;
    if (!_wsId && _uid) {
      try {
        const usersT = getEntity("users")?.table as any;
        if (usersT) {
          const [u] = await db.select().from(usersT).where(eq(usersT.id, _uid)).limit(1);
          _wsId = (u as any)?.activeOrgId ?? (u as any)?.workspaceId ?? null;
        }
      } catch { /* ignore */ }
    }
    if (_wsId) {
      for (const fk of _needTenancy) cleanData[fk] = _wsId;
    } else {
      const required = _needTenancy.filter((fk) => (entity.table as any)[fk]?.notNull);
      if (required.length) {
        throw new ValidationError([`${entityName} belongs to an organisation and you are acting in none (${required.join(", ")}).`]);
      }
    }
  }

  // Ownership on the write side — BOTH kinds of rule. The column names the
  // acting user, so it is set here and whatever the request body said is
  // discarded. For a scope column that stops a caller planting a row in
  // someone else's account (the read leak in reverse, and invisible to the
  // person it lands on); for an attribution column it is what makes the audit
  // trail mean anything, since a client that can choose its own
  // `createdByUserId` has written a signature, not a record. A role the rule
  // exempts may still file on another's behalf.
  for (const rule of ownershipRulesFor(entityName)) {
    if (!appliesTo(rule, ctx.user?.role)) continue;
    if (ctx.user?.role && (rule.unscopedRoles || []).includes(ctx.user.role)) continue;
    if (!(rule.column in entity.table)) continue;
    // A `through` column holds another record's id, never the actor's.
    if (rule.through) continue;
    // A GUEST'S ROW CARRIES THEIR TOKEN, whatever the request said: it is
    // what lets them read it back, and a body value would let anyone claim
    // another visitor's row.
    if (rule.guestColumn && rule.guestColumn in entity.table && !ctx.user?.id && ctx.guest) {
      cleanData[rule.guestColumn] = ctx.guest;
    }
    if (rule.scope === "member") {
      // A new record's own id is its own; an organisation anyone may register.
      if (rule.column === "id") continue;
      const mine = await memberOrganisations(rule, ctx);
      const given = cleanData[rule.column];
      if (given === undefined || given === null || given === "") {
        // FILED IN THE ONE ORGANISATION THEY ARE IN; asked which, of several.
        if (mine.length === 1) cleanData[rule.column] = mine[0];
        else if (mine.length > 1 && rule.kind !== "attribution") {
          throw new ValidationError([`Say which ${rule.column} this ${entityName} belongs to — one of yours.`]);
        }
      } else if (!mine.includes(String(given)) && !(await foundsOrganisation(rule, entity, given))) {
        throw new ValidationError([`That ${rule.column} is not an organisation you are a member of.`]);
      }
      continue;
    }
    const actor = actorValue(rule, ctx);
    // No actor value to write: leave what the tenancy fill above put there
    // rather than nulling a NOT NULL column. A scope column's read path
    // already refuses to return rows this actor cannot claim.
    if (actor === undefined) continue;
    if (Array.isArray(actor)) {
      // A PERSON OF SEVERAL WORKSPACES FILES IN ONE OF THEIRS: the one the
      // request names, if it is theirs; their only one, if it names none;
      // never one they do not hold.
      const given = cleanData[rule.column];
      if (given === undefined || given === null || given === "") {
        if (actor.length === 1) cleanData[rule.column] = actor[0];
        else if (rule.kind !== "attribution") {
          throw new ValidationError([`Say which ${rule.column} this ${entityName} belongs to — one of yours.`]);
        }
      } else if (!actor.map(String).includes(String(given))) {
        throw new ValidationError([`That ${rule.column} is not one of yours.`]);
      }
      continue;
    }
    cleanData[rule.column] = actor;
  }

  await assertReachableThrough(entityName, cleanData, ctx);

  // jsonb columns arrive as JSON strings from KeyValueInput — parse them back.
  coerceJsonColumns(entity.table, cleanData);

  // Slice-4: rewrite sensitive plaintext values into their _encrypted +
  // _mask column pair BEFORE validation, so rules that reference the
  // sensitive column see the ORIGINAL plaintext (rules are authored
  // against the plan's plaintext column names, not the DB blobs).
  // Note: rules see the plaintext key removed; we save+restore so a rule
  // condition on it still works.
  const _preEncryptSnapshot: Record<string, any> = {};
  for (const col of Object.keys(sensitiveColumnsFor(entityName))) {
    if (col in cleanData) _preEncryptSnapshot[col] = cleanData[col];
  }

  // Validate + apply business rules (if the engine is available).
  let validated = cleanData;
  let ruleEffects: Array<{ type: string; workflow?: string; message?: string }> = [];
  try {
    const { validateEntity, evaluateRuleSet } = await import("@/lib/rules");
    const result = await validateEntity(entityName, cleanData);
    if (!result.valid) {
      throw new ValidationError(result.errors);
    }
    // Condition→action rules: set/default/clear field patches + show_error rejects.
    const rs = await evaluateRuleSet(entityName, "create", cleanData, ctx.user);
    if (rs.errors.length) {
      throw new ValidationError(rs.errors);
    }
    validated = { ...cleanData, ...rs.patches };
    ruleEffects = rs.sideEffects;
  } catch (e: any) {
    if (e instanceof ValidationError) throw e;
    rethrowIfRulesEngineFailed(e, entityName, "create");
  }

  // Now perform the encrypt/mask rewrite on the post-rules payload — rules
  // may have PATCHED a sensitive value (e.g. normalised whitespace on an
  // SSN); we encrypt the final value, not the pre-rules snapshot.
  for (const [k, v] of Object.entries(_preEncryptSnapshot)) {
    if (validated[k] === undefined) validated[k] = v;
  }
  await _encryptSensitiveOnWrite(entityName, validated);

  // Insert — and the trail's row, in the same transaction.
  await _requireReason(entityName, ctx);
  stringifyDatesForStringColumns(entity.table, validated);
  const record = await withAudit(
    async (tx: any) => (await tx.insert(entity.table).values(validated as any).returning())[0],
    (r: any) => ({ action: "create", entity: entityName, entityId: r?.id != null ? String(r.id) : null,
                   before: null, after: _snapshotForAudit(entityName, r), reason: ctx.reason ?? null,
                   actor: actorOf(ctx.user, ctx.guest), via: ctx.via ?? "api", runId: ctx.runId ?? null }),
  );
  await embedWrittenRow(entity.table, record);
  const event = `${entityName.toLowerCase()}_created`;

  // Emit event for workflow engine
  emit(event, { entityId: record.id, entity: record, user: ctx.user }).catch(console.error);
  // R1: durable bus row ("<slug>.created") — non-fatal, fire-and-forget.
  _persistEvent("created", entityName, { entity: record, user: ctx.user }, entity.table);
  // Fire rule side effects (trigger_workflow / send_notification) after the write.
  fireRuleEffects(ruleEffects, record, ctx, entity.table).catch(console.error);

  // Never return the raw ciphertext; mask or unmask per Slice-4 read policy.
  await _maskOrUnmaskOnRead(entityName, record, ctx);
  // A copy: the events above still carry the record as it is.
  const [answer] = await _hideOnRows(entity.table, [{ ...record }], ctx);
  return { data: answer, event };
}

export async function update(
  entityName: string,
  id: string,
  data: Record<string, any>,
  ctx: DataEngineContext = {}
): Promise<MutationResult> {
  const entity = getEntity(entityName);
  if (!entity) throw new Error(`Unknown entity: ${entityName}`);

  // Check exists — scoped, so a row belonging to someone else is NotFound
  // rather than editable. The same predicate is reused on the UPDATE below:
  // checking here and writing unscoped would leave a race between them.
  const where = allOf([eq(entity.table.id, id),
                       ...await accessConditions(entityName, entity, ctx)])!;
  const [existing] = await db.select().from(entity.table).where(where).limit(1);
  if (!existing) throw new NotFoundError(entityName, id);
  // ROWS WRITTEN ONCE ARE NOT CHANGED — in the engine, not only at the route.
  if (await isAppendOnly(entityName)) {
    throw new ValidationError([`${entityName} is a ledger: rows are added, never changed.`]);
  }
  await _requireReason(entityName, ctx);

  // Strip system fields
  const { id: _, createdAt, updatedAt, created_at, updated_at, ...cleanData } = data;
  withoutSignInColumns(entityName, cleanData);
  // WHAT THEY CANNOT SEE THEY DO NOT CHANGE: a form sends back the row it was
  // given, and the word shown instead would have been saved over the value.
  const hides = await _hidesFor(entity.table, ctx);
  if (hides.length) {
    const HIDDEN = Symbol("hidden");
    const asked = hides.map((h) => ({ when: h.when, fields: Object.fromEntries(Object.keys(h.fields).map((f) => [f, () => HIDDEN])) }));
    const [seen] = await _hideOnRows(entity.table, [{ ...existing } as Record<string, any>], ctx, asked);
    for (const f of Object.keys(cleanData)) if (seen[f] === (HIDDEN as unknown)) delete cleanData[f];
  }
  await assertReachableThrough(entityName, cleanData, ctx);
  // A PERSON OF SEVERAL WORKSPACES MOVES A ROW ONLY BETWEEN THEIRS.
  for (const rule of ownershipRulesFor(entityName)) {
    if (rule.kind === "attribution" || rule.through || !(rule.column in cleanData)) continue;
    if (!appliesTo(rule, ctx.user?.role)) continue;
    if (ctx.user?.role && (rule.unscopedRoles || []).includes(ctx.user.role)) continue;
    if (rule.scope === "member") {
      // MOVED ONLY BETWEEN THE ORGANISATIONS THEY ARE IN; left where it was, fine.
      const value = cleanData[rule.column];
      if (String(value) === String((existing as any)[rule.column])) continue;
      if (!(await memberOrganisations(rule, ctx)).includes(String(value))) {
        throw new ValidationError([`That ${rule.column} is not an organisation you are a member of.`]);
      }
      continue;
    }
    const actor = actorValue(rule, ctx);
    if (Array.isArray(actor) && !actor.map(String).includes(String(cleanData[rule.column]))) {
      throw new ValidationError([`That ${rule.column} is not one of yours.`]);
    }
  }

  // jsonb columns arrive as JSON strings from KeyValueInput — parse them back.
  coerceJsonColumns(entity.table, cleanData);

  // Validate + apply business rules over the merged row.
  let ruleEffects: Array<{ type: string; workflow?: string; message?: string }> = [];
  let patched = cleanData;
  try {
    const { validateEntity, evaluateRuleSet } = await import("@/lib/rules");
    const merged = { ...existing, ...cleanData };
    const result = await validateEntity(entityName, merged);
    if (!result.valid) {
      throw new ValidationError(result.errors);
    }
    const rs = await evaluateRuleSet(entityName, "update", merged, ctx.user, existing as Record<string, unknown>);
    if (rs.errors.length) {
      throw new ValidationError(rs.errors);
    }
    // Only patch keys the rules actually set (don't rewrite the whole row).
    patched = { ...cleanData, ...rs.patches };
    ruleEffects = rs.sideEffects;
  } catch (e: any) {
    if (e instanceof ValidationError) throw e;
    rethrowIfRulesEngineFailed(e, entityName, "update");
  }

  // Slice-4: encrypt any sensitive plaintext value in the payload. The
  // helper skips empty/undefined + round-tripped mask values, so an edit
  // form that pre-filled with the masked read (and left it unchanged)
  // will NOT clobber the existing ciphertext.
  // `updatedAt` ONLY WHERE THE TABLE HAS ONE. On a table without it, a save
  // with nothing else of the table's own to set became
  // `update … set where …` — "syntax error at or near where", a 500 for every
  // no-change save and for the audit check (pah7lhfz, 2026-10-21).
  const tableCols = getTableColumns(entity.table) as Record<string, unknown>;
  const updateData = { ...patched } as any;
  if ("updatedAt" in tableCols) updateData.updatedAt = new Date();
  await _encryptSensitiveOnWrite(entityName, updateData);

  stringifyDatesForStringColumns(entity.table, updateData);
  if (!Object.keys(updateData).some((k) => k in tableCols && updateData[k] !== undefined)) {
    // Nothing of its own to change: id = id keeps the statement valid, and
    // the trail still records that the change was asked for.
    updateData.id = sql`${(entity.table as any).id}`;
  }
  const record = await withAudit(
    async (tx: any) => (await tx.update(entity.table).set(updateData).where(where).returning())[0],
    (r: any) => ({ action: "update", entity: entityName, entityId: String(id),
                   before: _snapshotForAudit(entityName, existing), after: _snapshotForAudit(entityName, r),
                   reason: ctx.reason ?? null, actor: actorOf(ctx.user, ctx.guest), via: ctx.via ?? "api",
                   runId: ctx.runId ?? null }),
  );
  await embedWrittenRow(entity.table, record, existing);
  const event = `${entityName.toLowerCase()}_updated`;

  emit(event, { entityId: record.id, entity: record, previousEntity: existing, user: ctx.user }).catch(console.error);
  // R1: durable bus row ("<slug>.updated") — non-fatal, fire-and-forget.
  _persistEvent("updated", entityName, { entity: record, previousEntity: existing, user: ctx.user }, entity.table);
  fireRuleEffects(ruleEffects, record, ctx, entity.table).catch(console.error);

  await _maskOrUnmaskOnRead(entityName, record, ctx);
  // A copy: the events above still carry the record as it is.
  const [answer] = await _hideOnRows(entity.table, [{ ...record }], ctx);
  return { data: answer, event };
}

export async function remove(
  entityName: string,
  id: string,
  ctx: DataEngineContext = {}
): Promise<MutationResult> {
  const entity = getEntity(entityName);
  if (!entity) throw new Error(`Unknown entity: ${entityName}`);

  const where = allOf([eq(entity.table.id, id),
                       ...await accessConditions(entityName, entity, ctx)])!;
  const [existing] = await db.select().from(entity.table).where(where).limit(1);
  if (!existing) throw new NotFoundError(entityName, id);
  if (await isAppendOnly(entityName)) {
    throw new ValidationError([`${entityName} is a ledger: rows are added, never removed.`]);
  }
  await _requireReason(entityName, ctx);
  // What the answer says of it, read while it is still there: as any read of it
  // would be. The row went back as the table held it.
  const data = await _maskOrUnmaskOnRead(entityName, { ...existing } as Record<string, any>, ctx);
  await _hideOnRows(entity.table, [data], ctx);

  await withAudit(
    async (tx: any) => { await tx.delete(entity.table).where(where); return existing; },
    (r: any) => ({ action: "delete", entity: entityName, entityId: String(id),
                   before: _snapshotForAudit(entityName, r), after: null, reason: ctx.reason ?? null,
                   actor: actorOf(ctx.user, ctx.guest), via: ctx.via ?? "api", runId: ctx.runId ?? null }),
  );
  const event = `${entityName.toLowerCase()}_deleted`;

  emit(event, { entityId: id, entity: existing, user: ctx.user }).catch(console.error);
  // R1: durable bus row ("<slug>.deleted") — non-fatal, fire-and-forget.
  _persistEvent("deleted", entityName, { entity: existing, user: ctx.user }, entity.table);

  return { data, event };
}

export async function findById(
  entityName: string,
  id: string,
  ctx: DataEngineContext = {}
): Promise<Record<string, any>> {
  const entity = getEntity(entityName);
  if (!entity) throw new Error(`Unknown entity: ${entityName}`);

  // The ownership predicate rides in the WHERE, so a row belonging to someone
  // else is NotFound rather than Forbidden — the caller cannot tell an id that
  // does not exist from one they may not see, which is what stops a detail
  // route from being an existence oracle.
  const where = allOf([eq(entity.table.id, id),
                       ...await accessConditions(entityName, entity, ctx, "read")])!;
  const [record] = await db.select().from(entity.table).where(where).limit(1);
  if (!record) throw new NotFoundError(entityName, id);

  // Slice-4: mask or unmask sensitive columns before we hand the record to
  // the rules-based field-level filter (which never sees the ciphertext).
  await _maskOrUnmaskOnRead(entityName, record, ctx);
  await _hideOnRows(entity.table, [record], ctx);

  // Apply field-level read access
  let visible: Record<string, any> = record;
  try {
    const { filterFields } = await import("@/lib/rules");
    visible = await filterFields(entityName, record, { role: ctx.user?.role });
  } catch {
    /* rules not available: the record as read */
  }

  // The same name labels a list carries (`<fkProp>Label`), so one record says "Alice Johnson" and
  // not only the id of her row. Best-effort: a lookup never fails the read.
  await attachFkLabels(entityName, entity, [visible], ctx);
  return visible;
}

/**
 * The ids of the records this person may read, and nothing else. For a screen that only needs to know WHICH records a
 * person may see (a live map, a history of crossings) — `query` would also read, decrypt and unmask every sensitive column
 * of every row (and log each unmasking) to hand back ids. The same ownership and row rules apply; no field is read.
 */
export async function visibleIds(
  entityName: string,
  ctx: DataEngineContext = {},
  limit = 500,
): Promise<string[]> {
  const entity = getEntity(entityName);
  if (!entity) throw new Error(`Unknown entity: ${entityName}`);
  const where = allOf(await accessConditions(entityName, entity, ctx, "read"));
  const q = db.select({ id: entity.table.id }).from(entity.table);
  const rows = await (where ? q.where(where) : q).limit(Math.max(1, Math.min(limit, 5000)));
  return rows.map((r: { id: unknown }) => String(r.id));
}

/**
 * MANY RECORDS BY ID, ONE QUERY (17 Nov 2026). `recordsById` read each id with
 * its own `findById` — its own query, access check and audit write — and a
 * screen that names the guests, hotels and stays of fifty cases ran hundreds of
 * them. The same ownership predicate rides in the WHERE, so an id the reader may
 * not see is simply absent, exactly as `findById` answers NotFound for it.
 */
export async function findByIds(
  entityName: string,
  ids: string[],
  ctx: DataEngineContext = {}
): Promise<Record<string, any>[]> {
  const entity = getEntity(entityName);
  if (!entity) throw new Error(`Unknown entity: ${entityName}`);
  const wanted = Array.from(new Set(ids.filter((v) => typeof v === "string" && v.length > 0)));
  if (!wanted.length) return [];
  const where = allOf([inArray(entity.table.id, wanted as any),
                       ...await accessConditions(entityName, entity, ctx, "read")])!;
  const data: any[] = await db.select().from(entity.table).where(where);
  const reads: ReadAudit = [];
  await Promise.all(data.map((r: any) => _maskOrUnmaskOnRead(entityName, r, ctx, reads)));
  await _flushReadAudit(reads);
  await _hideOnRows(entity.table, data, ctx);
  let visible = data;
  try {
    const { filterFields } = await import("@/lib/rules");
    visible = await Promise.all(data.map((r: any) => filterFields(entityName, r, { role: ctx.user?.role })));
  } catch {
    /* rules not available: the rows as read */
  }
  await attachFkLabels(entityName, entity, visible, ctx);
  return visible;
}

export async function query(
  entityName: string,
  opts: QueryOptions = {},
  ctx: DataEngineContext = {}
): Promise<QueryResult> {
  const entity = getEntity(entityName);
  if (!entity) throw new Error(`Unknown entity: ${entityName}`);

  const { search, filters, sort, order = "desc", page = 1, limit = 50 } = opts;
  const offset = (page - 1) * limit;

  // ONE condition list, shared by the row query and the count. Drizzle's
  // .where() REPLACES a previous call rather than ANDing with it, so the old
  // form — .where(search) then .where(filters) — silently dropped the search
  // whenever a filter was also present. Collecting the conditions and applying
  // them once removes the failure mode rather than ordering around it.
  const conditions: SQL[] = await accessConditions(entityName, entity, ctx, "read");
  const hides = await _hidesFor(entity.table, ctx);

  // Search — the OR across search fields is ONE condition, so it ANDs with the
  // filters and with the ownership predicate instead of competing with them.
  if (search && entity.searchFields.length > 0) {
    const searchConditions = entity.searchFields
      .filter(f => entity.table[f])
      .map(f => allOf([ilike(entity.table[f], `%${search}%`), ..._notHidden(hides, [f])])!);
    if (searchConditions.length > 0) {
      conditions.push(or(...searchConditions) as SQL);
    }
  }

  // Filters
  if (filters) {
    for (const [key, value] of Object.entries(withReader(filters, ctx, entity.table))) {
      if (value !== undefined && value !== "" && value !== "undefined" && entity.table[key]) {
        conditions.push(eq(entity.table[key], value), ..._notHidden(hides, [key]));
      }
    }
  }

  const where = allOf(conditions);

  let q: any = db.select().from(entity.table);
  if (where) q = q.where(where);

  // Sort
  const sortCol = sort && entity.table[sort] ? _unlessHidden(hides, sort, entity.table[sort]) : entity.table.createdAt;
  if (sortCol) {
    q = q.orderBy(order === "asc" ? asc(sortCol) : desc(sortCol));
  }

  // Count — over the SAME where. It used to count the whole table, so a
  // filtered or searched list reported the unfiltered total and the pager
  // offered pages that returned nothing.
  let countQ: any = db.select({ total: count() }).from(entity.table);
  if (where) countQ = countQ.where(where);
  const [countResult] = await countQ;
  const total = countResult?.total ?? 0;

  // Paginate
  const data = await q.limit(limit).offset(offset);

  // Slice-4: mask/unmask sensitive columns per row before rules-based
  // field filtering. Rows never expose ciphertext to the client.
  const reads: ReadAudit = [];
  await Promise.all(data.map((r: any) => _maskOrUnmaskOnRead(entityName, r, ctx, reads)));
  await _flushReadAudit(reads);
  await _hideOnRows(entity.table, data, ctx, hides);

  // Apply field-level read access
  let filtered = data;
  try {
    const { filterFields } = await import("@/lib/rules");
    filtered = await Promise.all(
      data.map((r: any) => filterFields(entityName, r, { role: ctx.user?.role }))
    );
  } catch {
    // Rules not available
  }

  // Resolve FK ids → their referenced record's label (memberId → "Alice Johnson"),
  // attached as `<fkProp>Label` so tables can show names instead of raw UUIDs.
  await attachFkLabels(entityName, entity, filtered, ctx);

  return { data: filtered, total, page, limit };
}

export async function stats(
  entityName: string,
  ctx: DataEngineContext = {},
): Promise<{ total: number }> {
  const entity = getEntity(entityName);
  if (!entity) throw new Error(`Unknown entity: ${entityName}`);

  // Scoped like the list it summarises. An unscoped count is a row count of
  // everyone's data wearing a number badge.
  const where = allOf(await accessConditions(entityName, entity, ctx, "read"));
  let q: any = db.select({ total: count() }).from(entity.table);
  if (where) q = q.where(where);
  const [result] = await q;
  return { total: result?.total ?? 0 };
}

// ─── Aggregate Resolver ───

/** A plain aggregate metric — one Drizzle fn over an (optionally windowed,
 *  optionally filtered) entity. Returns a single number. */
type SimpleMetric = {
  fn: "count" | "sum" | "avg" | "min" | "max";
  field?: string;
  entity?: string;
  window?: "today" | "week" | "month";
  dateField?: string;
  filter?: Record<string, unknown>;
};

/** ratio metric — numerator / denominator (e.g. cache hits / total requests).
 *  `percent:true` returns 0-100 instead of a 0-1 fraction. Div-by-zero → 0. */
type RatioMetric = {
  kind: "ratio";
  entity?: string;                 // default entity for both sub-metrics
  numerator: SimpleMetric;
  denominator: SimpleMetric;
  percent?: boolean;
};

/** period-delta metric — this window vs the immediately-preceding one (e.g.
 *  "↑ 40% vs last month"). `percent:true` → % change; else the absolute delta.
 *  Prior-period value of 0 → 0 (avoids Infinity). */
type DeltaMetric = {
  kind: "delta";
  fn: "count" | "sum" | "avg" | "min" | "max";
  field?: string;
  entity?: string;
  window: "today" | "week" | "month";   // required — a delta needs a period
  dateField?: string;
  filter?: Record<string, unknown>;
  percent?: boolean;
};

/** Metric descriptor on an op:"aggregate" dataSource. A plain object with no
 *  `kind` is a SimpleMetric (backward compatible). */
type Metric = SimpleMetric | RatioMetric | DeltaMetric;

/** Shape of an op:"aggregate" dataSource in a page schema. */
type AggregateSource = {
  name: string;
  entity: string;
  op: "aggregate";
  metrics?: Record<string, Metric>;
};

/** Test seam: override the db handle inside resolveAggregate for unit tests.
 *  Call __setTestDb(null) to restore. Never used in production code paths. */
let _testDb: any = null;
export function __setTestDb(d: any) { _testDb = d; }

/**
 * A count through a foreign key: `{ ingredientId: { in: "Ingredient", where:
 * { kind: "harmful" } } }` — the rows whose `ingredientId` points at an
 * Ingredient of kind harmful. The target is NAMED because a generated app
 * does not know at run time which entity a foreign key points at (its schema
 * declares plain uuid columns); the page's author does, and says so.
 * Compiled to `fk IN (SELECT id FROM target WHERE … AND <target's access>)`,
 * so the count sees only related rows the reader may read. `null` when it
 * does not resolve.
 */
async function joinedCondition(column: any, spec: unknown, ctx: DataEngineContext): Promise<SQL | null> {
  // (the caller keeps a hidden `column` out; the target's own hidden fields are kept out here)
  if (!spec || typeof spec !== "object" || Array.isArray(spec)) return null;
  const { in: targetName, where } = spec as { in?: unknown; where?: Record<string, unknown> };
  const target = typeof targetName === "string" ? getEntity(targetName) : undefined;
  const tcols = target?.table as any;
  if (!target || !tcols?.id) return null;
  const tconds: SQL[] = [];
  for (const [k, v] of Object.entries(where || {})) {
    if (tcols[k] === undefined) return null;
    tconds.push(eq(tcols[k], v as any));
  }
  tconds.push(..._notHidden(await _hidesFor(target.table, ctx), Object.keys(where || {})));
  tconds.push(...(await accessConditions(targetName as string, target, ctx, "read")));
  const _db = _testDb ?? db;
  const sub = (_db as any).select({ id: tcols.id }).from(target.table);
  return inArray(column, tconds.length ? sub.where(and(...tconds)) : sub);
}

/** Run a single plain aggregate and return a number (0 on missing entity / error).
 *  `range` overrides the metric's own `window` with an explicit half-open
 *  [start, end) — used by period-delta to query the prior window. */
async function computeSimple(
  defaultEntity: string,
  m: SimpleMetric,
  ctx: DataEngineContext,
  range?: { start?: Date | null; end?: Date | null },
): Promise<number> {
  const entityName = m.entity || defaultEntity;
  const entity = getEntity(entityName);
  if (!entity) return 0;

  // sum/avg/min/max need a real column; a misconfigured metric without one
  // degrades to 0 rather than building an invalid query.
  if (m.fn !== "count" && !m.field) return 0;

  const cols = entity.table as any;
  const hides = await _hidesFor(entity.table, ctx);

  // Build the aggregate expression — count() needs no column; others need m.field.
  const read = m.fn === "count" ? undefined : _asRead(entityName, cols, m.field!, ctx, hides);
  const agg =
    m.fn === "count" ? count() :
    m.fn === "sum"   ? sum(read) :
    m.fn === "avg"   ? avg(read) :
    m.fn === "min"   ? _extreme("min", cols[m.field!], read) :
                       _extreme("max", cols[m.field!], read);

  // Accumulate WHERE conditions (ownership + window / explicit range + filters).
  // A KPI tile is a read like any other: "12 open invoices" computed over every
  // tenant's invoices is the same leak as listing them, one integer at a time.
  const conds: SQL[] = await accessConditions(entityName, entity, ctx, "read");
  const dateCol = cols[m.dateField || "createdAt"];
  const start = range ? range.start : windowStart(m.window);
  if (start && dateCol) conds.push(gte(dateCol, dateBound(dateCol, start) as any));
  if (range?.end && dateCol) conds.push(lt(dateCol, dateBound(dateCol, range.end) as any));
  conds.push(..._notHidden(hides, [...Object.keys(m.filter || {}), (start || range?.end) && dateCol ? m.dateField || "createdAt" : undefined]));
  for (const [k, v] of Object.entries(withReader(m.filter, ctx, cols))) {
    if (cols[k] !== undefined && (v === null || typeof v !== "object")) { conds.push(eq(cols[k], v as any)); continue; }
    const joined = cols[k] !== undefined ? await joinedCondition(cols[k], v, ctx) : null;
    if (joined) { conds.push(joined); continue; }
    // A filter that names nothing used to be dropped without a word, and the
    // tile counted every row. It still is not an error — a KPI must not break
    // a page — but it is said.
    console.warn(`[data-engine] ${entityName}: filter ${JSON.stringify(k)} does not resolve; ignored`);
  }

  const _db = _testDb ?? db;
  const where = conds.length ? (conds.length === 1 ? conds[0] : and(...conds)) : undefined;
  const sealed = m.fn !== "count" ? _unlessHidden(hides, m.field, _sealedColumn(entityName, cols, m.field) ?? undefined) : null;
  if (sealed) {
    let rq = (_db as any).select({ sealed, ...(cols.id ? { __id: cols.id } : {}) }).from(entity.table);
    if (where) rq = rq.where(where);
    const rows: any[] = await rq.limit(_SEALED_SCAN_ROWS);
    const values = await _openSealedNumbers(entityName, m.field!, rows.map((r) => r.sealed), ctx);
    return Number(_fold(m.fn, values) ?? 0);
  }
  let q = (_db as any).select({ value: agg }).from(entity.table);
  if (where) q = q.where(where);
  const [row] = await q;
  // sum/avg return string | null from Drizzle; Number() normalises all variants.
  return Number(row?.value ?? 0);
}

/** Resolve one metric (simple | ratio | delta) to a number. Any failure → 0. */
async function computeMetric(
  defaultEntity: string,
  m: Metric,
  ctx: DataEngineContext,
): Promise<number> {
  // ratio — numerator / denominator (× 100 when percent). Div-by-zero → 0.
  if ((m as RatioMetric).kind === "ratio") {
    const r = m as RatioMetric;
    const ent = r.entity || defaultEntity;
    const [num, den] = await Promise.all([
      computeSimple(ent, r.numerator, ctx),
      computeSimple(ent, r.denominator, ctx),
    ]);
    if (!den) return 0;
    const ratio = num / den;
    return r.percent ? ratio * 100 : ratio;
  }

  // period-delta — this window vs the immediately-preceding one.
  if ((m as DeltaMetric).kind === "delta") {
    const d = m as DeltaMetric;
    const ent = d.entity || defaultEntity;
    const base: SimpleMetric = {
      fn: d.fn, field: d.field, entity: ent, dateField: d.dateField, filter: d.filter,
    };
    const prior = priorWindow(d.window);
    const [cur, prev] = await Promise.all([
      computeSimple(ent, { ...base, window: d.window }, ctx),
      computeSimple(ent, base, ctx, prior ?? { start: null, end: null }),
    ]);
    if (d.percent) return prev === 0 ? 0 : ((cur - prev) / prev) * 100;
    return cur - prev;
  }

  // plain aggregate (backward compatible — no `kind`).
  return computeSimple(defaultEntity, m as SimpleMetric, ctx);
}

/**
 * Resolve an op:"aggregate" dataSource into a flat { metricKey: number } object.
 *
 * Mirrors the real stats() Drizzle pattern. Each failing metric degrades to 0 —
 * the page never blanks or shows a literal {{…}} binding.
 */
export async function resolveAggregate(
  source: AggregateSource,
  ctx: DataEngineContext = {},
): Promise<Record<string, number>> {
  const out: Record<string, number> = {};
  const metrics = source.metrics || {};
  await Promise.all(
    Object.entries(metrics).map(async ([key, m]) => {
      try {
        out[key] = await computeMetric(source.entity, m, ctx);
      } catch {
        out[key] = 0;
      }
    })
  );
  return out;
}

// ─── Series Resolver (op:"series") ───

/** Shape of an op:"series" dataSource — a grouped aggregate that returns an
 *  ARRAY of { label, value } rows for charts (as opposed to op:"aggregate",
 *  which returns one flat { metricKey: number } object for KPI tiles). */
type SeriesSource = {
  name: string;
  entity: string;
  op: "series";
  // groupBy is required for aggregate fns (count/sum/avg/min/max) — the SQL
  // GROUP BY column. IGNORED when agg.fn is "running_sum" (running series
  // returns one row per source row, ordered by orderByCol below).
  groupBy?: string;
  bucket?: "day" | "week" | "month";  // set when groupBy is a date/timestamp column
  agg?: {
    // Slice-3 ledger: "running_sum" is a stateful per-row cumulative aggregate
    // (SUM(field) OVER (ORDER BY orderByCol)). Every other fn is a standard
    // GROUP BY.
    fn: "count" | "sum" | "avg" | "min" | "max" | "running_sum";
    field?: string;
  };
  // Order column for running_sum only. Defaults to "createdAt" (every entity
  // ships with one), which is also the natural insertion order for a ledger.
  orderByCol?: string;
  filter?: Record<string, unknown>;
  sort?: "label" | "value";           // default: label (chronological for date buckets)
  limit?: number;
};

const _SERIES_BUCKETS = new Set(["day", "week", "month"]);

/** Format a group value for the chart's x-axis. Date buckets → short readable
 *  strings; everything else → the raw value coerced to a string. */
function formatSeriesLabel(v: unknown, bucket?: string): string {
  if (v === null || v === undefined) return "—";
  if (bucket) {
    const d = v instanceof Date ? v : new Date(v as any);
    if (!isNaN(d.getTime())) {
      return bucket === "month"
        ? d.toLocaleDateString("en-US", { month: "short", year: "numeric" })
        : d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
    }
  }
  return String(v);
}

/**
 * Resolve an op:"series" dataSource into an array of { label, value } rows via a
 * real SQL GROUP BY. Two modes:
 *   • category  — groupBy a normal column (e.g. status, priority)
 *   • time      — groupBy a date column + bucket:"day"|"week"|"month"
 *                 (compiled to Postgres date_trunc)
 * Charts bind `data: "{{sourceName}}"` with xKey:"label" and
 * series:[{ dataKey:"value" }]. Any failure degrades to [] so the chart shows
 * its empty state rather than a literal {{…}} binding — never blanks the page.
 */
export async function resolveSeries(
  source: SeriesSource,
  ctx: DataEngineContext = {},
): Promise<Array<{ label: string; value: number }>> {
  const entity = getEntity(source.entity);
  if (!entity) return [];
  const cols = entity.table as any;
  // A chart is a read. A revenue-by-month series over every tenant's rows
  // leaks the same data a list would, aggregated into a shape that looks
  // harmless.
  const hides = await _hidesFor(entity.table, ctx);
  const scope = [...await accessConditions(source.entity, entity, ctx, "read"),
                 ..._notHidden(hides, Object.keys(source.filter || {}))];

  const fn = source.agg?.fn || "count";

  // Slice-3 ledger: running_sum is a stateful per-row cumulative aggregate.
  // Not a GROUP BY — one output row per source row, ordered by orderByCol
  // (defaults to createdAt). The client uses it to render a running-balance
  // column alongside the raw transaction table.
  if (fn === "running_sum") {
    const fld = source.agg?.field;
    if (!fld || cols[fld] === undefined) return [];
    const orderName = source.orderByCol || "createdAt";
    if (cols[orderName] === undefined) return [];
    const orderCol = _asRead(source.entity, cols, orderName, ctx, hides); // it is the label, too
    const conds: SQL[] = [...scope];
    for (const [k, v] of Object.entries(withReader(source.filter, ctx, cols))) {
      if (cols[k] !== undefined) conds.push(eq(cols[k], v as any));
    }
    try {
      const _db = _testDb ?? db;
      const sealedRun = _unlessHidden(hides, fld, _sealedColumn(source.entity, cols, fld) ?? undefined);
      if (sealedRun) {
        // The running total of a sealed value, kept here (see _openSealedNumbers).
        let rq = (_db as any).select({ label: orderCol, sealed: sealedRun }).from(entity.table);
        if (conds.length) rq = rq.where(conds.length === 1 ? conds[0] : and(...conds));
        const rows: Array<{ label: unknown; sealed: unknown }> = await rq.orderBy(orderCol).limit(_SEALED_SCAN_ROWS);
        const values = await _openSealedNumbers(source.entity, fld, rows.map((r) => r.sealed), ctx);
        let total = 0;
        const out = rows.map((r, i) => {
          total += values[i] ?? 0;
          return { label: formatSeriesLabel(r.label, undefined), value: total };
        });
        return source.limit && source.limit > 0 ? out.slice(0, source.limit) : out;
      }
      // SUM(field) OVER (ORDER BY orderCol) — one running total per row.
      // Kept as `sql` fragment because drizzle doesn't model window fns yet.
      const running = sql<number>`SUM(${_asRead(source.entity, cols, fld, ctx, hides)}) OVER (ORDER BY ${orderCol})`;
      let q = (_db as any).select({ label: orderCol, value: running }).from(entity.table);
      if (conds.length) q = q.where(conds.length === 1 ? conds[0] : and(...conds));
      q = q.orderBy(orderCol);
      const rows: Array<{ label: unknown; value: unknown }> = await q;
      const out = rows.map((r) => ({
        // Format the anchor column: date-shaped columns get short-form dates,
        // everything else stringifies. The label doubles as the join key the
        // client uses when interleaving running values into the row list.
        label: formatSeriesLabel(r.label, undefined),
        value: Number(r.value ?? 0),
      }));
      return source.limit && source.limit > 0 ? out.slice(0, source.limit) : out;
    } catch {
      return [];
    }
  }

  const groupCol = cols[source.groupBy as string];
  if (groupCol === undefined) return [];

  // sum/avg/min/max need a real column that exists on the table.
  if (fn !== "count" && (!source.agg?.field || cols[source.agg.field] === undefined)) return [];

  const read = fn === "count" ? undefined : _asRead(source.entity, cols, source.agg!.field!, ctx, hides);
  const aggExpr =
    fn === "count" ? count() :
    fn === "sum"   ? sum(read) :
    fn === "avg"   ? avg(read) :
    fn === "min"   ? _extreme("min", cols[source.agg!.field!], read) :
                     _extreme("max", cols[source.agg!.field!], read);

  // Group expression: a whitelisted date_trunc bucket, or the raw column.
  const bucket = source.bucket && _SERIES_BUCKETS.has(source.bucket) ? source.bucket : undefined;
  // The bucket is inlined, as resolveQuery's is: bound, it was $1 in SELECT and
  // $2 in GROUP BY, which Postgres refuses, and every series by date was empty.
  const groupRead = _asRead(source.entity, cols, source.groupBy as string, ctx, hides);
  const labelExpr: any = bucket ? sql`date_trunc('${sql.raw(bucket)}', ${groupRead})` : groupRead;

  const conds: SQL[] = [...scope];
  for (const [k, v] of Object.entries(withReader(source.filter, ctx, cols))) {
    if (cols[k] !== undefined) conds.push(eq(cols[k], v as any));
  }

  try {
    const _db = _testDb ?? db;
    let rows: Array<{ label: unknown; value: unknown }>;
    const sealedAgg = fn !== "count"
      ? _unlessHidden(hides, source.agg?.field, _sealedColumn(source.entity, cols, source.agg?.field) ?? undefined) : null;
    if (sealedAgg) {
      // Grouped here, by the same label expression (see _openSealedNumbers).
      let rq = (_db as any).select({ label: labelExpr, sealed: sealedAgg, ...(cols.id ? { __id: cols.id } : {}) })
        .from(entity.table);
      if (conds.length) rq = rq.where(conds.length === 1 ? conds[0] : and(...conds));
      const each: Array<{ label: unknown; sealed: unknown }> = await rq.limit(_SEALED_SCAN_ROWS);
      const values = await _openSealedNumbers(source.entity, source.agg!.field!, each.map((r) => r.sealed), ctx);
      const groups = new Map<string, { label: unknown; values: Array<number | null> }>();
      each.forEach((r, i) => {
        const id = r.label instanceof Date ? r.label.toISOString() : JSON.stringify(r.label ?? null);
        const g = groups.get(id) ?? groups.set(id, { label: r.label, values: [] }).get(id)!;
        g.values.push(values[i]);
      });
      rows = [...groups.values()].map((g) => ({ label: g.label, value: _fold(fn, g.values) }));
    } else {
      let q = (_db as any).select({ label: labelExpr, value: aggExpr }).from(entity.table);
      if (conds.length) q = q.where(conds.length === 1 ? conds[0] : and(...conds));
      // By its place, when the application's condition is in it: that condition may
      // hold the reader's id, and bound twice Postgres reads two expressions.
      q = q.groupBy(_hiddenSql(hides, source.groupBy) ? sql.raw("1") : labelExpr);
      rows = await q;
    }

    let out = rows.map((r) => ({
      label: formatSeriesLabel(r.label, bucket),
      value: Number(r.value ?? 0),
      _raw: r.label,
    }));

    // Ordering: "value" → descending magnitude (category rankings); otherwise by
    // key — chronological for date buckets (sort the raw timestamps), else alpha.
    if (source.sort === "value") {
      out.sort((a, b) => b.value - a.value);
    } else if (bucket) {
      out.sort((a, b) => {
        const da = new Date(a._raw as any).getTime();
        const db2 = new Date(b._raw as any).getTime();
        return (isNaN(da) ? 0 : da) - (isNaN(db2) ? 0 : db2);
      });
    } else {
      out.sort((a, b) => a.label.localeCompare(b.label));
    }

    const trimmed = source.limit && source.limit > 0 ? out.slice(0, source.limit) : out;
    return trimmed.map(({ label, value }) => ({ label, value }));
  } catch {
    return [];
  }
}

// ─── Query Resolver (op:"query") ───

/** One number per row of a query: an aggregation over a column (or rows). */
export type QueryMeasure = {
  key: string;
  aggregation: "count" | "count_distinct" | "sum" | "avg" | "min" | "max";
  field?: string;
};

/** A grouping column; a date column may be truncated to a period. */
export type QueryDimension = {
  field: string;
  bucket?: "day" | "week" | "month" | "quarter" | "year";
  /** Number bands, in order: `from` ≤ value < `to`, an open end left out. */
  ranges?: QueryRange[];
};

export type QueryRange = { label?: string; from?: number; to?: number };

/** What a band is called on the axis when the Blueprint names none. */
export function rangeLabel(r: QueryRange): string {
  if (r.label) return r.label;
  if (r.from !== undefined && r.to !== undefined) return `${r.from}–${r.to}`;
  return r.from !== undefined ? `${r.from}+` : `under ${r.to}`;
}

/** The usable bands: finite ends, at least one of them, lower below upper. */
function validRanges(d: QueryDimension): QueryRange[] {
  const fin = (v: unknown) => v === undefined || (typeof v === "number" && Number.isFinite(v));
  return (d.ranges || []).filter((r) => r && fin(r.from) && fin(r.to)
    && (r.from !== undefined || r.to !== undefined)
    && (r.from === undefined || r.to === undefined || r.from < r.to));
}

/**
 * Shape of an op:"query" dataSource — measures by dimensions, the query every
 * chart and KPI reads. The Blueprint declares the same shape (`QuerySource`).
 *
 * `filter` is equality on the entity's own columns; an array value means "any
 * of". `range` narrows `timeField` (or the bucketed dimension) to a half-open
 * [from, to) window — the dashboard's date range.
 */
export type QuerySource = {
  name?: string;
  entity: string;
  op: "query";
  measures: QueryMeasure[];
  dimensions?: QueryDimension[];
  filter?: Record<string, unknown>;
  /** Conditions beyond equality, every one of which a row meets — Data Studio's words (QueryCondition). */
  where?: QueryCondition[];
  timeField?: string;
  /** The period the widget always reads on `timeField` — "today", "week",
   *  "month", "last_7_days", "last_30_days", "year", or one of Data Studio's
   *  names ("last_month", "this_quarter"…). Applied with `range`. */
  window?: string;
  range?: { from?: string | Date | null; to?: string | Date | null };
  sort?: { by: string; order?: "asc" | "desc" };
  limit?: number;
};

export type QueryRow = Record<string, string | number | boolean | null>;

export type QueryCondition = {
  field: string;
  op: "is" | "is_not" | "in" | "gt" | "gte" | "lt" | "lte" | "between" | "contains" | "empty" | "not_empty";
  value?: unknown;
};

/** A column that keeps dates or moments: its bounds are compared as dates. */
function _isDateColumn(col: any): boolean {
  const t = String(col?.columnType ?? "");
  return col?.dataType === "date" || /^PgDate|^PgTimestamp/i.test(t);
}

/** A column that keeps text: compared without regard to capitals, as Data Studio does. */
function _isTextColumn(col: any): boolean {
  return col?.dataType === "string" && !_isDateColumn(col);
}

/**
 * One condition as SQL, on the entity's own column. A value names the reader as
 * a filter does ("$user.id"). An unknown op or a value of the wrong shape adds
 * a condition that matches nothing — never one that quietly matches everything.
 */
export function conditionSql(c: QueryCondition, cols: Record<string, any>, ctx: DataEngineContext = {}): SQL | null {
  const col = cols[c.field];
  if (col === undefined) return null;
  const nothing = sql`false`;
  const own = (v: unknown) => (withReader({ [c.field]: v }, ctx, cols) as Record<string, unknown>)[c.field];
  const bound = (v: unknown) => {
    const x = own(v);
    if (_isDateColumn(col) && (typeof x === "string" || x instanceof Date)) {
      const d = asDate(x as any);
      return d ? dateBound(col, d) : x;
    }
    return x;
  };
  const text = _isTextColumn(col);
  switch (c.op) {
    case "empty": return or(isNull(col), sql`${col}::text = ''`) as SQL;
    case "not_empty": return and(isNotNull(col), sql`${col}::text <> ''`) as SQL;
    case "contains": return c.value === undefined || c.value === null ? nothing : ilike(sql`${col}::text` as any, `%${String(own(c.value))}%`);
    case "in": {
      if (!Array.isArray(c.value) || !c.value.length) return nothing;
      const vals = c.value.map(own);
      return text ? inArray(sql`lower(${col}::text)` as any, vals.map((v) => String(v).toLowerCase())) : inArray(col, vals as any[]);
    }
    case "between": {
      if (!Array.isArray(c.value) || c.value.length !== 2) return nothing;
      return and(gte(col, bound(c.value[0]) as any), lte(col, bound(c.value[1]) as any)) as SQL;
    }
    case "is": case "is_not": {
      if (c.value === undefined) return nothing;
      const v = own(c.value);
      if (text && typeof v === "string") {
        return c.op === "is" ? sql`lower(${col}::text) = lower(${v})` : sql`lower(${col}::text) <> lower(${v})`;
      }
      return c.op === "is" ? eq(col, v as any) : ne(col, v as any);
    }
    case "gt": return c.value === undefined ? nothing : gt(col, bound(c.value) as any);
    case "gte": return c.value === undefined ? nothing : gte(col, bound(c.value) as any);
    case "lt": return c.value === undefined ? nothing : lt(col, bound(c.value) as any);
    case "lte": return c.value === undefined ? nothing : lte(col, bound(c.value) as any);
  }
  return nothing;
}

const _QUERY_BUCKETS = new Set(["day", "week", "month", "quarter", "year"]);
const _QUERY_MAX_ROWS = 1000;

/** A truncated date as a label that also sorts: 2026-03-02, 2026-03, 2026-Q1, 2026. */
function bucketLabel(v: unknown, bucket: string): string | null {
  if (v === null || v === undefined) return null;
  const d = v instanceof Date ? v : new Date(v as any);
  if (isNaN(d.getTime())) return String(v);
  const iso = d.toISOString();
  if (bucket === "year") return iso.slice(0, 4);
  if (bucket === "quarter") return `${iso.slice(0, 4)}-Q${Math.floor(d.getUTCMonth() / 3) + 1}`;
  if (bucket === "month") return iso.slice(0, 7);
  return iso.slice(0, 10);
}

/** A date bound in the form its column keeps: a calendar date for a date
 *  column, the moment's text for a timestamp kept as text, the moment itself
 *  otherwise. A Date handed to a date column is refused by the driver ("The
 *  string argument must be of type string… Received an instance of Date"):
 *  AquaTrack's "today" tiles over DailySummary.date failed that way the
 *  moment they were given a period, and Home stopped opening (m1dck85j,
 *  2026-10-14). */
export function dateBound(col: unknown, d: Date): Date | string {
  const c = (col ?? {}) as { dataType?: unknown; columnType?: unknown };
  if (c.dataType === "string" && typeof c.columnType === "string") {
    if (/^PgDateString$/i.test(c.columnType)) {
      const p = (n: number) => String(n).padStart(2, "0");
      return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
    }
    if (/^PgTimestamp/i.test(c.columnType)) return d.toISOString();
  }
  return d;
}

function asDate(v: string | Date | null | undefined): Date | null {
  if (v === null || v === undefined || v === "") return null;
  const d = v instanceof Date ? v : new Date(v);
  return isNaN(d.getTime()) ? null : d;
}

/**
 * Resolve an op:"query" dataSource into tidy rows — one per combination of
 * dimension values, keyed by each dimension's field and each measure's key:
 *
 *   { measures: [{ key: "count", aggregation: "count" }],
 *     dimensions: [{ field: "createdAt", bucket: "month" }, { field: "status" }] }
 *   → [{ createdAt: "2026-01", status: "OPEN", count: 4 }, …]
 *
 * One GROUP BY, under the same access conditions as a list: a chart over every
 * tenant's rows leaks what the list would, aggregated into a harmless shape. A
 * foreign-key dimension gains a `<field>Label` companion, as list rows do, so
 * an axis reads names rather than ids.
 *
 * A measure or dimension naming a column the entity lacks is dropped rather
 * than failing the page; a query left with no measure resolves to [].
 */
/** `available` → "Available" / "Not available"; `isActive` → "Active" / "Not active". */
function booleanLabel(field: string, on: boolean): string {
  const words = field.replace(/^(is|has|can)(?=[A-Z])/, "").replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/[_-]+/g, " ").trim().toLowerCase();
  const name = words ? words[0].toUpperCase() + words.slice(1) : on ? "Yes" : "No";
  return on ? name : words ? `Not ${words}` : name;
}

export async function resolveQuery(
  source: QuerySource,
  ctx: DataEngineContext = {},
): Promise<QueryRow[]> {
  const entity = getEntity(source.entity);
  if (!entity) return [];
  const cols = entity.table as any;
  const hides = await _hidesFor(entity.table, ctx);
  const conds: SQL[] = [...await accessConditions(source.entity, entity, ctx, "read"),
                        ..._notHidden(hides, [...Object.keys(source.filter || {}), ...(source.where || []).map((c) => c?.field)])];

  const measures = (source.measures || []).filter((m) =>
    m && m.key && (m.aggregation === "count" || (m.field && cols[m.field] !== undefined)));
  if (!measures.length) return [];
  const dims = (source.dimensions || []).slice(0, 2).filter((d) => d && cols[d.field] !== undefined);

  const shape: Record<string, any> = {};
  const groupExprs: any[] = [];
  const bands = dims.map((d) => validRanges(d));
  dims.forEach((d, i) => {
    const bucket = d.bucket && _QUERY_BUCKETS.has(d.bucket) ? d.bucket : undefined;
    const read = _asRead(source.entity, cols, d.field, ctx, hides);
    // The bucket is whitelisted above, so it is inlined as a literal: the same
    // expression then appears verbatim in SELECT and GROUP BY, where two bound
    // parameters would read to Postgres as two different expressions.
    // A banded number groups by the INDEX of its band, for the same reason:
    // the ends are checked finite numbers, inlined; the labels never reach SQL.
    const expr = bands[i].length
      ? sql`CASE ${sql.join(bands[i].map((r, k) => {
          const conds = [
            r.from !== undefined ? sql`${read} >= ${sql.raw(String(Number(r.from)))}` : null,
            r.to !== undefined ? sql`${read} < ${sql.raw(String(Number(r.to)))}` : null,
          ].filter(Boolean) as SQL[];
          return sql`WHEN ${sql.join(conds, sql` AND `)} THEN ${sql.raw(String(k))}`;
        }), sql` `)} END`
      : bucket ? sql`date_trunc('${sql.raw(bucket)}', ${read})` : read;
    shape[`d${i}`] = expr;
    // By its place in the SELECT when the application's condition is in it (see resolveSeries).
    groupExprs.push(_hiddenSql(hides, d.field) ? sql.raw(String(i + 1)) : expr);
  });
  measures.forEach((m, i) => {
    const c = m.field ? _asRead(source.entity, cols, m.field, ctx, hides) : undefined;
    shape[`m${i}`] =
      m.aggregation === "count" ? (c ? count(c) : count()) :
      m.aggregation === "count_distinct" ? countDistinct(c) :
      m.aggregation === "sum" ? sum(c) :
      m.aggregation === "avg" ? avg(c) :
      m.aggregation === "min" ? _extreme("min", cols[m.field!], c) :
      m.aggregation === "median" ? sql`percentile_cont(0.5) within group (order by ${c})` :
                                _extreme("max", cols[m.field!], c);
  });

  for (const [k, v] of Object.entries(withReader(source.filter, ctx, cols))) {
    if (cols[k] === undefined || v === undefined) continue;
    if (Array.isArray(v)) { if (v.length) conds.push(inArray(cols[k], v as any[])); }
    else conds.push(eq(cols[k], v as any));
  }
  // Conditions beyond equality (a Studio report's): a condition on a column the entity lacks is a chart that
  // cannot be right, so it reads nothing rather than everything.
  for (const c of source.where || []) {
    const cond = c && cols[c.field] !== undefined ? conditionSql(c, cols, ctx) : sql`false`;
    if (cond) conds.push(cond);
  }
  const timeField = source.timeField && cols[source.timeField] !== undefined
    ? source.timeField
    : dims.find((d) => d.bucket)?.field;
  if (timeField && (source.range || source.window)) conds.push(..._notHidden(hides, [timeField]));
  if (timeField && source.range) {
    const from = asDate(source.range.from);
    const to = asDate(source.range.to);
    if (from) conds.push(gte(cols[timeField], dateBound(cols[timeField], from) as any));
    if (to) conds.push(lt(cols[timeField], dateBound(cols[timeField], to) as any));
  }
  // THE WIDGET'S OWN PERIOD, whatever range the page has: "Entries Logged
  // Today" counted every drink ever logged without it (m1dck85j).
  const windowFrom = timeField ? windowStart(source.window) : null;
  if (windowFrom) conds.push(gte(cols[timeField!], dateBound(cols[timeField!], windowFrom) as any));
  const windowTo = timeField ? windowEnd(source.window) : null;
  if (windowTo) conds.push(lt(cols[timeField!], dateBound(cols[timeField!], windowTo) as any));

  // Sort: an explicit measure key or dimension field; else chronological on a
  // bucketed axis; else the first measure, largest first (a ranking).
  const keyOf = (i: number) => dims[i].field;
  const sortBy = source.sort?.by;
  const sortMeasure = measures.findIndex((m) => m.key === sortBy);
  const sortDim = dims.findIndex((d) => d.field === sortBy);
  // A bucketed or banded axis reads in its own order; anything else is a ranking.
  const ordered0 = !!dims[0]?.bucket || bands[0]?.length > 0;
  const order = source.sort?.order ?? (sortMeasure >= 0 || (!sortBy && !ordered0) ? "desc" : "asc");
  const sortExpr =
    sortMeasure >= 0 ? shape[`m${sortMeasure}`] :
    sortDim >= 0 ? (_hiddenSql(hides, dims[sortDim].field) ? groupExprs[sortDim] : shape[`d${sortDim}`]) :
    ordered0 ? (_hiddenSql(hides, dims[0].field) ? groupExprs[0] : shape.d0) :
    dims.length ? shape.m0 : undefined;
  const limit = Math.min(Math.max(source.limit ?? _QUERY_MAX_ROWS, 1), _QUERY_MAX_ROWS);

  let raw: any[];
  const sealedOf = measures.map((m) => _unlessHidden(hides, m.field, _sealedColumn(source.entity, cols, m.field) ?? undefined));
  try {
    const _db = _testDb ?? db;
    if (sealedOf.some(Boolean)) {
      // A measure over a sealed field: the rows, grouped by the same
      // expressions and folded here (see _openSealedNumbers). The order and
      // the limit are applied below, as for any query.
      const rowShape: Record<string, any> = cols.id ? { __id: cols.id } : {};
      dims.forEach((_, i) => { rowShape[`d${i}`] = shape[`d${i}`]; });
      measures.forEach((m, i) => {
        if (sealedOf[i]) rowShape[`s${i}`] = sealedOf[i];
        else if (m.field) rowShape[`v${i}`] = _asRead(source.entity, cols, m.field, ctx, hides);
      });
      let rq = (_db as any).select(rowShape).from(entity.table);
      if (conds.length) rq = rq.where(conds.length === 1 ? conds[0] : and(...conds));
      const each: any[] = await rq.limit(_SEALED_SCAN_ROWS);
      // A count of sealed values needs none opened: it counts the seals.
      const opened = new Map<string, Promise<Array<number | null>>>();
      const series = await Promise.all(measures.map((m, i) => {
        if (!sealedOf[i]) return Promise.resolve(each.map((r) => (m.field ? r[`v${i}`] : 1)));
        if (m.aggregation === "count") return Promise.resolve(each.map((r) => r[`s${i}`]));
        if (!opened.has(m.field!)) {
          opened.set(m.field!, _openSealedNumbers(source.entity, m.field!, each.map((r) => r[`s${i}`]), ctx));
        }
        return opened.get(m.field!)!;
      }));
      const groups = new Map<string, { key: unknown[]; rows: number[] }>();
      each.forEach((r, j) => {
        const key = dims.map((_, i) => r[`d${i}`]);
        const id = JSON.stringify(key.map((v) => (v instanceof Date ? v.toISOString() : v ?? null)));
        (groups.get(id) ?? groups.set(id, { key, rows: [] }).get(id)!).rows.push(j);
      });
      if (!dims.length && !groups.size) groups.set("[]", { key: [], rows: [] });
      raw = [...groups.values()].map((g) => {
        const o: Record<string, unknown> = {};
        g.key.forEach((v, i) => { o[`d${i}`] = v; });
        measures.forEach((m, i) => { o[`m${i}`] = _fold(m.aggregation, g.rows.map((j) => series[i][j])); });
        return o;
      });
    } else {
      let q = (_db as any).select(shape).from(entity.table);
      if (conds.length) q = q.where(conds.length === 1 ? conds[0] : and(...conds));
      if (groupExprs.length) q = q.groupBy(...groupExprs);
      if (sortExpr) q = q.orderBy(order === "asc" ? asc(sortExpr) : desc(sortExpr));
      q = q.limit(limit);
      raw = await q;
    }
  } catch (err) {
    console.warn(`[data-engine] query ${source.entity} failed:`, err);
    return [];
  }

  // A value in no band is left out: it belongs to no group the chart draws.
  if (bands.some((b) => b.length)) raw = raw.filter((r: any) => dims.every((_, i) => !bands[i].length || r[`d${i}`] !== null && r[`d${i}`] !== undefined));
  const bandOrder: Array<Record<string, number>> = bands.map((b) => Object.fromEntries(b.map((r, k) => [rangeLabel(r), k])));
  const rows: Array<QueryRow & { __sort?: number | string | null }> = raw.map((r: any) => {
    const out: QueryRow = {};
    dims.forEach((d, i) => {
      const v = r[`d${i}`];
      out[keyOf(i)] = bands[i].length ? rangeLabel(bands[i][Number(v)] ?? {})
        : d.bucket ? bucketLabel(v, d.bucket)
        : v === null || v === undefined ? null
        : v instanceof Date ? v.toISOString()
        // A yes/no group stays yes or no: as the string "false" it was true
        // to every `row.available ? … : …` written against it.
        : typeof v === "number" || typeof v === "boolean" ? v : String(v);
    });
    // sum/avg arrive as numeric strings from the driver; a missing group is 0.
    measures.forEach((m, i) => {
      const v = Number(r[`m${i}`] ?? 0);
      out[m.key] = Number.isFinite(v) ? v : 0;
    });
    // A YES/NO GROUP IS NAMED, NOT PRINTED. F&B's availability chart read
    // "true" and "false" (fxa532bj, 2026-10-02). The value stays for the
    // caller; `<field>Label` is what a chart shows, as for a foreign key.
    dims.forEach((d) => {
      const v = out[keyOf(dims.indexOf(d))];
      if (typeof v === "boolean") out[`${d.field}Label`] = booleanLabel(d.field, v);
    });
    return out;
  });

  // The same order again in JS: the driver's order for a bucketed label is
  // the timestamp's, and this keeps the result right whatever produced it.
  // A BREAKDOWN BY A NUMBER READS IN THE NUMBER'S ORDER. A rating
  // distribution came back as a ranking — 2, 4, 1, 3, 5 on the axis, most
  // books first (looktest on UAT, 2026-09-27). With no sort declared, an
  // axis whose every value is a number is ordered by it, ascending.
  const numeric0 = !sortBy && !ordered0 && dims.length > 0 && rows.length > 0
    && rows.every((r) => r[keyOf(0)] !== null && r[keyOf(0)] !== "" && Number.isFinite(Number(r[keyOf(0)])));
  if (numeric0) {
    for (const r of rows) r[keyOf(0)] = Number(r[keyOf(0)]);
  }
  const sortKey = sortMeasure >= 0 ? measures[sortMeasure].key
    : sortDim >= 0 ? keyOf(sortDim)
    : ordered0 || numeric0 ? keyOf(0)
    : dims.length ? measures[0].key : undefined;
  if (sortKey) {
    const dir = (numeric0 ? "asc" : order) === "asc" ? 1 : -1;
    // A band sorts by its position, not its label ("under 18" before "18–30").
    const bandIdx = dims.findIndex((d) => d.field === sortKey);
    const rank = bandIdx >= 0 && bands[bandIdx].length ? bandOrder[bandIdx] : null;
    rows.sort((a, b) => {
      const x = rank ? rank[String(a[sortKey])] : a[sortKey], y = rank ? rank[String(b[sortKey])] : b[sortKey];
      if (x === y) return 0;
      if (x === null) return 1;
      if (y === null) return -1;
      return (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y))) * dir;
    });
  }
  const out = rows.slice(0, limit);
  await attachFkLabels(source.entity, entity, out, ctx);
  return out;
}

// ─── Search Resolver (op:"search") ───

/** Shape of an op:"search" dataSource — a full-text search across one or
 *  more entities' `_search` tsvector columns. Emitted by schema_builder for
 *  every column flagged `search: true`. Multi-entity search is first-class:
 *  results are ts_rank-merged across entities and capped at `limit`.
 *
 *  columns  — optional restriction to specific searchable columns; defaults
 *             to every searchable column on the entity per the manifest.
 *  snippet  — when true (default), ts_headline returns the matched snippet
 *             with `<b>…</b>` highlights around hits.
 *  limit    — cap on total results after cross-entity merge. Defaults to 20.
 */
type SearchSource = {
  name: string;
  op: "search";
  entities: string[];
  q: string;
  columns?: string[];
  snippet?: boolean;
  limit?: number;
};

/** A single search hit. `entity` is the ORIGINAL entity name the caller
 *  passed on `entities[]`. `snippet` is HTML (safe — Postgres ts_headline
 *  emits `<b>…</b>` markup only). Extra primary-field props on the row are
 *  spread — the caller decides which to render. */
type SearchHit = {
  id: unknown;
  entity: string;
  snippet: string;
  rank: number;
  [key: string]: unknown;
};

const _SEARCH_DEFAULT_LIMIT = 20;

/**
 * Resolve an op:"search" dataSource to a ranked list of hits across every
 * entity in ``source.entities``. Uses the `_search` tsvector columns +
 * plainto_tsquery + ts_rank; ts_headline emits the snippet unless
 * ``snippet:false`` (skips the headline call — faster on huge queries).
 *
 * Empty query → []. Unknown entity → skipped silently (never errors).
 * Any single-entity query failure degrades to [] for THAT entity; other
 * entities in the batch still return their rows.
 *
 * All user input rides through parameter binding — no string concat, no
 * SQL injection surface. `plainto_tsquery` handles the tsquery escaping.
 */
export async function resolveSearch(
  source: SearchSource,
  ctx: DataEngineContext = {},
): Promise<SearchHit[]> {
  const q = String(source.q ?? "").trim();
  if (!q) return [];
  const entities = Array.isArray(source.entities) ? source.entities : [];
  if (entities.length === 0) return [];
  const wantSnippet = source.snippet !== false;
  const limit = source.limit && source.limit > 0 ? source.limit : _SEARCH_DEFAULT_LIMIT;

  const _db = _testDb ?? db;

  const perEntityRows = await Promise.all(entities.map(async (entityName): Promise<SearchHit[]> => {
    const entity = getEntity(entityName);
    if (!entity) return [];
    const cols = entity.table as any;

    // Which `_search` columns does this entity carry? The runtime manifest
    // is the authority — never guess.
    const allSearchable = searchableColumnsFor(entityName);
    if (allSearchable.length === 0) return [];
    const wanted = Array.isArray(source.columns) && source.columns.length > 0
      ? source.columns.filter((c) => allSearchable.includes(c))
      : allSearchable;
    if (wanted.length === 0) return [];

    // Pick a primary display column: the first searchable column that
    // exists on the table. Callers get {id, snippet, rank, <primary>: value}.
    const primaryCol = wanted.find((c) => cols[c] !== undefined) || wanted[0];
    const hides = await _hidesFor(entity.table, ctx);

    // Build the tsvector expression: OR the requested `_search` columns
    // together so a single tsquery match on any covered column returns
    // the row. Skips columns the drizzle table doesn't carry (registry
    // drift safety — never blow up).
    // A field hidden from this reader holds no words on the rows it is hidden on.
    const vectorCols = wanted
      .filter((c) => cols[`${c}_search`] !== undefined)
      .map((c) => {
        const hidden = _hiddenSql(hides, c);
        return hidden ? sql`CASE WHEN ${hidden} THEN ''::tsvector ELSE ${cols[`${c}_search`]} END` : cols[`${c}_search`];
      });
    if (vectorCols.length === 0) return [];

    // Combine multiple _search columns via ||. Single-column path avoids
    // the concat.
    const vectorExpr = vectorCols.length === 1
      ? sql`${vectorCols[0]}`
      : sql.join(vectorCols.map((v: any) => sql`${v}`), sql` || `);

    // `plainto_tsquery` — treats `q` as a plain phrase; escapes operators;
    // safe with any user input via parameter binding.
    const tsq = sql`plainto_tsquery('english', ${q})`;
    const rankExpr = sql<number>`ts_rank(${vectorExpr}, ${tsq})`;

    // Snippet — ts_headline over the PRIMARY plaintext column (not the
    // tsvector — headline needs the original text). Falls back to empty
    // string when the caller opted out.
    const primaryPlainCol = cols[primaryCol];
    const snippetExpr = wantSnippet && primaryPlainCol !== undefined
      ? sql<string>`ts_headline('english', coalesce(${_unlessHidden(hides, primaryCol, primaryPlainCol)}, ''), ${tsq})`
      : sql<string>`''`;

    // Ownership predicate first — a search that matches rows the caller may
    // not read hands them the contents a snippet at a time.
    const conds: SQL[] = [
      sql`${vectorExpr} @@ ${tsq}`,
      ...await accessConditions(entityName, entity, ctx, "read"),
    ];
    for (const [k, v] of Object.entries(withReader(source.filter, ctx, cols))) {
      if (cols[k] !== undefined) conds.push(eq(cols[k], v as any), ..._notHidden(hides, [k]));
    }

    try {
      const selectShape: Record<string, any> = {
        id: cols.id,
        rank: rankExpr,
        snippet: snippetExpr,
      };
      // Include the primary column value when the column exists on the
      // table so callers can render a title without a second query.
      if (primaryPlainCol !== undefined) {
        selectShape[primaryCol] = primaryPlainCol;
      }
      // A SENSITIVE TITLE IS NOT SHOWN TO WHO MAY NOT READ IT. The title and its
      // snippet came back as stored: a column masked on every row, or on the
      // rows `maskWhere` names (a confidential employer's name), was returned in
      // the clear to anyone who searched. The columns its condition names are
      // fetched with it, and the title is blanked on the rows it is masked on.
      const titleSpec = sensitiveColumnsFor(entityName)[primaryCol];
      const titleHidden = !!titleSpec && !_canReaderUnmask(titleSpec, ctx.user?.role);
      if (titleHidden) for (const k of _maskWhereColumns(titleSpec)) if (cols[k] !== undefined) selectShape[`__mw_${k}`] = cols[k];
      let qb = (_db as any).select(selectShape).from(entity.table);
      qb = qb.where(conds.length === 1 ? conds[0] : and(...conds));
      qb = qb.orderBy(desc(rankExpr));
      // Cap per-entity to the total limit so the merge below has a small
      // window to sort — a page of 20 total from 3 entities never needs
      // >20 rows from any one entity.
      qb = qb.limit(limit);
      const rows: any[] = await qb;
      await _hideOnRows(entity.table, rows, ctx, hides);
      return rows.map((r) => {
        const cond: Record<string, any> = {};
        for (const k of _maskWhereColumns(titleSpec)) if (`__mw_${k}` in r) cond[k] = r[`__mw_${k}`];
        const blank = titleHidden && _maskedOnRow(titleSpec!, cond);
        return {
          id: r.id,
          entity: entityName,
          snippet: blank ? "" : String(r.snippet ?? ""),
          rank: Number(r.rank ?? 0),
          ...(primaryPlainCol !== undefined ? { [primaryCol]: blank ? null : r[primaryCol] } : {}),
        };
      });
    } catch {
      return [];
    }
  }));

  // Merge + rank-sort + cap. Ranking is by ts_rank descending — matches the
  // per-entity ORDER BY so a same-entity block stays grouped by relevance.
  const merged = perEntityRows.flat();
  merged.sort((a, b) => b.rank - a.rank);
  return merged.slice(0, limit);
}

// ─── Similarity Resolver (op:"similar") ───

/** An op:"similar" dataSource: records of `entity` ranked by the distance of
 *  their `field` embedding to the query. Projected from the Blueprint's
 *  PageDataSource; the query comes from the page URL, not the source. */
export type SimilarSource = {
  op: "similar";
  entity: string;
  /** The embedding field to rank by; the entity's first when omitted. */
  field?: string;
  limit?: number;
};

export type SimilarQuery = { image?: unknown; text?: unknown };

const _SIMILAR_DEFAULT_LIMIT = 12;
const _SIMILAR_MAX_LIMIT = 100;

/**
 * Nearest neighbours by cosine distance over the entity's HNSW index. Each row
 * comes back as the record the caller may read (scoped, masked, FK-labelled,
 * vectors removed) plus `similarity`, 0–100.
 *
 * No query → []. The embedding service unreachable → EmbeddingUnavailable,
 * because an empty result would read as "nothing looks like this".
 */
export async function resolveSimilar(
  source: SimilarSource,
  query: SimilarQuery,
  ctx: DataEngineContext = {},
): Promise<Array<Record<string, any>>> {
  const entity = getEntity(source.entity);
  if (!entity) throw new Error(`Unknown entity: ${source.entity}`);
  const cols = embeddingColumnsFor(getTableName(entity.table as any));
  const col = source.field ? cols.find((c) => c.property === source.field) : cols[0];
  if (!col) {
    throw new Error(`${source.entity} has no embedding field${source.field ? ` "${source.field}"` : ""} to rank by`);
  }
  const vector = await embedQuery(query);
  if (!vector) return [];

  const column = (entity.table as any)[col.property];
  const literal = `[${vector.join(",")}]`;
  const distance = sql<number>`(${column} <=> ${literal}::vector)`;
  const hides = await _hidesFor(entity.table, ctx);
  const where = allOf([sql`${column} IS NOT NULL`, ..._notHidden(hides, [col.property]),
                       ...await accessConditions(source.entity, entity, ctx, "read")]);
  const limit = Math.min(Math.max(Number(source.limit) || _SIMILAR_DEFAULT_LIMIT, 1), _SIMILAR_MAX_LIMIT);

  const _db = _testDb ?? db;
  const rows: any[] = await (_db as any)
    .select({ ...getTableColumns(entity.table as any), __distance: distance })
    .from(entity.table)
    .where(where)
    .orderBy(distance)
    .limit(limit);

  const out = rows.map(({ __distance, ...row }) => ({
    ...row,
    // Cosine distance is 0 for the same direction and 2 for the opposite one.
    similarity: Math.max(0, Math.min(100, Math.round((1 - Number(__distance)) * 100))),
  }));
  const reads: ReadAudit = [];
  await Promise.all(out.map((r) => _maskOrUnmaskOnRead(source.entity, r, ctx, reads)));
  await _flushReadAudit(reads);
  await _hideOnRows(entity.table, out, ctx, hides);
  await attachFkLabels(source.entity, entity, out, ctx);
  return out;
}

// ─── Error Classes ───

export class ValidationError extends Error {
  errors: string[];
  constructor(errors: string[]) {
    super(errors.join(", "));
    this.name = "ValidationError";
    this.errors = errors;
  }
}

export class NotFoundError extends Error {
  constructor(entity: string, id: string) {
    super(`${entity} with id ${id} not found`);
    this.name = "NotFoundError";
  }
}

// ─── Initialization ───

export function isInitialized() {
  return _initialized;
}

export function markInitialized() {
  _initialized = true;
}

// ── Wave 5 Extensions: Aggregations + Saved Views + Cursor Pagination ──

// Import aggregation helpers (generated apps import from the data-engine subdir)
import type { AggregationQuery } from "./data-engine/aggregations";

/**
 * Route handler stub: POST /api/data/{table}/aggregate
 *
 * Body shape:
 *   { fn: "count"|"sum"|"avg"|"min"|"max", field?: string,
 *     groupBy?: string[], filter?: Record<string, any> }
 *
 * The actual executeAggregation is in data-engine/aggregations.ts — generated
 * apps import it directly. This stub shows the intended route signature.
 */
export async function handleAggregate(table: string, body: any) {
  const { executeAggregation } = await import("./data-engine/aggregations");
  const query: AggregationQuery = {
    table,
    fn: body.fn,
    field: body.field,
    groupBy: body.groupBy,
    filter: body.filter,
  };
  return executeAggregation(db, query);
}

// ─── Cursor-based Pagination ───

interface ListQuery {
  table: string;
  filter?: Record<string, any>;
  sortBy?: { field: string; direction: "asc" | "desc" };
  cursor?: string;         // base64-encoded last-item key
  limit?: number;          // default 50, max 200
}

/**
 * Paginate a table using cursor-based pagination.
 *
 * NOTE: This is a sketch for Drizzle ORM. Adapt to the actual ORM in use.
 * The cursor is a base64-encoded JSON string of the last row's ID.
 */
export async function handleListPaginated(table: string, query: ListQuery) {
  const limit = Math.min(query.limit ?? 50, 200);
  let qb = (db as any).select().from((db as any)[table]);
  if (query.filter) {
    for (const [k, v] of Object.entries(query.filter)) {
      qb = qb.where((db as any)[table][k].eq(v));
    }
  }
  if (query.sortBy) {
    qb = qb.orderBy((db as any)[table][query.sortBy.field][query.sortBy.direction]());
  }
  if (query.cursor) {
    const lastKey = JSON.parse(atob(query.cursor));
    qb = qb.where((db as any)[table].id.gt(lastKey));   // assumes ID-based cursor
  }
  qb = qb.limit(limit + 1);  // +1 to detect hasMore

  const rows = await qb;
  const hasMore = rows.length > limit;
  const visible = rows.slice(0, limit);
  const nextCursor = hasMore ? btoa(JSON.stringify(visible[visible.length - 1].id)) : null;
  return { rows: visible, nextCursor, hasMore };
}
