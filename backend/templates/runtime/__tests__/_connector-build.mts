/**
 * Not a test: builds the request of each case read from stdin with the SHIPPED
 * connector-action.ts and prints them as JSON, for
 * tests/services/test_a_connected_system_step_sends_what_forge_tested.py,
 * which compares them with what Forge's own runner sends.
 *   stdin:  [{spec, action, keys, inputs}]
 *   stdout: [{method, url, headers, body}]
 */
const { build } = await import("../workflows/connector-action.ts");
let raw = "";
for await (const chunk of process.stdin) raw += chunk;
const cases = JSON.parse(raw);
const out = cases.map((c: any) => build(c.spec, c.spec.actions[c.action].request, c.keys, c.inputs));
process.stdout.write(JSON.stringify(out));
