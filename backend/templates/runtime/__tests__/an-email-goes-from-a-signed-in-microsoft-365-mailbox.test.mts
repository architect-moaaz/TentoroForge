/**
 * The `send_email` step through ONE SIGNED-IN Microsoft 365 mailbox (delegated
 * Mail.Send), run from the SHIPPED workflows/index.ts and the real token store.
 *
 * A Microsoft 365 resold by GoDaddy keeps Global Administrator for GoDaddy's
 * own service principals, so its customer can never consent to the
 * application permission the first mode needs. The mailbox's owner can consent
 * to "Send mail as a user" themselves; Forge keeps the refresh token. These
 * check that the step refreshes and sends as `/me`, keeps every new refresh
 * token (sealed) where the next instance finds it, prefers the newest, says in
 * plain words when the sign-in has expired, and refuses a From address that is
 * not the signed-in mailbox before Microsoft does.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const noop = "export default {}; export const __noop = true;";

(globalThis as any).__secrets = {} as Record<string, string>;
(globalThis as any).__connected = {} as Record<string, unknown>;
(globalThis as any).__persisted = [] as unknown[];
(globalThis as any).__mailTokens = new Map<string, any>();
(globalThis as any).__big = Buffer.alloc(4 * 1024 * 1024 + 7, 3);

installHarness({
  stubs: {
    // The app's database: the notification fallback, and forge_mail_tokens as SQL.
    "@/db": [
      "const text = (q) => (q && q.__sql ? q.__sql[0].join('$') : String(q)).replace(/\\s+/g, ' ').trim();",
      "const vals = (q) => (q && q.__sql ? q.__sql.slice(1) : []);",
      "export const db = {",
      "  insert: (t) => ({ values: async (v) => { globalThis.__persisted.push(v); return [v]; } }),",
      "  execute: async (q) => {",
      "    const s = text(q), v = vals(q), m = globalThis.__mailTokens;",
      "    if (s.startsWith('CREATE TABLE IF NOT EXISTS forge_mail_tokens')) return [];",
      "    if (s.startsWith('SELECT token_encrypted')) { const r = m.get(v[0]); return r ? [r] : []; }",
      "    if (s.startsWith('INSERT INTO forge_mail_tokens')) {",
      "      const [key, sealed, issued, mailbox] = v; const had = m.get(key);",
      "      if (!had || new Date(had.issued_at) <= new Date(issued)) m.set(key, { token_encrypted: sealed, issued_at: issued, mailbox: mailbox ?? had?.mailbox ?? null });",
      "      return [];",
      "    }",
      "    return { rows: [] };",
      "  },",
      "};",
    ].join("\n"),
    "./embedding-columns": "export const EMBEDDING_DIMENSIONS = 512;\nexport const embeddingColumnsFor = () => [];\n",
    "@/db/schema": "export const forgeNotifications = { __name: 'forge_notifications' };",
    "drizzle-orm": "export const getTableName = (t) => t.__name || 'x'; export const is = (v) => !!(v && v.__name); export class Table {}; export const eq = () => ({}); export const and = () => ({}); export const sql = (...a) => ({ __sql: a }); export const ne = (c, v) => ({ op: 'ne', col: c && c.__col, v }); export const gt = (c, v) => ({ op: 'gt', col: c && c.__col, v }); export const gte = (c, v) => ({ op: 'gte', col: c && c.__col, v }); export const lt = (c, v) => ({ op: 'lt', col: c && c.__col, v }); export const lte = (c, v) => ({ op: 'lte', col: c && c.__col, v }); export const inArray = (c, v) => ({ op: 'inArray', col: c && c.__col, v }); export const notInArray = (c, v) => ({ op: 'notInArray', col: c && c.__col, v });",
    "@/lib/error_reporter": "export const reportFromError = () => {};",
    "../fk-roles": "export const FK_ROLES = {}; export const fkRole = () => null; export const isDomainFk = () => false;",
    "@/lib/rules": "export const evaluateRuleSetForTable = async () => ({ errors: [], patches: {} });",
    "@/lib/storage": "export const loadFile = async (id) => id === 'f-logo' ? { buffer: Buffer.from('PNG'), contentType: 'image/png', filename: 'logo.png' } : id === 'f-big' ? { buffer: globalThis.__big, contentType: 'application/pdf', filename: 'Scan.pdf' } : null; export const saveFile = async () => ({ id: 'x' });",
    "@/lib/integrations/resolver": "export const getSecret = async (_p, k) => globalThis.__secrets[k]; export const clearSecretCache = () => {};",
    "@/lib/integrations/connected": "export const connectedService = (a) => globalThis.__connected[a]; export const CONNECTED_SERVICES = globalThis.__connected;",
    "@/lib/app-hooks/email": "export async function layoutEmail() { return null; }",
    nodemailer: "export const createTransport = () => ({ sendMail: async () => ({ messageId: 'smtp' }) }); export default { createTransport };",
    "./engine": "globalThis.__handlers = {}; export const getActionHandler = (n) => globalThis.__handlers[n]; export const registerActionHandler = (n, h) => { globalThis.__handlers[n] = h; }; export const registerStepHandler = () => {}; export const executeWorkflow = async () => ({}); export const WorkflowEngine = class {}; export const getEngine = () => ({}); export const registerTriggerHandler = () => {}; export const runWorkflow = async () => ({});",
    "./ai": "export const registerAIActions = () => {};",
    "./ocr": "export const registerOcrActions = () => {};",
    "../events/emit-node": "export const makeEmitEventHandler = () => async () => ({});",
    "../feel-lite": "export const evaluateExpression = () => null;",
    "./types": noop,
    fs: "export const promises = {}; export default { promises };",
    path: "export default { join: (...a) => a.join('/'), resolve: (...a) => a.join('/') }; export const join = (...a) => a.join('/');",
  },
  redirect: {
    "@/lib/sensitive-crypto": new URL("../sensitive-crypto.ts", import.meta.url).pathname,
  },
});

const APP_KEY = Buffer.alloc(32, 9).toString("base64");
process.env.SENSITIVE_ENCRYPTION_KEY = APP_KEY;

const mod: any = await import("../workflows/index.ts");
const graphMod: any = await import("../workflows/msgraph-mail.ts");
const crypto: any = await import("../sensitive-crypto.ts");
mod.registerDefaultActions();
const send = (globalThis as any).__handlers.send_email;
const ctx: any = { input: {}, variables: {}, log: [] };

// ── a stand-in for Microsoft ──────────────────────────────────────────────────
type Call = { url: string; method: string; headers: Record<string, string>; body: any };
let calls: Call[] = [];
const reply = (status: number, body: unknown = null, headers: Record<string, string> = {}) => ({
  ok: status >= 200 && status < 300, status,
  json: async () => body, headers: { get: (k: string) => headers[k.toLowerCase()] ?? null },
});
const jwt = (claims: Record<string, unknown>) =>
  `h.${Buffer.from(JSON.stringify(claims)).toString("base64url")}.s`;
// Which refresh tokens Microsoft still honours, and what each turns into.
let honoured: Record<string, string> = {};
let signedInAs = "welcome@ward.test";
let rotations = 0;
function answer(c: Call) {
  const url = c.url;
  if (url.startsWith("https://login.microsoftonline.com/")) {
    const form = new URLSearchParams(String(c.body));
    if (form.get("grant_type") !== "refresh_token") return reply(400, { error: "unsupported_grant_type" });
    const rt = String(form.get("refresh_token"));
    if (!(rt in honoured)) {
      return reply(400, { error: "invalid_grant", error_description: "AADSTS50173: The provided grant has expired due to it being revoked.\r\nTrace ID: x" });
    }
    rotations += 1;
    return reply(200, { access_token: jwt({ upn: signedInAs, scp: "Mail.Send" }), expires_in: 3599, refresh_token: honoured[rt], token_type: "Bearer" });
  }
  if (url.endsWith("/sendMail")) return reply(202, null, { "request-id": "req-d" });
  if (url.endsWith("/attachments/createUploadSession")) return reply(201, { uploadUrl: "https://outlook.office.com/api/upload/s1" });
  if (url.endsWith("/attachments")) return reply(201, { id: "att-1" });
  if (url.startsWith("https://outlook.office.com/api/upload/")) return reply(200, {});
  if (url.endsWith("/send")) return reply(202);
  if (url.endsWith("/messages") && c.method === "POST") return reply(201, { id: "AAMk-d", internetMessageId: "<d@ward.test>" });
  return reply(404);
}
(globalThis as any).fetch = async (url: string, init: any = {}) => {
  const headers = { ...(init.headers ?? {}) };
  let body: any = init.body;
  if (typeof body === "string" && String(headers["Content-Type"]).includes("json")) body = JSON.parse(body);
  const c: Call = { url, method: String(init.method ?? "GET"), headers, body };
  calls.push(c);
  return answer(c);
};
const tokenCalls = () => calls.filter((c) => c.url.startsWith("https://login.microsoftonline.com/"))
  .map((c) => new URLSearchParams(String(c.body)));

const BASE = { MSGRAPH_TENANT_ID: "tenant-1", MSGRAPH_CLIENT_ID: "client-1", MSGRAPH_CLIENT_SECRET: "app-secret" };
const m365 = { send_email: { name: "Microsoft 365 (Outlook API)", provider: "msgraph",
  keys: ["MSGRAPH_TENANT_ID", "MSGRAPH_CLIENT_ID", "MSGRAPH_CLIENT_SECRET", "FORGE_EMAIL_FROM"],
  liveKey: "MSGRAPH_CLIENT_SECRET", fromKey: "FORGE_EMAIL_FROM" } };
const STORE_KEY = "msgraph:tenant-1:client-1";
const kept = () => (globalThis as any).__mailTokens.get(STORE_KEY);

/** A new instance: nothing in memory. The database is what persists. */
function instance(secrets: Record<string, string>, { wipeDb = false } = {}) {
  (globalThis as any).__secrets = secrets;
  (globalThis as any).__connected = m365;
  (globalThis as any).__persisted = [];
  if (wipeDb) (globalThis as any).__mailTokens = new Map();
  calls = []; rotations = 0;
  graphMod.forgetGraphToken();
}
const mail = { to: "guest@mail.test", subject: "Welcome", body: "Hello." };

