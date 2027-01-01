/**
 * A step that names an action is asked before it runs, and the projected
 * matrix answers who may.
 *
 * Runs the SHIPPED `workflows/guards.ts` with `../permissions` pointed at a
 * matrix projected from Corner Shop (PERMISSIONS_TS): the Manager alone may
 * approve an order, the Manager was once called Supervisor, and Billing is
 * the Manager's and the Admin's.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const matrix = process.env.PERMISSIONS_TS;
if (!matrix) throw new Error("PERMISSIONS_TS names the projected permissions.ts");
installHarness({ redirect: { "../permissions": matrix } });

const perms: any = await import(matrix);
const { guardsAhead, refusalAhead, guardRefusal } = await import("../workflows/guards.ts");

console.log("can()");
ok(perms.can("Manager", "approve", "orders"), "the decided role may");
ok(!perms.can("Clerk", "approve", "orders"), "another role may not");
ok(perms.can("Supervisor", "approve", "Order"), "a former name is the role, by name or by entity");
ok(perms.can("Clerk", "read", "orders"), "what was not decided follows the pages");
ok(!perms.can(null, "read", "orders"), "a signed-out visitor reads no restricted record");
ok(perms.can("Clerk", "frobnicate", "nothing"), "what the matrix does not know it does not refuse");
eqJson(perms.roleOf("Supervisor"), "Manager", "roleOf maps a former name");
for (const name of ["constructor", "toString", "__proto__", "hasOwnProperty", "valueOf"]) {
  eqJson(perms.roleOf(name), name, `a role called ${name} is that name, not what every object has`);
  ok(!perms.can(name, "approve", "orders"), `a role called ${name} is not let in by its name`);
  ok(perms.can("Clerk", name, "nothing") && perms.can("Clerk", "read", name), `an action or subject called ${name} is looked up as a name`);
  ok(!perms.can("Clerk", name, "orders") || perms.can("Clerk", name, "orders") === true, `asking ${name} of a record does not throw`);
  ok(perms.mayRun(name, "nothing") === true || perms.mayRun(name, "nothing") === false, `mayRun of ${name} answers`);
}

console.log("canSee()");
ok(!perms.canSee("Clerk", "Billing"), "a module hidden from a role");
ok(perms.canSee("Manager", { module: "MODULE-002" }), "and shown to who it is for");
ok(!perms.canSee("Clerk", { page: "/orders", section: "refunds" }), "a section hidden from a role");
ok(perms.canSee("Admin", { page: "/orders", section: "refunds" }), "and shown to who it is for");

console.log("mayRun()");
ok(!perms.mayRun("Clerk", "FLOW-001"), "a process whose first step the role may not do is not offered");
ok(perms.mayRun("Manager", "FLOW-001"), "and is to who may");

console.log("guards");
const wf: any = {
  id: "FLOW-001",
  definition: {
    nodes: [
      { id: "t", type: "trigger", data: { label: "Start", config: {} } },
      { id: "a", type: "action", data: { label: "Refund", config: { guard: { action: "approve", subject: "orders" } } } },
      { id: "w", type: "approval", data: { label: "Check", config: { guard: { action: "delete", subject: "orders" } } } },
      { id: "b", type: "action", data: { label: "Archive", config: { guard: { action: "approve", subject: "orders" } } } },
    ],
    edges: [{ source: "t", target: "a" }, { source: "a", target: "w" }, { source: "w", target: "b" }],
  },
};
eqJson(guardsAhead(wf, null).map((g: any) => g.node.id), ["a"], "the starter's steps stop at someone else's wait");
eqJson(guardsAhead(wf, "w").map((g: any) => g.node.id), ["w", "b"], "a completed task's steps include the task");
ok((await refusalAhead(wf, null, { role: "Clerk", signedIn: true })) !== null, "a Clerk is refused before anything runs");
ok((await refusalAhead(wf, null, { role: "Manager", signedIn: true })) === null, "a Manager is not");
ok((await guardRefusal({ action: "approve", subject: "orders" }, null)) === null, "a run with nobody behind it is never asked");
const why = await guardRefusal({ action: "approve", subject: "orders" }, { role: "Clerk", signedIn: true }, "Refund");
ok(typeof why === "string" && why.startsWith("Refund:") && why.includes("approve"), "the refusal says what, in words");

done();
