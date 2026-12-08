"use client";
// A Data Studio board or report opened by its link (spec §4.3) — no sign-in.
// Shows the cut it was made to show; asks for a password or an emailed code when it was made to.

import { use, useCallback, useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { AnswerChart } from "@/components/data-studio/AnswerChart";
import { FORMATS, type RunResult } from "@/lib/data-studio";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:6500";
const SPAN: Record<number, string> = { 1: "lg:col-span-1", 2: "lg:col-span-2", 3: "lg:col-span-3", 4: "lg:col-span-4" };

type About = { name: string; kind: string; mode: string; allow_export: boolean; needs: { password: boolean; email_domain: string | null }; cut_label: string };

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${API}/api/studio-links/${path}`, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) {
    let msg = "This link could not be opened.";
    try { msg = (await res.json()).detail ?? msg; } catch { /* keep the words */ }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

function Opened({ token }: { token: string }) {
  const [about, setAbout] = useState<About | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [sent, setSent] = useState(false);
  const [data, setData] = useState<(RunResult & { name: string }) | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { call<About>(token).then(setAbout, (e) => setError(e.message)); }, [token]);
  const open = useCallback(async () => {
    setBusy(true); setError(null);
    try { setData(await call(`${token}/open`, { password: password || null, email: email || null, code: code || null })); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }, [token, password, email, code]);
  useEffect(() => { if (about && !about.needs.password && !about.needs.email_domain) open(); }, [about]);  // eslint-disable-line react-hooks/exhaustive-deps

  const exportAs = async (format: string) => {
    const res = await fetch(`${API}/api/studio-links/${token}/export`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ format, password: password || null, email: email || null, code: code || null }) });
    if (!res.ok) { setError("Export failed."); return; }
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url; a.download = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") || "")?.[1] || `export.${format}`;
    a.click(); setTimeout(() => URL.revokeObjectURL(url), 2000);
  };

  const inp = "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm";
  return (
    <main className="min-h-screen bg-slate-50 px-4 py-10 text-slate-900">
      <div className="mx-auto max-w-6xl space-y-6">
        {error && !about && <p className="rounded-lg bg-white p-6 text-center text-slate-700 shadow-sm">{error}</p>}
        {about && !data && (about.needs.password || about.needs.email_domain) && (
          <form onSubmit={(e) => { e.preventDefault(); open(); }} className="mx-auto max-w-sm space-y-3 rounded-xl bg-white p-6 shadow-sm">
            <h1 className="text-lg font-semibold">{about.name}</h1>
            {about.needs.password && <label className="block text-sm">Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} className={`${inp} mt-1`} /></label>}
            {about.needs.email_domain && (
              <div className="space-y-2">
                <label className="block text-sm">Your @{about.needs.email_domain} address
                  <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} className={`${inp} mt-1`} /></label>
                {!sent ? (
                  <button type="button" onClick={async () => { try { await call(`${token}/code`, { email }); setSent(true); } catch (e) { setError((e as Error).message); } }}
                    className="rounded-md border border-slate-300 px-3 py-1.5 text-sm">Send me a code</button>
                ) : <label className="block text-sm">The code we sent<input value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" className={`${inp} mt-1`} /></label>}
              </div>
            )}
            <button type="submit" disabled={busy} className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-60">
              {busy && <Loader2 className="h-4 w-4 animate-spin" />}Open
            </button>
            {error && <p className="text-sm text-red-700">{error}</p>}
          </form>
        )}
        {about && !data && !about.needs.password && !about.needs.email_domain && !error && <Loader2 className="mx-auto h-6 w-6 animate-spin text-slate-400" />}
        {data && (
          <>
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <h1 className="text-2xl font-semibold">{data.name}</h1>
                <p className="text-xs text-slate-500">{about?.cut_label} · {data.fresh}</p>
              </div>
              {about?.allow_export && (
                <div className="flex flex-wrap gap-2">{FORMATS.map((f) => (
                  <button key={f.id} type="button" onClick={() => exportAs(f.id)} className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium">{f.name}</button>
                ))}</div>
              )}
            </div>
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-4">
              {data.tiles.map((t) => (
                <section key={t.id} className={`flex min-w-0 flex-col gap-3 rounded-xl border border-slate-200 bg-white p-4 ${SPAN[t.w ?? 2] ?? SPAN[2]}`}>
                  <h2 className="text-sm font-semibold">{t.title}</h2>
                  {t.kind === "text" ? <p className="whitespace-pre-wrap text-sm">{t.text}</p>
                    : t.error ? <p className="text-sm text-amber-800">{t.error}</p>
                    : t.columns && t.rows ? <AnswerChart chart={t.chart ?? "table"} columns={t.columns} rows={t.rows} /> : null}
                </section>
              ))}
            </div>
            <p className="text-center text-xs text-slate-400">Shared from Forge Data Studio</p>
          </>
        )}
      </div>
    </main>
  );
}

export default function LinkPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  return <Opened token={token} />;
}
