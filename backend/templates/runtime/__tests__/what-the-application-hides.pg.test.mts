/**
 * `src/lib/app-hooks/reads.ts` over a REAL Postgres: the SHIPPED data-engine.ts,
 * export route and notifications route, the real drizzle, and an application's
 * hook whose condition hangs on another record and binds the reader's id.
 *
 * A job board: an application keeps a copy of its employer's name, which a
 * candidate may not read while its job is confidential, until the application
 * reaches the interview. Run by run-reads-hook-tests.sh.
 */
import { pathToFileURL } from "node:url";
import { mkdtempSync } from "node:fs";
import { installHarness, ok, eqJson, throwsNamed, done } from "./_harness.mts";

const APP = process.env.FORGE_TEST_MODULES!;
const at = (p: string) => pathToFileURL(`${APP}/${p}`).href;
const hook = `
  import { sql } from "drizzle-orm";
  const mode = () => globalThis.__MODE__ || "";
  export const HIDEABLE = { applications: ["employer", "note"], jobs: ["organisationId", "city"], organisations: ["name"], forge_notifications: ["title"] };
  const early = (s) => sql\`\${s} NOT IN ('interview', 'offer')\`;
  export async function hideOnRead(reader, ask) {
    if (mode() === "throws") throw new Error("the hook is broken");
    if (mode() === "nonsense") return "hide it";
    if (mode() === "strange") return [{ when: true, fields: { password: null } }];
    if (mode() === "badsql") return [{ when: sql\`no_such_column = 1\`, fields: { employer: null, note: null } }];
    if (mode() === "null") return [{ when: sql\`NULL::boolean\`, fields: { employer: "Hidden" } }];
    if (reader && reader.role !== "Candidate") return null;
    const c = ask.columns;
    if (ask.table === "applications") return [{ when: sql\`\${early(c.status)} AND EXISTS (SELECT 1 FROM jobs j WHERE j.id = \${c.jobId} AND j.confidential)\`,
      fields: { employer: "Confidential employer" } }];
    if (ask.table === "jobs") return [{ when: sql\`\${c.confidential} AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.job_id = \${c.id} AND a.candidate_id = \${reader?.id ?? ""} AND NOT (\${early(sql.raw("a.status"))}))\`,
      fields: { organisationId: null, organisationIdLabel: "Confidential employer" } }];
    if (ask.table === "organisations") return [{ when: sql\`\${c.secret}\`, fields: { name: "Confidential employer" } }];
    if (ask.table === "forge_notifications") return [{ when: true, fields: { title: (v) => String(v).replace("Acme", "Confidential employer") } }];
    return null;
  }
`;
const none = "export const x = 1;";
installHarness({
  stubs: {
    "@/db": "export const db = globalThis.__DB__;",
    "@/auth": "export const auth = async () => (globalThis.__ME__ ? { user: globalThis.__ME__ } : null);",
    "@/lib/app-hooks/reads": hook,
    "@/lib/entity-access": "export const ENTITY_ACCESS = { applications: { read: ['Candidate', 'Staff'] }, jobs: { read: ['*'] } };",
    "@/lib/sensitive-columns": "export const SENSITIVE_COLUMNS = {};",
    "@/lib/app-access": "export const actorOf = (u) => u; export const refusedAt = async () => null; export const sessionActor = async () => null;",
    "@/lib/audit": "export const regulated = () => false;",
    "./embedding-columns": "export const EMBEDDING_DIMENSIONS = 512;\nexport const embeddingColumnsFor = () => [];\n",
    "./fk-roles": "export const FK_ROLES = {}; export const fkRole = () => undefined; export const isDomainFk = () => false;\n",
    // `note` is masked for a candidate on every row AND may be hidden: the two compose.
    "./sensitive-columns": "export const sensitiveColumnsFor = () => ({});\n",
    "./ownership-rules": "const own = [{ entity: 'Application', column: 'candidateId', kind: 'scope', scope: 'user', unscopedRoles: ['Staff'] }];\n" +
      "export const ownershipRulesFor = (e) => /^applications?$/i.test(e) ? own : []; export const OWNERSHIP_RULES = {};\n",
    "./searchable-columns": "export const searchableColumnsFor = (e) => /^applications?$/i.test(e) ? ['employer', 'note'] : /^organisations?$/i.test(e) ? ['name'] : [];\n",
    "./sensitive-crypto": "export const encryptSensitive = async (v) => v; export const decryptSensitive = async (v) => v; export const mask = (v) => v; export const looksMasked = () => false;\n",
    "@/lib/rules": "export const filterFields = async (_e, r) => r; export const validateEntity = async () => ({ valid: true, errors: [] });\n" +
      "export const evaluateRuleSet = async () => ({ errors: [], patches: {}, sideEffects: [] }); export const rowAccessRulesFor = async () => [];\n",
    "./events/bus": "export const emitEventAndProcess = async (type, e) => { (globalThis.__EVENTS__ ??= []).push(JSON.parse(JSON.stringify({ type, ...e }))); };\n",
    "./append-only-entities": "export const isAppendOnly = () => false;",
    "@/lib/workflows": none,
  },
  redirect: {
    "drizzle-orm": `${APP}/drizzle-orm/index.js`,
    "drizzle-orm/pg-core": `${APP}/drizzle-orm/pg-core/index.js`,
    "@/lib/data-engine": new URL("../data-engine.ts", import.meta.url).pathname,
    "@/db/schema": new URL("./reads-hook-schema.mts", import.meta.url).pathname,
    "@/db/schema/_forge_notifications": new URL("./reads-hook-schema.mts", import.meta.url).pathname,
  },
});