// ── 1. signed in: refreshed, sent as /me, the new refresh token kept sealed ──
honoured = { "rt-env": "rt-2" };
instance({ ...BASE, MSGRAPH_REFRESH_TOKEN: "rt-env", MSGRAPH_REFRESH_TOKEN_ISSUED_AT: "2026-12-01T10:00:00Z",
           FORGE_EMAIL_FROM: "Ward Welcome <welcome@ward.test>" }, { wipeDb: true });
let out: any = await send(mail, ctx);
eqJson([out.sent, out.channel, out.messageId], [true, "msgraph", "req-d"], "a signed-in mailbox sends");
const form = tokenCalls()[0];
eqJson([form?.get("grant_type"), form?.get("refresh_token"), form?.get("client_id"), form?.get("client_secret"), form?.get("scope")],
       ["refresh_token", "rt-env", "client-1", "app-secret", "offline_access https://graph.microsoft.com/Mail.Send"],
       "with the refresh token, for Mail.Send and a new refresh token");
const sm = calls.find((c) => c.url.endsWith("/sendMail"));
eqJson(sm?.url, "https://graph.microsoft.com/v1.0/me/sendMail", "as /me — the signed-in mailbox");
eqJson(sm?.body?.message?.from, { emailAddress: { address: "welcome@ward.test", name: "Ward Welcome" } }, "with the name the owner wrote");
eqJson(sm?.body?.saveToSentItems, true, "kept in its Sent Items");
ok(kept() && !String(kept().token_encrypted).includes("rt-2"), "the new refresh token is kept in the app's database, sealed");
eqJson(await crypto.decryptSensitive(kept().token_encrypted), "rt-2", "and it is the new one");
eqJson(kept().mailbox, "welcome@ward.test", "with the mailbox it signs in");

