/**
 * A person's way in is turned off or on by the process, and a lost
 * authenticator is reset by someone else.
 *
 * Deactivating a member of staff changed a record the application keeps, and
 * the login — the platform's `users` row, which no workflow may write — went
 * on signing in. `set_account_access` switches the login itself (`isActive`)
 * and ends its open sessions (`sessionVersion`); `resetAuthenticator` clears
 * the authenticator columns where the application has them, so the person
 * enrols again; nobody does any of it to themselves.
 *
 * Runs the SHIPPED workflows/index.ts set_account_access handler.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const noop = "export default {}; export const __noop = true;";
const g = globalThis as any;
g.__secrets = {};
g.__connected = {};
g.__persisted = [] as any[];
g.__mailed = [] as any[];
g.__updates = [] as any[];
g.__invites = [] as any[];
g.__users = [
  { id: "u-admin", email: "admin@app.test", accountType: "Administrator", isActive: true, sessionVersion: 0 },
  { id: "u-staff", email: "staff@app.test", accountType: "Operations", isActive: true, sessionVersion: 4,
    authenticatorSecret: "sealed:abc", authenticatorOn: true, authenticatorBackupCodes: ["h1", "h2"] },
];

installHarness({
  stubs: {
    "@/db": "export const db = { select: () => ({ from: (t) => ({ where: (w) => ({ limit: async () => globalThis.__users.filter((u) => (w && w.op === 'eq') ? u.id === w.v : u.email === globalThis.__lookup) }) }) }), update: (t) => ({ set: (v) => ({ where: async (w) => { globalThis.__updates.push({ id: w.v, set: v }); const u = globalThis.__users.find((x) => x.id === w.v); if (u) { for (const [k, val] of Object.entries(v)) u[k] = (val && val.__sql) ? (Number(u[k] ?? 0) + 1) : val; } return []; } }) }), insert: () => ({ values: (v) => ({ onConflictDoNothing: () => ({ returning: async () => [v] }), onConflictDoUpdate: async () => [v], returning: async () => [v] }) }), execute: async () => ({ rows: [] }) };",
    "./embedding-columns": "export const EMBEDDING_DIMENSIONS = 512;\nexport const embeddingColumnsFor = () => [];\n",
    "@/db/schema": "export const forgeNotifications = { __name: 'forge_notifications' }; export const users = { __name: 'users', id: { __col: 'id' }, email: { __col: 'email' }, name: {}, accountType: {}, isActive: {}, activeOrgId: {}, sessionVersion: { __col: 'session_version' }, ...(globalThis.__noAuthenticator ? {} : { authenticatorSecret: {}, authenticatorOn: {}, authenticatorBackupCodes: {} }) }; export const forgeInvites = { __name: 'forge_invites', email: { __col: 'email' }, orgId: {} };",
    "@/lib/account": "export const ROLES = ['Requester', 'FrontOfficeManager', 'GeneralManager', 'Administrator'];",
    bcryptjs: "export default { hash: async (s) => '$2b$12$unusable-' + s.length };",
    "drizzle-orm": "export const getTableName = (t) => t.__name || 'x'; export const is = (v) => !!(v && v.__name); export class Table {}; export const eq = (c, v) => ({ op: 'eq', col: c && c.__col, v }); export const and = (...p) => ({ op: 'and', parts: p }); export const sql = (s, ...v) => { globalThis.__lookup = v[1]; return { __sql: [s, v] }; }; export const ne = (c, v) => ({ op: 'ne', col: c && c.__col, v }); export const gt = (c, v) => ({ op: 'gt', col: c && c.__col, v }); export const gte = (c, v) => ({ op: 'gte', col: c && c.__col, v }); export const lt = (c, v) => ({ op: 'lt', col: c && c.__col, v }); export const lte = (c, v) => ({ op: 'lte', col: c && c.__col, v }); export const inArray = (c, v) => ({ op: 'inArray', col: c && c.__col, v }); export const notInArray = (c, v) => ({ op: 'notInArray', col: c && c.__col, v });",
    "@/lib/error_reporter": "export const reportFromError = () => {};",
    "../fk-roles": "export const FK_ROLES = {}; export const fkRole = () => null; export const isDomainFk = () => false;",
    "@/lib/rules": "export const evaluateRuleSetForTable = async () => ({ errors: [], patches: {} });",
    "@/lib/integrations/resolver": "export const getSecret = async (_p, k) => globalThis.__secrets[k]; export const clearSecretCache = () => {};",
    "@/lib/integrations/connected": "export const connectedService = (a) => globalThis.__connected[a]; export const CONNECTED_SERVICES = globalThis.__connected;",
    // nodemailer is CommonJS: Node's interop gives the shipped code a named
    // `createTransport` as well as a default, and it calls the named one.
    nodemailer: "export const createTransport = () => ({ sendMail: async (m) => { globalThis.__mailed.push(m); return { messageId: 'mid-1' }; } }); export default { createTransport };",
    "./engine": "globalThis.__handlers = {}; export const getActionHandler = (n) => globalThis.__handlers[n]; export const registerActionHandler = (n, h) => { globalThis.__handlers[n] = h; }; export const registerStepHandler = () => {}; export const executeWorkflow = async () => ({}); export const WorkflowEngine = class {}; export const getEngine = () => ({}); export const registerTriggerHandler = () => {}; export const runWorkflow = async () => ({});",
    "./ai": "export const registerAIActions = () => {};",
    "./ocr": "export const registerOcrActions = () => {};",
    "../events/emit-node": "export const makeEmitEventHandler = () => async () => ({});",
    "../feel-lite": "export const evaluateExpression = () => null;",
    "./types": noop,
    // Organisations, as the test says: off unless __tenancyOn.
    "@/lib/tenancy": "export const policy = async () => ({}); export const tenancyOn = () => !!globalThis.__tenancyOn; export const isPlatformRole = (r) => (globalThis.__platformRoles || []).includes(r); export const resolve = async (u) => { const org = (u.activeOrgId ?? (globalThis.__orgOf || {})[u.id]) ?? null; const m = ((globalThis.__members || {})[u.id] || []).find((x) => x.orgId === org); return { activeOrgId: org, role: (globalThis.__platformRoles || []).includes(u.role) ? u.role : (m ? m.role : u.role) }; }; export const membershipsOf = async (id) => (globalThis.__members || {})[id] || [];",
    "./launch-roles": "export const LAUNCH_ROLES = { 'manage-staff': ['Administrator', 'Operations'], 'change-access': ['Administrator'], 'FLOW-020': ['Administrator'], 'open-to-all': ['@signed-in'], 'public-form': ['*'] };",
    fs: "export const promises = {}; export default { promises };",
    path: "export default { join: (...a) => a.join('/'), resolve: (...a) => a.join('/') }; export const join = (...a) => a.join('/');",
  },
});

const mod: any = await import("../workflows/index.ts");
mod.registerDefaultActions();
const access = g.__handlers["set_account_access"];
ok(typeof access === "function", "set_account_access is registered");
// A workflow launched from the administrators' own pages (launch-roles.ts).
const ctx: any = { input: {}, workflowId: "manage-staff", user: { id: "u-admin", role: "Administrator" }, variables: { person: "u-staff", on: false }, log: [] };
const staff = g.__users.find((u: any) => u.id === "u-staff");

console.log("an administrator turns a member of staff off");
const off = await access({ actionType: "set_account_access", userId: "{{person}}", active: "{{on}}" }, ctx);
eqJson([off.changed, off.userId, off.active, off.reset], [true, "u-staff", false, false], "the login is off, and says so");
eqJson([staff.isActive, staff.sessionVersion], [false, 5], "the login cannot sign in, and its open sessions end now");
ok(staff.authenticatorOn === true, "and nothing else about the login is touched");

console.log("off again");
const before = g.__updates.length;
const again = await access({ actionType: "set_account_access", userId: "u-staff", active: false }, ctx);
eqJson([again.changed, again.active, g.__updates.length - before], [false, false, 0], "changes nothing and writes nothing");

console.log("on again, by e-mail");
const on = await access({ actionType: "set_account_access", email: " Staff@App.test ", active: true }, ctx);
eqJson([on.changed, on.active, staff.isActive, staff.sessionVersion], [true, true, true, 5], "the login may sign in again");

console.log("a lost authenticator, reset by someone else");
const reset = await access({ actionType: "set_account_access", userId: "u-staff", resetAuthenticator: true }, ctx);
eqJson([reset.changed, reset.reset, reset.active], [true, true, true], "the authenticator is reset and the login stays on");
eqJson([staff.authenticatorSecret, staff.authenticatorOn, staff.authenticatorBackupCodes, staff.sessionVersion],
       [null, false, [], 6], "secret, switch and backup codes are cleared, and the sessions end — they enrol again at the next sign-in");

console.log("signed out everywhere");
const ended = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true }, ctx);
eqJson([ended.changed, staff.sessionVersion, staff.isActive], [true, 7, true], "only the sessions end");

console.log("what is refused");
const self = await access({ actionType: "set_account_access", userId: "u-admin", active: false }, ctx);
ok(String(self.error).includes("cannot change their own access") && g.__users[0].isActive === true, "a person turning themselves off");
const nothing = await access({ actionType: "set_account_access", userId: "u-staff" }, ctx);
ok(String(nothing.error).includes("say what changes"), "a step that changes nothing");
const garbled = await access({ actionType: "set_account_access", userId: "u-staff", active: "{{missing}}" }, ctx);
ok(String(garbled.error).includes("`active` is true or false") && staff.isActive === true, "an `active` that is neither true nor false, with nothing changed");
const nobody = await access({ actionType: "set_account_access", active: false }, ctx);
ok(String(nobody.error).includes("name the person's `userId` or `email`"), "a step that names nobody");
const ghost = await access({ actionType: "set_account_access", userId: "u-ghost", active: false }, ctx);
ok(String(ghost.error).includes("there is no login for u-ghost"), "a login that does not exist");

console.log("who may run it");
const before2 = staff.isActive;
const anonymous = await access({ actionType: "set_account_access", userId: "u-staff", active: false },
                               { input: {}, variables: { __anonymousCaller: true, user: { id: "u-admin" }, __user: { id: "u-admin" } }, log: [] });
ok(String(anonymous.error).includes("not signed in set this run going") && staff.isActive === before2,
   "a run nobody signed in started is refused — whatever `user` its variables claim");
const scheduled = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true, allowedRoles: ["Administrator"] },
                               { input: {}, variables: { scheduledAt: "2026-12-08T10:00:00Z" }, log: [] });
eqJson([scheduled.changed, scheduled.error], [true, undefined], "the application's own scheduled run may, and `allowedRoles` does not hold it");
const desk: any = { input: {}, workflowId: "open-to-all", user: { id: "u-desk", role: "Operations" }, variables: {}, log: [] };
const outsider = await access({ actionType: "set_account_access", userId: "u-staff", active: false, allowedRoles: ["Administrator"] }, desk);
ok(String(outsider.error).includes("only Administrator may change") && staff.isActive === true, "a signed-in person outside `allowedRoles` is refused");
const admin = await access({ actionType: "set_account_access", userId: "u-staff", active: false, allowedRoles: ["Administrator"], targetRoles: ["Operations"] }, ctx);
eqJson([admin.changed, staff.isActive], [true, false], "and one inside it may");

console.log("a signed-in person, where nothing names who may");
const asAdmin = (workflowId: string | undefined, flowId?: string) =>
  ({ input: {}, workflowId, workflowFlowId: flowId ?? null, user: { id: "u-admin", role: "Administrator" }, variables: {}, log: [] });
const svBefore = staff.sessionVersion;
const loose = await access({ actionType: "set_account_access", userId: "u-staff", resetAuthenticator: true }, asAdmin("no-launch-roles"));
ok(String(loose.error).includes("launched from role-restricted pages") && staff.sessionVersion === svBefore,
   "a workflow with no launch roles and a step with no allowedRoles is refused — no authenticator reset for anyone signed in");
for (const wf of ["open-to-all", "public-form"]) {
  const open = await access({ actionType: "set_account_access", userId: "u-staff", active: true }, asAdmin(wf));
  ok(String(open.error).includes("launched from role-restricted pages"), `launch roles that admit everyone (${wf}) do not count`);
}
const byFlow = await access({ actionType: "set_account_access", userId: "u-staff", active: true, targetRoles: ["Operations"] }, asAdmin("renamed-slug", "FLOW-020"));
eqJson([byFlow.changed, staff.isActive], [true, true], "launch roles are found by the Blueprint id too");
const named = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true, allowedRoles: ["Administrator"], targetRoles: ["Operations"] }, asAdmin("no-launch-roles"));
eqJson(named.changed, true, "and a step that names allowedRoles needs no launch roles");

console.log("a run a signed-out event pushed on");
const resumed = await access({ actionType: "set_account_access", userId: "u-staff", active: false },
  { input: {}, workflowId: "change-access", user: { id: "u-admin", role: "Administrator" }, variables: { __anonymousCaller: true }, log: [] });
ok(String(resumed.error).includes("not signed in set this run going") && staff.isActive === true,
   "is refused even though it continues as the administrator who paused it");

console.log("whom it may change");
const notCovered = await access({ actionType: "set_account_access", userId: "u-staff", active: false, allowedRoles: ["Administrator"] }, ctx);
ok(String(notCovered.error).includes("this step changes only Administrator") && staff.isActive === true,
   "with allowedRoles and no targetRoles, only someone of those roles — staff of another role is refused");
const wrongTarget = await access({ actionType: "set_account_access", userId: "u-staff", active: false, targetRoles: ["Finance"] }, ctx);
ok(String(wrongTarget.error).includes("this step changes only Finance") && staff.isActive === true, "targetRoles names whom it may change");

console.log("every person who pushed the run");
const pushedBy = (role: string) => ({ input: {}, workflowId: "change-access", user: { id: "u-admin", role: "Administrator" },
  variables: { __resumedBy: { id: "u-sender", role } }, log: [] });
const bySender = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true }, pushedBy("Operations"));
ok(String(bySender.error).includes("the person whose event resumed it is Operations"),
   "a run resumed by someone outside the launch roles is refused, though it runs as the administrator");
const byAdmin = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true, targetRoles: ["Operations"] }, pushedBy("Administrator"));
eqJson(byAdmin.changed, true, "and one an administrator resumed may");
const starter = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true, allowedRoles: ["Administrator"], targetRoles: ["Operations"] },
  { input: {}, workflowId: "change-access", user: { id: "u-admin", role: "Administrator" }, variables: { __user: { id: "u-desk", role: "Operations" } }, log: [] });
ok(String(starter.error).includes("the person who started it is Operations"), "the person who started a paused run is held to it too");
const selfResume = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true }, 
  { input: {}, workflowId: "change-access", user: { id: "u-admin", role: "Administrator" }, variables: { __resumedBy: { id: "u-staff", role: "Administrator" } }, log: [] });
ok(String(selfResume.error).includes("cannot change their own access"), "nor may the target push on a run that changes them");
const ref = await import("../workflows/index.ts");
eqJson((ref as any)._resolveRef("$user.id", { input: {}, variables: { user: { id: "u-forged" } }, log: [] }), null,
       "$user.id is never read from a variable named user (a caller's field)");

console.log("organisations");
g.__tenancyOn = true; g.__platformRoles = ["Platform Admin"];
g.__orgOf = { "u-admin": "org-a" }; g.__members = { "u-staff": [{ orgId: "org-b", role: "Operations" }] };
const otherOrg = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true }, ctx);
ok(String(otherOrg.error).includes("not a member of the organisation"), "a person outside the actor's organisation is refused");
g.__members = { "u-staff": [{ orgId: "org-a", role: "Operations" }] };
const sameOrg = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true }, ctx);
eqJson(sameOrg.changed, true, "a member of it may be changed");
g.__platformRoles = ["Platform Admin", "Operations"];
const platformTarget = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true }, ctx);
ok(String(platformTarget.error).includes("holds a platform role"), "someone holding a platform role is refused to a non-platform actor");
g.__platformRoles = ["Administrator", "Operations"]; g.__members = {};
const byPlatform = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true }, ctx);
eqJson(byPlatform.changed, true, "and a platform role may change anyone, in any organisation");

console.log("organisations: roles are what people are THERE");
g.__platformRoles = ["Platform Admin"];
g.__members = { "u-staff": [{ orgId: "org-a", role: "Finance" }] };
const roleThere = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true }, ctx);
ok(String(roleThere.error).includes("u-staff is Finance"),
   "the target's role is their membership's in the actor's organisation, not the users row (Operations there is no help)");
g.__members = { "u-staff": [{ orgId: "org-a", role: "Operations" }], "u-admin": [{ orgId: "org-a", role: "Operations" }, { orgId: "org-b", role: "Administrator" }] };
const actorThere = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true, allowedRoles: ["Administrator"], targetRoles: ["Operations"] },
  { input: {}, workflowId: "manage-staff", user: { id: "u-admin", role: "Administrator", activeOrgId: "org-a" }, variables: {}, log: [] });
ok(String(actorThere.error).includes("the person running it is Operations"),
   "the actor's role is the one they hold in the organisation they act in — Administrator elsewhere does not count");
const resumerOrg = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true, targetRoles: ["Operations"] },
  { input: {}, workflowId: "manage-staff", variables: { __resumedBy: { id: "u-admin", role: "Administrator", activeOrgId: "org-b" } }, log: [] });
ok(String(resumerOrg.error).includes("not a member of the organisation the person whose event resumed it acts in"),
   "a resumer is held in the organisation THEY act in (carried with them), not their first membership");
g.__tenancyOn = false;

console.log("a refusal fails the run; a mistake in the step's input does not change that rule");
const denied = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true, allowedRoles: ["Finance"] }, ctx);
eqJson([denied.refusedAccess, denied.changed], [true, false], "a refused change is marked a refusal — the engine fails the run on it");
const noLogin = await access({ actionType: "set_account_access", userId: "u-ghost", endSessions: true, targetRoles: ["Operations"] }, ctx);
eqJson([Boolean(noLogin.error), noLogin.refusedAccess], [true, undefined], "no such login is an ordinary step error, not a refusal");
const loop = g.__handlers["for_each"];
g.__users.push({ id: "u-ops2", email: "ops2@app.test", accountType: "Operations", isActive: true, sessionVersion: 0 },
               { id: "u-fin", email: "fin@app.test", accountType: "Finance", isActive: true, sessionVersion: 0 },
               { id: "u-ops3", email: "ops3@app.test", accountType: "Operations", isActive: true, sessionVersion: 0 });
const looped = await loop({ actionType: "for_each", __nodeId: "each", items: ["u-ops2", "u-fin", "u-ops3"], as: "who",
  steps: [{ key: "off", config: { actionType: "set_account_access", userId: "{{who}}", active: false, targetRoles: ["Operations"] } }] }, ctx);
ok(looped.refusedAccess === true && String(looped.error).includes("item 2, off") && String(looped.error).includes("u-fin is Finance"),
   "inside a for_each, a refused item stops the loop and the loop answers the refusal (FLOW-648 reported completed)");
eqJson(g.__users.filter((u: any) => ["u-ops2", "u-fin", "u-ops3"].includes(u.id)).map((u: any) => u.isActive), [false, true, true],
       "the items after the refusal are not run");
const missing = await loop({ actionType: "for_each", __nodeId: "each", items: ["u-ghost2", "u-ops3"], as: "who",
  steps: [{ key: "off", config: { actionType: "set_account_access", userId: "{{who}}", active: false, targetRoles: ["Operations"] } }] }, ctx);
eqJson([missing.error, missing.failed, g.__users.find((u: any) => u.id === "u-ops3").isActive], [undefined, 1, false],
       "an item with no login is counted as failed and the loop goes on, as before");

console.log("behind launch roles only");
const launchOnly = await access({ actionType: "set_account_access", userId: "u-staff", endSessions: true }, asAdmin("change-access"));
ok(String(launchOnly.error).includes("this step changes only Administrator"),
   "with neither targetRoles nor allowedRoles, it changes only people of the workflow's launch roles");

done("a person's access is set by the process");