const { drizzle } = await import(at("drizzle-orm/postgres-js/index.js"));
const postgres = (await import(at("postgres/src/index.js"))).default;
const client = postgres(process.env.FORGE_TEST_PG!, { onnotice: () => {} });
(globalThis as any).__DB__ = drizzle(client);
await client.unsafe(`
  DROP TABLE IF EXISTS organisations, jobs, applications, forge_notifications, forge_events;
  CREATE TABLE organisations (id text primary key, name text, secret boolean, name_search tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(name, ''))) STORED);
  CREATE TABLE jobs (id text primary key, title text, organisation_id text, city text, confidential boolean, created_at timestamp default now());
  CREATE TABLE applications (id text primary key default gen_random_uuid()::text, job_id text, candidate_id text, status text, employer text, note text, score integer, created_at timestamp default now(),
    employer_search tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(employer, ''))) STORED,
    note_search tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(note, ''))) STORED);
  CREATE TABLE forge_notifications (id text primary key, title text, message text, user_id text, role text, read boolean default false, created_at timestamp default now());
  CREATE TABLE forge_events (id text primary key, type text, payload jsonb);
  INSERT INTO organisations (id, name, secret) VALUES ('o1', 'Acme', false), ('o2', 'Beta', false), ('o3', 'Zenith', true);
  INSERT INTO jobs (id, title, organisation_id, city, confidential) VALUES
    ('j1', 'Nurse', 'o1', 'Riyadh', true), ('j2', 'Doctor', 'o2', 'Jeddah', false), ('j3', 'Porter', 'o1', 'Riyadh', true);
  INSERT INTO applications (id, job_id, candidate_id, status, employer, note, score) VALUES
    ('a1', 'j1', 'c1', 'applied', 'Acme', 'mine', 10), ('a2', 'j2', 'c1', 'applied', 'Beta', 'mine', 20), ('a3', 'j3', 'c1', 'interview', 'Acme', 'mine', 30),
    ('a4', 'j1', 'c2', 'applied', 'Acme', 'theirs', 40);
  INSERT INTO forge_notifications (id, title, message, user_id) VALUES ('n1', 'Acme has read your application', 'm', 'c1');
  INSERT INTO forge_events (id, type, payload) VALUES ('e1', 'applications.created', '{"entity":{"employer":"Acme"}}');
`);

const dir = mkdtempSync("/tmp/reads-hook-");
const { mkdirSync, writeFileSync } = await import("node:fs");
mkdirSync(`${dir}/src/lib`, { recursive: true });
writeFileSync(`${dir}/src/lib/fk-labels.json`, JSON.stringify({ jobs: { organisationId: { targetEntity: "Organisation", labelField: "name" } } }));
process.chdir(dir);
const S: any = await import("./reads-hook-schema.mts");
const e: any = await import("../data-engine.ts");
for (const n of ["organisations", "jobs", "applications", "forgeNotifications", "forgeEvents"]) e.registerEntity(n, S[n], { slug: n });
e.markInitialized();

const c1 = { user: { id: "c1", role: "Candidate" } }, staff = { user: { id: "s1", role: "Staff" } }, visitor = {};
const err = console.error; const quiet = () => { console.error = () => {}; }; const loud = () => { console.error = err; };
const by = (rows: any[], f: string) => Object.fromEntries(rows.map((r) => [r.id, r[f]]).sort());
const CE = "Confidential employer";