// ── 2. the next instance uses the kept token, and keeps the next one ─────────
honoured = { "rt-env": "rt-x", "rt-2": "rt-3" };
instance({ ...BASE, MSGRAPH_REFRESH_TOKEN: "rt-env", MSGRAPH_REFRESH_TOKEN_ISSUED_AT: "2026-12-01T10:00:00Z",
           FORGE_EMAIL_FROM: "welcome@ward.test" });
out = await send(mail, ctx);
eqJson([out.sent, tokenCalls().map((f) => f.get("refresh_token"))], [true, ["rt-2"]],
       "a new instance refreshes with the kept token, newer than the environment's");
eqJson(await crypto.decryptSensitive(kept().token_encrypted), "rt-3", "and keeps the one Microsoft gave back");
out = await send(mail, ctx);
eqJson([out.sent, tokenCalls().length], [true, 1], "a second message in the same instance needs no refresh");

// ── 3. a fresh sign-in on Forge wins over an older kept token ────────────────
honoured = { "rt-fresh": "rt-4", "rt-3": "rt-old-chain" };
instance({ ...BASE, MSGRAPH_REFRESH_TOKEN: "rt-fresh", MSGRAPH_REFRESH_TOKEN_ISSUED_AT: new Date(Date.now() + 60_000).toISOString(),
           FORGE_EMAIL_FROM: "welcome@ward.test" });
