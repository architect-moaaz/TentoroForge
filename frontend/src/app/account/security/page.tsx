"use client";

// Two-step sign-in for Forge itself (backend services/two_step.py): an authenticator app's code after the password,
// and ten recovery codes for a lost phone, shown once.
import { useEffect, useState } from "react";
import Link from "next/link";
import { QRCodeSVG } from "qrcode.react";
import { AlertCircle, ArrowLeft, Check, Copy, KeyRound, Loader2, ShieldCheck } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { AuthGuard } from "@/components/auth-guard";
import { useAuthStore } from "@/stores/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

type Status = { on: boolean; since: string | null; recovery_left: number; password_sign_in: boolean };

export default function SecurityPage() {
  return <AuthGuard><Security /></AuthGuard>;
}

function Security() {
  const fetchUser = useAuthStore((s) => s.fetchUser);
  const [status, setStatus] = useState<Status | null>(null);
  const [setup, setSetup] = useState<{ secret: string; link: string } | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const load = () => api.get<Status>("/api/auth/two-step").then(setStatus).catch(() => setStatus(null));
  useEffect(() => { load(); }, []);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError(null);
    try { await fn(); } catch (e) { setError(e instanceof ApiError ? e.message : "That didn't work. Try again."); }
    finally { setBusy(false); }
  };
  const start = () => run(async () => { setSetup(await api.post<{ secret: string; link: string }>("/api/auth/two-step/setup")); setCode(""); });
  const confirm = () => run(async () => {
    const r = await api.post<{ recovery_codes: string[] }>("/api/auth/two-step/on", { code });
    setCodes(r.recovery_codes); setSetup(null); setCode(""); await load(); await fetchUser();
  });
  const off = () => run(async () => {
    await api.post("/api/auth/two-step/off", { code }); setCode(""); setCodes(null); await load(); await fetchUser();
  });
  const fresh = () => run(async () => {
    const r = await api.post<{ recovery_codes: string[] }>("/api/auth/two-step/recovery-codes", { code });
    setCodes(r.recovery_codes); setCode(""); await load();
  });

  return (
    <div className="mx-auto max-w-2xl px-6 py-10">
      <Link href="/" className="mb-6 inline-flex items-center gap-1.5 text-sm text-slate-500 hover:text-slate-700"><ArrowLeft className="h-4 w-4" />Back</Link>
      <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight text-slate-900 dark:text-white">
        <ShieldCheck className="h-6 w-6" />Two-step sign-in
      </h1>
      <p className="mt-2 text-sm text-slate-500">
        After your password, Forge asks for a six-digit code from an authenticator app on your phone, such as Google
        Authenticator, Microsoft Authenticator or 1Password. Someone who learns your password still can't sign in.
      </p>

      {error && (
        <div className="mt-6 flex items-start gap-2.5 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" /><span>{error}</span>
        </div>
      )}

      {!status ? <Loader2 className="mt-8 h-5 w-5 animate-spin text-slate-400" /> : !status.password_sign_in ? (
        <p className="mt-8 rounded-lg border border-slate-200 p-4 text-sm text-slate-600">
          You sign in with Google, Microsoft or your organisation&apos;s SSO, so the second step is set there, not here.
        </p>
      ) : codes ? (
        <section className="mt-8 space-y-4 rounded-xl border border-amber-200 bg-amber-50 p-5">
          <h2 className="flex items-center gap-2 font-semibold text-amber-900"><KeyRound className="h-4 w-4" />Your recovery codes</h2>
          <p className="text-sm text-amber-900">
            Keep these somewhere safe, away from your phone. Each one signs you in once if you lose it. They are shown
            only now.
          </p>
          <ul className="grid grid-cols-2 gap-2 font-mono text-sm">{codes.map((c) => <li key={c} className="rounded bg-white px-3 py-1.5">{c}</li>)}</ul>
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => { navigator.clipboard.writeText(codes.join("\n")); setCopied(true); }}>
              {copied ? <Check className="mr-2 h-4 w-4" /> : <Copy className="mr-2 h-4 w-4" />}{copied ? "Copied" : "Copy them"}
            </Button>
            <Button onClick={() => { setCodes(null); setCopied(false); }}>I&apos;ve kept them</Button>
          </div>
        </section>
      ) : status.on ? (
        <section className="mt-8 space-y-4 rounded-xl border border-slate-200 p-5">
          <p className="flex items-center gap-2 text-sm font-medium text-emerald-700"><Check className="h-4 w-4" />
            On since {status.since ? new Date(status.since).toLocaleDateString() : "—"}. {status.recovery_left} recovery codes left.</p>
          <div className="space-y-1.5">
            <Label htmlFor="code">A code from your app (or a recovery code)</Label>
            <Input id="code" inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} className="h-11 max-w-xs" />
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" disabled={busy || code.trim().length < 6} onClick={fresh}>New recovery codes</Button>
            <Button variant="destructive" disabled={busy || code.trim().length < 6} onClick={off}>Turn off</Button>
          </div>
        </section>
      ) : setup ? (
        <section className="mt-8 space-y-5 rounded-xl border border-slate-200 p-5">
          <ol className="list-decimal space-y-1 pl-5 text-sm text-slate-600">
            <li>In your authenticator app, add an account and scan this code.</li>
            <li>Type the six-digit code it shows.</li>
          </ol>
          <div className="flex flex-wrap items-center gap-6">
            <div className="rounded-lg bg-white p-3 ring-1 ring-slate-200"><QRCodeSVG value={setup.link} size={168} /></div>
            <div className="min-w-0 text-sm text-slate-600">
              <p>Can&apos;t scan it? Type this key instead:</p>
              <p className="mt-1 break-all font-mono text-[13px] text-slate-900">{setup.secret.replace(/(.{4})/g, "$1 ").trim()}</p>
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="first-code">Code from the app</Label>
            <Input id="first-code" inputMode="numeric" autoComplete="one-time-code" autoFocus value={code}
              onChange={(e) => setCode(e.target.value)} className="h-11 max-w-xs text-lg tracking-[0.3em]" />
          </div>
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => setSetup(null)}>Cancel</Button>
            <Button disabled={busy || code.trim().length < 6} onClick={confirm}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}Turn on</Button>
          </div>
        </section>
      ) : (
        <section className="mt-8 rounded-xl border border-slate-200 p-5">
          <p className="text-sm text-slate-600">Two-step sign-in is off.</p>
          <Button className="mt-4" disabled={busy} onClick={start}>{busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}Set it up</Button>
        </section>
      )}
    </div>
  );
}
