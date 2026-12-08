/**
 * A file is asked about as the record it belongs to, and a live event as the
 * entity the data route knows.
 *
 * The application's own `mayUse` (src/lib/app-hooks/access.ts) was asked about
 * every stored file as the pseudo-entity `files`, and about every live event
 * as the bus's stripped slug (`jobapplications`) — names no hook knows (r19
 * review). A file uploaded with `entity` (or a document a step generated for a
 * record) is linked to it and asked about as THAT entity; the stream maps a
 * record event back to its schema name and SQL table.
 *
 * Runs the SHIPPED app-access.ts and the file routes.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const g = globalThis as any;
g.__asked = [] as any[];
g.__links = { "f-linked": { entity: "jobApplications", field: "cv" } } as Record<string, any>;
g.__saved = [] as any[];
installHarness({
  stubs: {
    "@/auth": "export const auth = async () => globalThis.__session;",
    "@/lib/app-hooks/access": "export async function mayUse(actor, ask) { globalThis.__asked.push(ask); return (globalThis.__closed || []).includes(ask.entity) ? { refused: 'closed' } : true; }",
    "@/lib/data-engine": "export const entityTableName = (e) => e === 'jobApplications' ? 'job_applications' : null;",
    "@/lib/storage": "export const fileLink = async (id) => globalThis.__links[id] ?? null; export const loadFile = async (id) => ({ buffer: Buffer.from('x'), contentType: 'application/pdf', filename: id + '.pdf' }); export const saveFile = async (i) => { globalThis.__saved.push(i); return { id: 'f-new', url: '/api/files/f-new' }; };",
    "@/db/schema": "export const jobApplications = { __table: 'job_applications' }; export const users = { __table: 'users' }; export const jobApplicationsRelations = {};",
    "drizzle-orm": "export const getTableName = (t) => { if (!t.__table) throw new Error('not a table'); return t.__table; };",
  },
  redirect: { "@/lib/app-access": new URL("../app-access.ts", import.meta.url).pathname },
});

const access: any = await import("../app-access.ts");
console.log("a live event's entity");
eqJson(await access.entityOfEvent("jobapplications"), { entity: "jobApplications", table: "job_applications" },
       "a record event's slug is its schema name and SQL table again");
eqJson(await access.entityOfEvent("payment.succeeded".split(".")[0]), null, "an event that is not a record's is none");

g.__session = { user: { id: "u-1", role: "Recruiter" } };
const download: any = await import("../api-files/download-route.ts");
console.log("a download");
g.__asked = []; g.__closed = ["jobApplications"];
let res = await download.GET(new Request("http://app/api/files/f-linked"), { params: Promise.resolve({ id: "f-linked" }) });
eqJson([res.status, g.__asked[0]], [403, { kind: "entity", entity: "jobApplications", table: "job_applications", op: "read" }],
       "a file linked to a record is asked about as that record's entity — and refused with it");
g.__asked = [];
res = await download.GET(new Request("http://app/api/files/f-loose"), { params: Promise.resolve({ id: "f-loose" }) });
eqJson([res.status, g.__asked[0]], [200, { kind: "entity", entity: "files", table: "forge_files", op: "read" }],
       "a file nobody linked is the platform's `files`");
g.__session = null; g.__asked = [];
res = await download.GET(new Request("http://app/api/files/f-linked"), { params: Promise.resolve({ id: "f-linked" }) });
eqJson(g.__asked.length, 0, "nobody signed in: the application is not asked (as at every door)");

console.log("an upload");
g.__session = { user: { id: "u-1", role: "Recruiter" } };
const upload: any = await import("../api-files/upload-route.ts");
const form = (entity?: string) => { const f = new FormData(); f.append("file", new File(["%PDF"], "cv.pdf", { type: "application/pdf" }));
  if (entity) { f.append("entity", entity); f.append("field", "cv"); } return f; };
g.__asked = [];
res = await upload.POST(new Request("http://app/api/files/upload", { method: "POST", body: form("jobApplications") }));
eqJson([res.status, g.__asked[0]?.entity, g.__asked[0]?.op], [403, "jobApplications", "create"], "an upload for a closed entity is refused");
g.__closed = []; g.__asked = [];
res = await upload.POST(new Request("http://app/api/files/upload", { method: "POST", body: form("jobApplications") }));
eqJson([res.status, g.__saved.at(-1)?.entity, g.__saved.at(-1)?.field], [200, "jobApplications", "cv"], "allowed, the file is stored linked to its entity");
res = await upload.POST(new Request("http://app/api/files/upload", { method: "POST", body: form() }));
eqJson([res.status, g.__asked.at(-1)?.entity, g.__saved.at(-1)?.entity], [200, "files", undefined], "without one it is the platform's `files`");

done("a file is asked about as the record it belongs to");