// ── rows ────────────────────────────────────────────────────────────────
let r = await e.query("Application", {}, c1);
eqJson(by(r.data, "employer"), { a1: CE, a2: "Beta", a3: "Acme" }, "a list hides the name only while its job is confidential and the stage is early");
ok(!JSON.stringify(r.data.find((x: any) => x.id === "a1")).toLowerCase().includes("acme"), "nothing else on the row says it (the search words went too)");
eqJson(by((await e.query("Application", {}, staff)).data, "employer"), { a1: "Acme", a2: "Beta", a3: "Acme", a4: "Acme" }, "another role reads it as it is");
eqJson((await e.findById("applications", "a1", c1)).employer, CE, "one record");
eqJson(by(await e.findByIds("Application", ["a1", "a3"], c1), "employer"), { a1: CE, a3: "Acme" }, "many by id");
eqJson((await e.findById("applications", "a1", { ...c1, via: "workflow:submit" })).employer, "Acme", "a process's own step reads the value");
eqJson((await e.findById("Organisation", "o3", visitor)).name, CE, "a signed-out visitor is asked about, too");

// ── labels, and a foreign key emptied ───────────────────────────────────
r = await e.query("Job", {}, c1);
eqJson(by(r.data, "organisationId"), { j1: null, j2: "o2", j3: "o1" }, "the key is emptied, but for the job whose interview they reached (the reader's id is bound)");
eqJson(by(r.data, "organisationIdLabel"), { j1: CE, j2: "Beta", j3: "Acme" }, "and the label says what the application says");
await client`update jobs set organisation_id = 'o3' where id = 'j2'`;
eqJson(by((await e.query("Job", {}, c1)).data, "organisationIdLabel").j2, CE, "a label is held to what is hidden on the record it names");
await client`update jobs set organisation_id = 'o2' where id = 'j2'`;

// ── asking for it ───────────────────────────────────────────────────────
r = await e.query("Application", { filters: { employer: "Acme" } }, c1);
eqJson([r.data.map((x: any) => x.id), Number(r.total)], [["a3"], 1], "a filter by the value does not find the rows it is hidden on, nor count them");
r = await e.query("Job", { filters: { organisationId: "o1" } }, visitor);
eqJson([r.data.length, Number(r.total)], [0, 0], "the jobs of an employer do not list its confidential ones");
r = await e.query("Application", { search: "Acme" }, c1);
ok(e && r.data.every((x: any) => x.id !== "a1"), "a search box does not find them");
r = await e.resolveSearch({ op: "search", entities: ["Application"], q: "Acme" }, c1);
eqJson(r.map((x: any) => x.id), ["a3"], "full-text search by the hidden word");
r = await e.resolveSearch({ op: "search", entities: ["Application"], q: "mine" }, c1);
eqJson(by(r, "employer"), { a1: CE, a2: "Beta", a3: "Acme" }, "found by another field, its title is what the application says");
ok(!JSON.stringify(r.find((x: any) => x.id === "a1")).includes("Acme"), "and its snippet says nothing");
r = await e.query("Application", { sort: "employer", order: "asc" }, c1);
eqJson(r.data.map((x: any) => x.id), ["a3", "a2", "a1"], "sorted by it, the hidden ones come together at the end, not in the name's place");

