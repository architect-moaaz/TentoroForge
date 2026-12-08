/**
 * Every route that sets a password holds the app's rules (`signIn.passwordRules`).
 *
 * DITANS's sign-up page asked for eight characters with an uppercase letter, a
 * number and a symbol, while /api/auth/signup took any six (2026-12-01). Runs
 * the SHIPPED app-foundation password-rules.ts, and checks the three routes
 * call it rather than a length of their own.
 */
import { readFileSync } from "node:fs";
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const strict = process.env.RULES === "lab";
installHarness({
  stubs: {
    "@/lib/sign-in-policy": strict
      ? "export const SIGN_IN = { password: true, magicLink: false, sso: [], passwordRules: { minLength: 8, maxLength: 128, upper: true, lower: false, number: true, symbol: true } };"
      : "export const SIGN_IN = { password: true, magicLink: false, sso: [] };",
  },
  redirect: { "@/lib/sign-in-rules": new URL("../../app-foundation/src/lib/sign-in-rules.ts", import.meta.url).pathname },
});
const r: any = await import("../../app-foundation/src/lib/password-rules.ts");

if (strict) {
  ok(r.passwordProblem("Abcdef1!") === null, "8 characters with an uppercase letter, a number and a symbol pass");
  eqJson(r.passwordProblem("abcdef1!"), "Choose a password with at least 8 characters, an uppercase letter, a number and a symbol.",
         "no uppercase letter is refused, with every rule said");
  ok(r.passwordProblem("Abcdefg!") !== null, "no number is refused");
  ok(r.passwordProblem("Abcdefg1") !== null, "no symbol is refused");
  ok(r.passwordProblem("Ab1!xyz") !== null, "seven characters are refused");
  ok(r.passwordProblem("Ünïcode1!") === null, "an uppercase letter is any script's");
  ok(r.passwordProblem("A1!" + "x".repeat(126)) !== null, "over the longest is refused");
  eqJson(r.passwordHint(), "At least 8 characters, with an uppercase letter, a number and a symbol.", "the hint says the rules");
  eqJson(r.passwordChecks("Abc").map((c: any) => c.met), [false, true, false, false], "each rule, met or not, for a checklist");
} else {
  eqJson(r.passwordRules().minLength, 8, "an app projected before the rules existed needs 8");
  ok(r.passwordProblem("123456") !== null, "six characters no longer pass");
  ok(r.passwordProblem("12345678") === null, "eight do");
  eqJson(r.passwordHint(), "At least 8 characters.", "the default hint");
}

// The routes use it; none keeps a length of its own.
const route = (p: string) => readFileSync(new URL(p, import.meta.url), "utf-8");
for (const [name, path] of [
  ["sign-up", "../../app-foundation/src/app/api/auth/signup/route.ts"],
  ["set-password", "../api-auth-set-password/route.ts"],
  ["password reset", "../api-auth-password-reset/route.ts"],
]) {
  const text = route(path);
  ok(text.includes('from "@/lib/password-rules"') && (text.includes("passwordProblem(") || text.includes("passwordRefusal(")), `${name} checks the app's rules`);
  ok(!/\.min\(6|length < 6|MIN_LENGTH = 6/.test(text), `${name} keeps no six-character minimum of its own`);
}
done("a password meets the app's rules");
