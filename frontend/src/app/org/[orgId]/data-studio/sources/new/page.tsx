"use client";
// Connect a source (spec §8.2): pick the kind → paste what IT gave you → test → look around → choose what to use.

import { use, useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2, type SourceKind, type SourceTable } from "@/lib/data-studio";
import { StudioHeader } from "@/components/data-studio/StudioHeader";

const STEPS = ["Pick the kind", "Paste what IT gave you", "Test it", "Choose what to use"];

function Connect({ orgId }: { orgId: string }) {
  const router = useRouter();
  const { data } = useQuery({ queryKey: ["studio-kinds", orgId], queryFn: () => studio2.kinds(orgId) });
  const [kind, setKind] = useState<SourceKind | null>(null);
  const [name, setName] = useState("");
  const [pasted, setPasted] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [tested, setTested] = useState<{ ok: boolean; message: string; addresses?: string[] } | null>(null);
  const [tables, setTables] = useState<(SourceTable & { use: boolean })[] | null>(null);
  const step = !kind ? 0 : tables ? 3 : tested?.ok ? 2 : 1;
  const split = () => {
    const settings: Record<string, string> = {}, secrets: Record<string, string> = {};
    for (const f of kind?.fields ?? []) {
      const v = values[f.key] ?? f.default ?? "";
      if (v) (f.secret ? secrets : settings)[f.key] = v;
    }
    return { settings, secrets };
  };
  const fill = useMutation({
    mutationFn: () => studio2.fill(orgId, kind!.kind, pasted),
    onSuccess: (r) => setValues({ ...values, ...r.fields }),
  });
  const test = useMutation({
    mutationFn: () => studio2.test(orgId, { kind: kind!.kind, ...split() }),
    onSuccess: (r) => setTested(r),
  });
  const look = useMutation({
    mutationFn: () => studio2.look(orgId, { kind: kind!.kind, ...split() }),
    onSuccess: (r) => setTables(r.tables.map((t) => ({ ...t, use: true }))),
  });
  const create = useMutation({
    mutationFn: () => studio2.makeSource(orgId, {
      name: name || kind!.title, kind: kind!.kind, ...split(),
      tables: (tables ?? []).map((t) => ({ name: t.name, use: t.use, mode: t.mode, description: t.description, columns: t.columns ?? [] })),
    }),
    onSuccess: (s) => router.replace(`/org/${orgId}/data-studio/sources/${s.id}`),
  });
  const groups = Array.from(new Set((data?.kinds ?? []).map((k) => k.group)));
  const inp = "mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-950";

  return (
    <div className="flex min-h-full flex-col">
      <StudioHeader orgId={orgId} />
      <div className="mx-auto w-full max-w-4xl space-y-6 px-6 py-8">
        <h1 className="text-3xl font-semibold tracking-tight text-slate-900 dark:text-white">Connect a source</h1>
        <ol className="flex flex-wrap gap-2">
          {STEPS.map((s, i) => (
            <li key={s} className={`rounded-full px-3 py-1.5 text-xs font-medium ${i === step ? "bg-blue-600 text-white" : i < step ? "bg-emerald-50 text-emerald-800" : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"}`}>{i + 1} {s}</li>
          ))}
        </ol>
        {!kind && groups.map((g) => (
          <section key={g} className="space-y-2">
            <h2 className="text-sm font-semibold">{g}</h2>
            <div className="grid gap-2 [grid-template-columns:repeat(auto-fill,minmax(160px,1fr))]">
              {(data?.kinds ?? []).filter((k) => k.group === g).map((k) => (
                <button key={k.kind} type="button" onClick={() => {
                  if (k.kind === "file") {   // a file has nothing to connect: make it, then upload on its page
                    studio2.makeSource(orgId, { name: "Uploaded files", kind: "file" })
                      .then((s) => router.replace(`/org/${orgId}/data-studio/sources/${s.id}`));
                    return;
                  }
                  setKind(k); setName(k.title);
                }}
                  className="rounded-xl border border-slate-200 bg-white p-3 text-left text-sm hover:border-blue-500 dark:border-slate-800 dark:bg-slate-900">
                  <b>{k.title}</b>{!k.ready && <span className="mt-1 block text-[11px] text-amber-700">Needs a connector on the server</span>}
                </button>
              ))}
            </div>
          </section>
        ))}
        {kind && kind.kind !== "file" && !tables && (
          <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <label className="block text-xs text-slate-500">Call it<input className={inp} value={name} onChange={(e) => setName(e.target.value)} /></label>
            <div className="space-y-2">
              <label htmlFor="pasted" className="text-sm font-medium">Paste what IT gave you — an email, a connection string, notes from a screenshot</label>
              <textarea id="pasted" rows={4} value={pasted} onChange={(e) => setPasted(e.target.value)} className={inp} />
              <button type="button" onClick={() => fill.mutate()} disabled={!pasted.trim() || fill.isPending}
                className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-700">
                {fill.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}Fill in from this
              </button>
              {fill.data && fill.data.missing.length > 0 && <p className="text-xs text-slate-500">Still needed: {fill.data.missing.join(", ").replaceAll("_", " ")}.</p>}
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              {kind.fields.map((f) => (
                <label key={f.key} className={`text-xs text-slate-500 ${f.multiline ? "sm:col-span-2" : ""}`}>{f.label}
                  {f.choices ? (
                    <select className={inp} value={values[f.key] ?? f.default ?? ""} onChange={(e) => setValues({ ...values, [f.key]: e.target.value })}>
                      {f.choices.map((c) => <option key={c} value={c}>{c}</option>)}
                    </select>
                  ) : f.multiline ? (
                    <textarea rows={4} className={inp} value={values[f.key] ?? ""} onChange={(e) => setValues({ ...values, [f.key]: e.target.value })} />
                  ) : (
                    <input type={f.secret ? "password" : "text"} className={inp} placeholder={f.default} value={values[f.key] ?? ""}
                      onChange={(e) => setValues({ ...values, [f.key]: e.target.value })} />
                  )}
                </label>
              ))}
            </div>
            <p className="text-xs text-slate-500">Passwords and keys are sealed when you save and never shown again.</p>
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => test.mutate()} disabled={test.isPending}
                className="inline-flex items-center gap-1.5 rounded-md bg-blue-600 px-3 py-1.5 text-sm font-medium text-white disabled:opacity-60">
                {test.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}Test the connection
              </button>
              {tested?.ok && (
                <button type="button" onClick={() => look.mutate()} disabled={look.isPending}
                  className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-700">
                  {look.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}Look around
                </button>
              )}
            </div>
            {tested && (
              <div className={`rounded-lg px-4 py-3 text-sm ${tested.ok ? "bg-emerald-50 text-emerald-900" : "bg-red-50 text-red-900"}`}>
                {tested.message}
                {!tested.ok && tested.addresses && tested.addresses.length > 0 && (
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    {tested.addresses.map((a) => <code key={a} className="rounded bg-white px-2 py-1">{a}</code>)}
                    <button type="button" className="text-xs font-medium underline" onClick={() => navigator.clipboard?.writeText(tested.addresses!.join("\n"))}>Copy for IT</button>
                  </div>
                )}
              </div>
            )}
            {look.isError && <p className="text-sm text-red-700">{look.error instanceof ApiError ? look.error.message : "Could not look around."}</p>}
          </section>
        )}
        {tables && (
          <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
            <p className="rounded-lg bg-emerald-50 px-4 py-2 text-sm text-emerald-900">Connected. Here’s what I found — tick what your organisation may use.</p>
            {tables.map((t, i) => (
              <div key={t.name} className="flex flex-wrap items-center gap-3 border-b border-slate-100 py-2 dark:border-slate-800">
                <input type="checkbox" aria-label={`Use ${t.name}`} checked={t.use} onChange={(e) => setTables(tables.map((x, k) => (k === i ? { ...x, use: e.target.checked } : x)))} />
                <span className="min-w-[200px] flex-1 text-sm"><b>{t.name}</b><br /><span className="text-slate-600 dark:text-slate-400">{t.description || (t.rows != null ? `${t.rows.toLocaleString()} rows` : "")}</span></span>
                <div role="group" aria-label={`How to use ${t.name}`} className="flex gap-0.5 rounded-lg bg-slate-100 p-0.5 dark:bg-slate-800">
                  {(["live", "copy"] as const).map((m) => (
                    <button key={m} type="button" disabled={m === "live" && !t.live_ok} onClick={() => setTables(tables.map((x, k) => (k === i ? { ...x, mode: m } : x)))}
                      className={`rounded-md px-2.5 py-1 text-xs disabled:opacity-40 ${t.mode === m ? "bg-white shadow-sm dark:bg-slate-900" : ""}`}>{m === "live" ? "Read live" : "Bring in a copy"}</button>
                  ))}
                </div>
                {t.why && <span className="w-full pl-7 text-xs text-slate-500">{t.why}</span>}
              </div>
            ))}
            <button type="button" onClick={() => create.mutate()} disabled={create.isPending || !tables.some((t) => t.use)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">
              {create.isPending && <Loader2 className="h-4 w-4 animate-spin" />}Add to Your data
            </button>
          </section>
        )}
        {create.isError && <p className="text-sm text-red-700">{create.error instanceof ApiError ? create.error.message : "Could not save the source."}</p>}
      </div>
    </div>
  );
}

export default function ConnectPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Connect orgId={orgId} />;
}