// ── counts and charts ───────────────────────────────────────────────────
const agg = async (m: any, c: any, entity = "Application") => (await e.resolveAggregate({ name: "a", op: "aggregate", entity, metrics: { v: m } }, c)).v;
eqJson(await agg({ fn: "count", filter: { employer: "Acme" } }, c1), 1, "a count by the value");
eqJson(await agg({ fn: "count", filter: { organisationId: "o1" } }, c1, "Job"), 1, "a count by the key");
eqJson(await agg({ fn: "count", filter: { organisationId: { in: "Organisation", where: { name: "Acme" } } } }, c1, "Job"), 1, "a count through the key");
eqJson(await agg({ fn: "count", filter: { jobId: { in: "Job", where: { organisationId: "o1" } } } }, c1), 1, "a count through another record's key");
eqJson(await agg({ fn: "count" }, c1), 3, "a plain count is unchanged");
const q = (x: any, c: any, entity = "Application") => e.resolveQuery({ name: "q", op: "query", entity, measures: [{ key: "n", aggregation: "count" }], dimensions: [], ...x }, c);
eqJson((await q({ dimensions: [{ field: "employer" }], sort: { by: "employer", order: "asc" } }, c1)).map((x: any) => [x.employer, x.n]), [["Acme", 1], ["Beta", 1], [null, 1]], "a chart grouped and sorted by it");
eqJson((await q({ dimensions: [{ field: "organisationId" }] }, c1, "Job")).map((x: any) => [x.organisationId, x.n]).sort(), [[null, 1], ["o1", 1], ["o2", 1]], "grouped where the condition binds the reader's id");
eqJson((await q({ dimensions: [{ field: "title" }, { field: "organisationId" }] }, c1, "Job")).length, 3, "a second dimension with it");
eqJson((await q({ where: [{ field: "employer", op: "contains", value: "cm" }] }, c1))[0].n, 1, "a chart's own condition");
eqJson((await q({ measures: [{ key: "n", aggregation: "count_distinct", field: "organisationId" }] }, c1, "Job"))[0].n, 2, "a distinct count");
r = await e.resolveSeries({ name: "s", op: "series", entity: "Job", groupBy: "organisationId" }, c1);
eqJson(r.map((x: any) => [x.label, x.value]).sort(), [["o1", 1], ["o2", 1], ["—", 1]].sort(), "a series grouped by it");
eqJson((await e.resolveSeries({ name: "s", op: "series", entity: "Job", groupBy: "organisationId" }, staff)).length, 2, "and as it is for another role");

// ── writes ──────────────────────────────────────────────────────────────
const w = await e.update("applications", "a1", { employer: CE, note: "changed" }, c1);
eqJson([w.data.employer, w.data.note], [CE, "changed"], "a save answers as a read does");
eqJson([...(await client`select employer, note from applications where id = 'a1'`)].map((x) => [x.employer, x.note]), [["Acme", "changed"]], "and the word shown instead is not saved over the value");
await new Promise((f) => setTimeout(f, 50));
ok(JSON.stringify((globalThis as any).__EVENTS__ ?? []).includes('"employer":"Acme"'), "the event of it carries the record as it is");
const made = await e.create("applications", { jobId: "j1", candidateId: "c1", status: "applied", employer: "Acme" }, c1);
eqJson(made.data.employer, CE, "a create answers as a read does");
eqJson((await e.remove("applications", made.data.id, c1)).data.employer, CE, "and so does a delete");

// ── it fails closed ─────────────────────────────────────────────────────
quiet();
for (const mode of ["throws", "nonsense", "strange", "badsql"]) {
  (globalThis as any).__MODE__ = mode;
  const rows = (await e.query("Application", {}, staff)).data;
  ok(rows.length === 4 && rows.every((x: any) => x.employer === null && x.note === null && x.score !== null), `${mode}: what it may hide reads as empty, the rest as it is`);
}
eqJson(await q({ dimensions: [{ field: "employer" }] }, staff), [], "badsql: a chart of it draws nothing");
(globalThis as any).__MODE__ = "null";
ok((await e.query("Application", {}, staff)).data.every((x: any) => x.employer === "Hidden"), "a condition that answers NULL hides");
(globalThis as any).__MODE__ = "";
loud();

// ── the doors that read a table themselves ──────────────────────────────
const { GET: EXPORT } = await import("../api-export/route.ts");
const file = async (entity: string, me: any) => {
  (globalThis as any).__ME__ = me;
  const res = await EXPORT(new Request(`http://app/api/export/${entity}`), { params: Promise.resolve({ entity }) });
  return [res.status, await res.text()] as [number, string];
};
let [status, text] = await file("applications", c1.user);
eqJson([status, text.trim().split("\n").length - 1], [200, 3], "an export holds the person's own rows, not everybody's");
ok(!/,Acme,.*applied|applied,Acme/.test(text) && text.includes(CE) && !text.includes("theirs"), "with what is hidden from them hidden");
[status, text] = await file("applications", staff.user);
eqJson([status, text.trim().split("\n").length - 1, text.includes(CE)], [200, 4, false], "staff export every row as it is");
[status] = await file("forge_events", staff.user);
eqJson(status, 404, "the platform's own tables are not exported");
await throwsNamed(() => e.query("forgeEvents", {}, staff), "Error", "nor read as records");
await throwsNamed(() => e.query("forge_notifications", {}, staff), "Error", "under either name");
const { GET: BELL } = await import("../api-notifications/route.ts");
(globalThis as any).__ME__ = c1.user;
eqJson((await (await BELL()).json()).map((n: any) => n.title), ["Confidential employer has read your application"], "a message already sent is read with the name replaced");

await client.end();
done("reads hook");
