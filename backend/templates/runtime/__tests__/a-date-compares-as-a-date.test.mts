/**
 * A date compares as a date.
 *
 * node-postgres reads a `date` column as a JS Date; FEEL-lite compared it with
 * `String(date)` ("Sun Jun 21 2026 …"), so `dueDate > request.legalDeadlineDate`
 * was false for every later date and DITANS could never extend a data
 * request's deadline (r21, 2026-12-09).
 */
import { installHarness } from "./_harness.mts";
installHarness({ stubs: {} });
const { evaluateExpression }: any = await import("../feel-lite/index.ts");
let failed = 0;
const eq = (got: unknown, want: unknown, what: string) => { const okk = got === want; if (!okk) failed++; console.log(`  ${okk ? "✓" : "✗"} ${what}${okk ? "" : ` (got ${String(got)})`}`); };
const deadline = new Date(2026, 5, 21); // a `date` column '2026-06-21' as node-postgres gives it
eq(evaluateExpression("dueDate > d", { dueDate: "2026-12-18", d: deadline }), true, "a later calendar date is later than a Date");
eq(evaluateExpression("dueDate > d", { dueDate: "2026-06-21", d: deadline }), false, "the same day is not later");
eq(evaluateExpression("dueDate >= d", { dueDate: "2026-06-21", d: deadline }), true, "the same day is at least the day");
eq(evaluateExpression("d < dueDate", { dueDate: "2026-12-18", d: deadline }), true, "a Date on the left too");
eq(evaluateExpression("a > b", { a: new Date(2026, 0, 2), b: new Date(2026, 0, 1) }), true, "two Dates compare by time");
eq(evaluateExpression('a > "2026-06-20T00:00:00.000Z"', { a: new Date("2026-06-21T00:00:00Z") }), true, "a Date against a timestamp, by its ISO text");
eq(evaluateExpression('x > "2026-01-01"', { x: "2026-02-01" }), true, "two date texts as before");
eq(evaluateExpression("n > 9", { n: "18" }), true, "numbers as before");
if (failed) { console.log(`\n${failed} date comparison test(s) failed.`); process.exit(1); }
console.log("\nAll date comparison tests passed.");
