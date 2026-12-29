"use client";

import { useState } from "react";
import { getSession, signIn } from "next-auth/react";
import { useRouter } from "next/navigation";
import { afterSignIn, roleAfterSignIn } from "@/lib/landing";
import { fetchEnrolment, stopMessage, toRequestAccess, type AuthenticatorEnrolment, type SignInStop } from "@/sdk/auth";

/**
 * The sign-in form's state. Past the password the platform may stop short of
 * a session (`lib/sign-in-guard.ts`): the address is paused after five wrong
 * passwords, or the person turned two-step on and a code was emailed. Then
 * `step` is "code": the same form comes back with `code` (and `remember` to
 * trust this browser for thirty days).
 *
 * AN AUTHENTICATOR APP, where the person's role asks for one
 * (`signIn.roleRules`): `step` "code" with `stop.method === "authenticator"`
 * takes the app's code or a backup code; `step` "enrol" sets the app up
 * first (`enrolment`: the QR address, the secret, the backup codes) and the
 * first code turns it on; then `step` "backupCodes" shows the codes once and
 * `finish()` goes on.
 */
export function useLogin(callbackUrl: string = "/dashboard") {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [remember, setRemember] = useState(true);
  const [step, setStep] = useState<"password" | "code" | "enrol" | "backupCodes">("password");
  const [stop, setStop] = useState<SignInStop | null>(null);
  const [enrolment, setEnrolment] = useState<AuthenticatorEnrolment | null>(null);
  const [error, setError] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const router = useRouter();

  const go = async () => {
    // Every role to its own page — the template's sign-in sent everyone
    // to "/" (`lib/landing.ts`).
    router.push(afterSignIn(callbackUrl, await roleAfterSignIn(getSession)));
    router.refresh();
  };

  const attempt = async (withCode: boolean, given?: string) => {
    setIsLoading(true);
    setError("");
    const enrolling = step === "enrol" && !!enrolment;
    try {
      const result = await signIn("credentials", {
        email,
        password,
        redirect: false,
        ...(withCode ? { code: given ?? code, remember: remember ? "true" : "false" } : {}),
      });

      if (result?.error) {
        let s: SignInStop | null = null;
        try { s = result.error.startsWith("{") ? JSON.parse(result.error) : null; } catch { s = null; }
        if (toRequestAccess(s)) return;
        setStop(s);
        if (s?.code === "AUTHENTICATOR_ENROL") {
          // The set-up comes in a body, fetched with the stop's ticket.
          const e = await fetchEnrolment(s.setup);
          if (!e) { setStep("password"); setError("Setting up your authenticator app could not start. Sign in again."); return; }
          setEnrolment(e);
          setStep("enrol");
        } else if (s?.enrolling) setStep("enrol");
        else if (s && !["SIGN_IN_PAUSED", "AUTHENTICATOR_UNREADABLE", "SIGN_IN_UNAVAILABLE"].includes(s.code)) setStep("code");
        setError(s ? stopMessage(s) ?? "" : "Invalid email or password");
      } else if (result?.ok) {
        if (enrolling && (enrolment?.backupCodes.length ?? 0) > 0) { setStep("backupCodes"); return; }
        await go();
      }
    } catch {
      setError("An error occurred during login");
    } finally {
      setIsLoading(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    await attempt(step === "code" || step === "enrol");
  };
  /** A new code: the password again, without one. */
  const resend = () => { setCode(""); void attempt(false); };
  const back = () => { setStep("password"); setStop(null); setCode(""); setError(""); setEnrolment(null); };
  /** A code given directly (the authenticator set-up's own field). */
  const submitCode = (given: string) => { setCode(given); void attempt(true, given); };
  /** Past the backup codes: where the person goes. */
  const finish = () => { setEnrolment(null); void go(); };

  return { email, setEmail, password, setPassword, code, setCode, remember, setRemember, step, stop, enrolment, error, isLoading, handleSubmit, resend, back, finish, submitCode };
}
