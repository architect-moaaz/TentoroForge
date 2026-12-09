"use client";
// Connect a source (spec §8.2): pick the kind → paste what IT gave you → test → choose what to use.

import { use, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Check, ChevronLeft, ClipboardPaste, Copy, Lock, Sparkles } from "lucide-react";
import { ApiError } from "@/lib/api";
import { studio2, type SourceKind, type SourceTable } from "@/lib/data-studio";
import { SourceIcon } from "@/components/data-studio/ItemList";
import { btn, Busy, field, Label, Notice, Spinner, StudioPage } from "@/components/data-studio/kit";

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
  const [copied, setCopied] = useState(false);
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
  const upload = useMutation({
    mutationFn: () => studio2.makeSource(orgId, { name: "Uploaded files", kind: "file" }),
    onSuccess: (s) => router.replace(`/org/${orgId}/data-studio/sources/${s.id}`),
  });
  const groups = Array.from(new Set((data?.kinds ?? []).map((k) => k.group)));
  // files first: the one kind that needs nothing from IT
  groups.sort((a, b) => Number(b === "Files") - Number(a === "Files"));

  return (
    <StudioPage orgId={orgId}>
      <div className="space-y-3">
        <Link href={`/org/${orgId}/data-studio/sources`} className="inline-flex items-center gap-1 text-[13px] font-medium text-ds-ink-2 hover:text-ds-ink">
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />Sources
        </Link>
        <h1 className="text-[28px] font-semibold leading-tight tracking-[-0.015em] text-ds-ink">{kind ? `Connect ${kind.title}` : "Connect a source"}</h1>
      </div>
      <ol className="grid grid-cols-2 gap-2 sm:grid-cols-4" aria-label="Steps">
        {STEPS.map((s, i) => (
          <li key={s} aria-current={i === step ? "step" : undefined}
            className={`flex items-center gap-2 rounded-xl px-3 py-2.5 text-[13px] font-medium ${i === step ? "bg-ds-paper text-ds-ink ring-2 ring-ds-act" : i < step ? "bg-ds-paper text-ds-ink-2 ring-1 ring-ds-line" : "border border-dashed border-ds-line text-ds-ink-3"}`}>
            <span className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold ${i < step ? "bg-ds-good text-white" : i === step ? "bg-ds-act text-white" : "bg-ds-wash text-ds-ink-3"}`}>
              {i < step ? <Check className="h-3 w-3" aria-hidden="true" /> : i + 1}
            </span>
            {s}
          </li>
        ))}
      </ol>

      {!kind && !data && <Spinner />}
      {!kind && groups.map((g) => (
        <section key={g} className="space-y-3">
          <h2 className="text-base font-semibold text-ds-ink">{g}</h2>
          <div className="grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(190px,1fr))]">
            {(data?.kinds ?? []).filter((k) => k.group === g).map((k) => (
              <button key={k.kind} type="button" disabled={upload.isPending}
                onClick={() => { if (k.kind === "file") { upload.mutate(); return; } setKind(k); setName(k.title); }}
                className="flex items-start gap-3 rounded-xl border border-ds-line bg-ds-paper p-3.5 text-left transition-colors hover:border-ds-act">
                <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${k.ready ? "bg-ds-act-soft text-ds-act" : "bg-ds-wash text-ds-ink-3"}`}>
                  {upload.isPending && k.kind === "file" ? <Busy on /> : <SourceIcon kind={k.kind} className="h-4 w-4" />}
                </span>
                <span className="min-w-0">
                  <span className="block text-sm font-semibold text-ds-ink">{k.title}</span>
                  <span className={`block text-xs ${k.ready ? "text-ds-ink-2" : "text-ds-warn"}`}>
                    {!k.ready ? "Needs a connector on the server first" : k.kind === "file" ? "Nothing to set up" : k.live ? "Read live or copy in" : "Copied in"}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </section>
      ))}
      {upload.isError && <Notice tone="bad">{upload.error instanceof ApiError ? upload.error.message : "The file source could not be made."}</Notice>}

      {kind && kind.kind !== "file" && !tables && (
        <div className="space-y-5">
          <section className="space-y-3 rounded-2xl border border-ds-line bg-ds-paper p-6">
            <label htmlFor="pasted" className="flex items-center gap-2 text-[15px] font-semibold text-ds-ink">
              <ClipboardPaste className="h-4 w-4 text-ds-act" aria-hidden="true" />Paste what IT sent you
            </label>
            <p className="text-[13px] text-ds-ink-2">An email, a connection string, or notes from a screenshot. I’ll fill in the form below from it.</p>
            <textarea id="pasted" rows={4} value={pasted} onChange={(e) => setPasted(e.target.value)} className={field} />
            <div className="flex flex-wrap items-center gap-3">
              <button type="button" onClick={() => fill.mutate()} disabled={!pasted.trim() || fill.isPending} className={btn("secondary", "sm")}>
                <Busy on={fill.isPending}><Sparkles className="h-3.5 w-3.5" aria-hidden="true" /></Busy>Fill in the form
              </button>
              {fill.data && (fill.data.missing.length > 0
                ? <span className="text-[13px] text-ds-warn">Still needed: {fill.data.missing.join(", ")}.</span>
                : <span className="text-[13px] text-ds-good">Everything’s filled in. Check it, then test.</span>)}
            </div>
          </section>
          <section className="space-y-5 rounded-2xl border border-ds-line bg-ds-paper p-6">
            <div className="grid gap-4 sm:grid-cols-2">
              <Label text="Call it" className="sm:col-span-2"><input className={field} value={name} onChange={(e) => setName(e.target.value)} /></Label>
              {kind.fields.map((f) => (
                <Label key={f.key} text={f.label} className={f.multiline ? "sm:col-span-2" : ""}>
                  {f.choices ? (
                    <select className={field} value={values[f.key] ?? f.default ?? ""} onChange={(e) => setValues({ ...values, [f.key]: e.target.value })}>
                      {f.choices.map((c) => <option key={c} value={c}>{c}</option>)}
                    </select>
                  ) : f.multiline ? (
                    <textarea rows={4} className={field} value={values[f.key] ?? ""} onChange={(e) => setValues({ ...values, [f.key]: e.target.value })} />
                  ) : (
                    <input type={f.secret ? "password" : "text"} className={field} placeholder={f.default} value={values[f.key] ?? ""} autoComplete={f.secret ? "new-password" : "off"}
                      onChange={(e) => setValues({ ...values, [f.key]: e.target.value })} />
                  )}
                </Label>
              ))}
            </div>
            <p className="flex items-center gap-1.5 text-[13px] text-ds-ink-2"><Lock className="h-3.5 w-3.5" aria-hidden="true" />Passwords and keys are sealed when you save, and never shown again.</p>
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => test.mutate()} disabled={test.isPending} className={btn(tested?.ok ? "secondary" : "primary")}>
                <Busy on={test.isPending} />Test the connection
              </button>
              {tested?.ok && (
                <button type="button" onClick={() => look.mutate()} disabled={look.isPending} className={btn("primary")}>
                  <Busy on={look.isPending} />See what’s in it
                </button>
              )}
            </div>
            {tested && (
              <Notice tone={tested.ok ? "good" : "bad"}>
                {tested.message}
                {!tested.ok && tested.addresses && tested.addresses.length > 0 && (
                  <span className="mt-2 flex flex-wrap items-center gap-2">
                    {tested.addresses.map((a) => <code key={a} className="rounded-md bg-ds-paper px-2 py-0.5 text-xs text-ds-ink">{a}</code>)}
                    <button type="button" className={btn("secondary", "sm")} onClick={() => { navigator.clipboard?.writeText(tested.addresses!.join("\n")); setCopied(true); }}>
                      {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}{copied ? "Copied" : "Copy for IT"}
                    </button>
                  </span>
                )}
              </Notice>
            )}
            {(test.isError || look.isError) && <Notice tone="bad">{((test.error ?? look.error) instanceof ApiError) ? (test.error ?? look.error)!.message : "That didn’t work. Check the details with IT."}</Notice>}
          </section>
        </div>
      )}
      {tables && (
        <section className="ds-rise space-y-4 rounded-2xl border border-ds-line bg-ds-paper p-6">
          <Notice tone="good">Connected. Here’s what I found. Tick what your organisation may use.</Notice>
          <ul className="divide-y divide-ds-line">
            {tables.map((t, i) => (
              <li key={t.name} className="flex flex-wrap items-center gap-3 py-3">
                <input type="checkbox" aria-label={`Use ${t.name}`} checked={t.use} className="h-4 w-4 accent-[var(--ds-act)]"
                  onChange={(e) => setTables(tables.map((x, k) => (k === i ? { ...x, use: e.target.checked } : x)))} />
                <span className="min-w-[200px] flex-1">
                  <span className="block text-sm font-semibold text-ds-ink">{t.name}</span>
                  <span className="block text-[13px] text-ds-ink-2">{t.description || (t.rows != null ? `${t.rows.toLocaleString()} rows` : "")}</span>
                  {t.why && <span className="block text-xs text-ds-ink-3">{t.why}</span>}
                </span>
                <div role="radiogroup" aria-label={`How to use ${t.name}`} className="flex rounded-lg bg-ds-wash p-0.5 ring-1 ring-inset ring-ds-line">
                  {(["live", "copy"] as const).map((m) => (
                    <button key={m} type="button" role="radio" aria-checked={t.mode === m} disabled={m === "live" && !t.live_ok}
                      onClick={() => setTables(tables.map((x, k) => (k === i ? { ...x, mode: m } : x)))}
                      className={`rounded-md px-2.5 py-1 text-xs font-medium disabled:opacity-40 ${t.mode === m ? "bg-ds-paper text-ds-ink shadow-sm" : "text-ds-ink-2"}`}>
                      {m === "live" ? "Read live" : "Bring in a copy"}
                    </button>
                  ))}
                </div>
              </li>
            ))}
          </ul>
          <button type="button" onClick={() => create.mutate()} disabled={create.isPending || !tables.some((t) => t.use)} className={btn("primary")}>
            <Busy on={create.isPending} />Add to Your data
          </button>
          {create.isError && <Notice tone="bad">{create.error instanceof ApiError ? create.error.message : "The source could not be saved."}</Notice>}
        </section>
      )}
    </StudioPage>
  );
}

export default function ConnectPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <Connect orgId={orgId} />;
}