out = await send(mail, ctx);
eqJson(tokenCalls().map((f) => f.get("refresh_token")), ["rt-fresh"], "the environment's token, issued later, is used first");
eqJson(await crypto.decryptSensitive(kept().token_encrypted), "rt-4", "and what it turned into is kept");

// ── 4. a kept token revoked (a password change), the environment's fresh ─────
honoured = { "rt-env-new": "rt-5" };
instance({ ...BASE, MSGRAPH_REFRESH_TOKEN: "rt-env-new", FORGE_EMAIL_FROM: "welcome@ward.test" });
out = await send(mail, ctx);
eqJson([out.sent, tokenCalls().map((f) => f.get("refresh_token"))], [true, ["rt-4", "rt-env-new"]],
       "a refused token is not the end: the next one is tried, and sends");

// ── 5. every token refused: someone must sign in again, in plain words ───────
honoured = {};
instance({ ...BASE, MSGRAPH_REFRESH_TOKEN: "rt-dead", FORGE_EMAIL_FROM: "welcome@ward.test" });
out = await send(mail, ctx);
eqJson(out.sent, false, "an expired sign-in sends nothing");
ok(String(out.notice).includes("The Microsoft 365 sign-in for welcome@ward.test has expired or was revoked"),
   "the notice names the mailbox whose sign-in ended");
ok(String(out.notice).includes("password change") && String(out.notice).includes("sign in again with Microsoft"),
   "says why it happens and what to do");
eqJson(calls.filter((c) => c.url.includes("graph.microsoft.com")).length, 0, "and Graph was never called");
eqJson((globalThis as any).__persisted.length, 1, "the message is kept as a notification");

// ── 6. a From address that is not the signed-in mailbox is refused first ────
honoured = { "rt-a": "rt-b" };
instance({ ...BASE, MSGRAPH_REFRESH_TOKEN: "rt-a", FORGE_EMAIL_FROM: "Desk <desk@ward.test>" }, { wipeDb: true });
out = await send(mail, ctx);
eqJson(out.sent, false, "Microsoft would answer ErrorSendAsDenied, so nothing is sent");
ok(String(out.notice).includes("signed in as welcome@ward.test, and FORGE_EMAIL_FROM is desk@ward.test"),
   "the notice names both addresses");
eqJson(calls.filter((c) => c.url.endsWith("/sendMail")).length, 0, "no send was tried");

// ── 7. no From address: the signed-in mailbox is the sender ──────────────────
honoured = { "rt-a": "rt-b" };
instance({ ...BASE, MSGRAPH_REFRESH_TOKEN: "rt-a" }, { wipeDb: true });
out = await send(mail, ctx);
eqJson(out.sent, true, "a signed-in mailbox needs no FORGE_EMAIL_FROM");
eqJson("from" in (calls.find((c) => c.url.endsWith("/sendMail"))?.body?.message ?? {}), false, "and names no other sender");

// ── 8. large files and inline pictures go the long way, through /me ──────────
honoured = { "rt-a": "rt-b" };
instance({ ...BASE, MSGRAPH_REFRESH_TOKEN: "rt-a", FORGE_EMAIL_FROM: "welcome@ward.test" }, { wipeDb: true });
out = await send({ ...mail, body: '<img src="cid:logo">', attachments: [{ fileId: "f-logo", cid: "logo" }, "f-big"] }, ctx);
eqJson(out.sent, true, "a 4 MB scan goes from the signed-in mailbox");
eqJson(calls.filter((c) => c.url.includes("graph.microsoft.com")).map((c) => `${c.method} ${c.url.replace("https://graph.microsoft.com/v1.0", "")}`), [
  "POST /me/messages", "POST /me/messages/AAMk-d/attachments",
  "POST /me/messages/AAMk-d/attachments/createUploadSession", "POST /me/messages/AAMk-d/send",
], "a draft in /me, the picture added, the scan uploaded, the draft sent");
const pic = calls.find((c) => c.url.endsWith("/AAMk-d/attachments"))?.body;
eqJson([pic?.isInline, pic?.contentId, pic?.contentType], [true, "logo", "image/png"], "the picture stays inline under its cid");
eqJson(out.messageId, "<d@ward.test>", "the message's own id");

// ── 9. no key to seal with: it still sends, and keeps nothing in the clear ───
delete process.env.SENSITIVE_ENCRYPTION_KEY;
honoured = { "rt-a": "rt-b" };
instance({ ...BASE, MSGRAPH_REFRESH_TOKEN: "rt-a", FORGE_EMAIL_FROM: "welcome@ward.test" }, { wipeDb: true });
out = await send(mail, ctx);
eqJson([out.sent, kept()], [true, undefined], "an app with no key sends, and writes no token it cannot seal");
process.env.SENSITIVE_ENCRYPTION_KEY = APP_KEY;

// ── 10. no refresh token: the application's own sign-in, as before ───────────
instance({ ...BASE, FORGE_EMAIL_FROM: "welcome@ward.test" }, { wipeDb: true });
(globalThis as any).fetch = async (url: string, init: any = {}) => {
  calls.push({ url, method: String(init.method ?? "GET"), headers: init.headers ?? {}, body: init.body });
  if (url.startsWith("https://login.microsoftonline.com/")) return reply(200, { access_token: "app-tok", expires_in: 3599 });
  return reply(202, null, { "request-id": "req-app" });
};
out = await send(mail, ctx);
eqJson([out.sent, new URLSearchParams(String(calls[0]?.body)).get("grant_type"), calls[1]?.url],
       [true, "client_credentials", "https://graph.microsoft.com/v1.0/users/welcome@ward.test/sendMail"],
       "without a refresh token the application signs in as itself and sends as the named mailbox");
eqJson(kept(), undefined, "and keeps nothing");

done("send_email from a signed-in Microsoft 365 mailbox");
