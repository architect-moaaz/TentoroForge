"use client";

/**
 * Sign-in: how people sign in to this app, with no code.
 *
 * - Email and password, and a sign-in link by email, on or off.
 * - Google, Microsoft, LinkedIn, Okta, any OpenID Connect provider, or SAML,
 *   each set up in four steps: register the app's redirect addresses at the
 *   provider, paste its keys here, check the connection, and say who may sign
 *   in and what a new person becomes.
 *
 * Every change goes through the same Blueprint seams Smith uses when asked.
 * The keys are this app's own: they are never shown again once saved, and a
 * publish is what puts them in the live app.
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronDown, Copy, ExternalLink, Plus, Trash2, X } from "lucide-react";

import { api } from "@/lib/api";
import { ProviderLogo } from "@/components/app-settings/ProviderLogo";
import { useAppSettingsStore } from "@/stores/appSettings";

type Held = { set: boolean; from: "app" | "organisation" | null };
export type SignInCallback = { kind: string; label: string; address: string; url: string };
export type SignInProvider = {
  id: string; name: string; kind: "oidc" | "saml"; provider: string; brand: string;
  domains: string[]; provisioning: "invite_only" | "just_in_time"; signUpRole: string | null;
  roleFrom: { claim: string; map: Record<string, string>; default: string | null } | null;
  keys: { clientId: Held; clientSecret: Held; issuer: Held };
  issuer: string; issuerFixed: boolean; tenant: string | null;
  status: "connected" | "needs_keys" | "not_checked" | "check_failed" | "not_proven";
  check: { ok: boolean | null; said: string; at: number } | null;
  callbacks: SignInCallback[];
  names: { issuer: string; clientId: string; clientSecret: string };
};
export type SignInCard = { provider: string; name: string; kind: "oidc" | "saml"; asks: string[]; console: string; steps: string };
export type SignInSettings = {
  password: boolean; magicLink: boolean; providers: SignInProvider[];
  roles: {
    id: string; name: string;
    /** Two-step sign-in for this role's people: an authenticator app's code. */
    authenticator?: "off" | "optional" | "required";
    /** Set when only a rule shared with these roles asks for that much. */
    authenticatorSharedWith?: string[];
  }[];
  addresses: { kind: string; label: string; address: string }[];
  cards: SignInCard[]; samlBridge: boolean;
};
type Answer = { said?: string; view: SignInSettings };
type CheckAnswer = { ok: boolean | null; said: string; view: SignInSettings };

export const signInKey = (projectId: string) => ["app-sign-in", projectId];
/** Providers an app has one of: their card opens the one there is. Okta, OpenID Connect and SAML may be several. */
const ONE_EACH = ["google", "microsoft", "linkedin"];

const input = "block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100";

const STATUS: Record<SignInProvider["status"], { label: string; tone: string }> = {
  connected: { label: "Connected", tone: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300" },
  needs_keys: { label: "Needs keys", tone: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300" },
  not_checked: { label: "Not checked", tone: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300" },
  check_failed: { label: "Check failed", tone: "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300" },
  not_proven: { label: "Keys not refused", tone: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300" },
};

function errorText(err: unknown): string {
  const detail = (err as { detail?: unknown; message?: unknown } | null)?.detail ?? (err as { message?: unknown } | null)?.message;
  return typeof detail === "string" && detail ? detail : "That did not work. Try again.";
}

/** The id a new provider's entry will get: its word, else `<word>_2`, … (as the platform names it). */
export function nextEntryId(provider: string, taken: string[]): string {
  if (!taken.includes(provider)) return provider;
  let n = 2;
  while (taken.includes(`${provider}_${n}`)) n += 1;
  return `${provider}_${n}`;
}

function CopyLine({ label, url }: { label: string; url: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <li className="flex items-center gap-2" data-sign-in-callback="">
      <span className="w-36 shrink-0 text-xs text-slate-500">{label}</span>
      <code className="min-w-0 flex-1 break-all rounded bg-slate-100 px-2 py-1 text-xs dark:bg-slate-900">{url}</code>
      <button type="button" aria-label={`Copy the ${label} redirect address`} className="rounded-md border px-2 py-1 text-xs"
        onClick={() => { void navigator.clipboard?.writeText(url); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
        {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
      </button>
    </li>
  );
}

function Step({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h5 className="flex items-center gap-2 text-sm font-medium">
        <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-slate-900 text-xs text-white dark:bg-white dark:text-slate-900">{n}</span>
        {title}
      </h5>
      <div className="space-y-2 pl-7">{children}</div>
    </section>
  );
}

type Draft = {
  clientId: string; clientSecret: string; issuer: string; tenant: string; anyTenant: boolean;
  metadataUrl: string; metadataXml: string;
  who: "anyone" | "domains"; domains: string;
  newPeople: "just_in_time" | "invite_only"; signUpRole: string;
  groups: { group: string; role: string }[]; claim: string; name: string;
};

function draftOf(p: SignInProvider | null, card: SignInCard, roles: SignInSettings["roles"]): Draft {
  return {
    clientId: "", clientSecret: "", issuer: p && !p.issuerFixed ? p.issuer : "", tenant: p?.tenant ?? "", anyTenant: !p?.tenant,
    metadataUrl: "", metadataXml: "",
    who: p?.domains.length ? "domains" : "anyone", domains: (p?.domains ?? []).join(", "),
    newPeople: p?.provisioning ?? "just_in_time", signUpRole: p?.signUpRole ?? roles[0]?.id ?? "",
    groups: Object.entries(p?.roleFrom?.map ?? {}).map(([group, role]) => ({ group, role })),
    claim: p?.roleFrom?.claim ?? "groups", name: p?.name ?? card.name,
  };
}

/** One provider, set up or changed in four steps. `entry` is null for a new one. */
function ProviderFlow({ projectId, data, card, entry, onClose }: {
  projectId: string; data: SignInSettings; card: SignInCard; entry: SignInProvider | null; onClose: () => void;
}) {
  const qc = useQueryClient();
  const [d, setD] = useState<Draft>(() => draftOf(entry, card, data.roles));
  const [entryId, setEntryId] = useState<string | null>(entry?.id ?? null);
  const [result, setResult] = useState<{ ok: boolean | null; said: string } | null>(
    entry?.check ? { ok: entry.check.ok, said: entry.check.said } : null);
  const [saved, setSaved] = useState<string>("");
  const set = (patch: Partial<Draft>) => setD((x) => ({ ...x, ...patch }));
  const current = data.providers.find((p) => p.id === entryId) ?? entry;
  const id = entryId ?? nextEntryId(card.provider, data.providers.map((p) => p.id));
  const callbacks: SignInCallback[] = current?.callbacks ??
    data.addresses.map((a) => ({ ...a, url: `${a.address.replace(/\/+$/, "")}/api/auth/callback/${id}` }));
  const saml = card.kind === "saml";
  const brand = current?.brand ?? card.provider;

  const body = () => {
    const keys: Record<string, string> = {};
    if (d.clientId.trim()) keys.clientId = d.clientId.trim();
    if (d.clientSecret.trim()) keys.clientSecret = d.clientSecret.trim();
    // The tenant and the issuer go only when changed: saving who may sign in
    // must not undo a check the keys passed.
    const tenant = d.anyTenant ? "" : d.tenant.trim();
    if (card.asks.includes("tenant") && tenant !== (current?.tenant ?? "")) keys.tenant = tenant;
    const issuer = d.issuer.trim();
    if (card.asks.includes("issuer") && issuer && issuer !== (current && !current.issuerFixed ? current.issuer : "")) keys.issuer = issuer;
    const roleMap: Record<string, string> = {};
    for (const g of d.groups) if (g.group.trim() && g.role) roleMap[g.group.trim()] = g.role;
    return {
      name: d.name.trim() || card.name,
      domains: d.who === "anyone" ? [] : d.domains.split(/[\s,;]+/).map((x) => x.trim().replace(/^@/, "")).filter(Boolean),
      provisioning: d.newPeople,
      ...(d.newPeople === "just_in_time" && d.signUpRole ? { signUpRole: d.signUpRole } : {}),
      ...(d.groups.length || current?.roleFrom ? { roleMap, roleClaim: d.claim.trim() || "groups" } : {}),
      ...(Object.keys(keys).length && !saml ? { keys } : {}),
    };
  };

  /** Add the provider when it is new, then save its settings and keys. */
  const persist = async (): Promise<{ eid: string; res: Answer }> => {
    let eid = entryId;
    if (!eid) {
      const added = await api.post<{ entry: string; view: SignInSettings }>(`/api/projects/${projectId}/sign-in/providers`,
        { provider: card.provider, name: d.name.trim() || card.name });
      eid = added.entry;
      setEntryId(eid);
    }
    const res = await api.patch<Answer>(`/api/projects/${projectId}/sign-in/providers/${eid}`, body());
    qc.setQueryData(signInKey(projectId), res.view);
    set({ clientId: "", clientSecret: "" });
    return { eid, res };
  };
  const save = useMutation({
    mutationFn: persist,
    onSuccess: ({ res }) => setSaved(res.said || "Saved."),
  });
  const check = useMutation({
    mutationFn: async (): Promise<CheckAnswer> => {
      const { eid } = await persist();
      return api.post<CheckAnswer>(`/api/projects/${projectId}/sign-in/providers/${eid}/check`,
        saml ? { metadataUrl: d.metadataUrl.trim(), metadataXml: d.metadataXml } : {});
    },
    onSuccess: (res) => { qc.setQueryData(signInKey(projectId), res.view); setResult({ ok: res.ok, said: res.said }); },
  });

  const held = (h: Held | undefined) => (h?.set ? (h.from === "organisation" ? "set on your organisation's Integrations page" : "saved") : "");
  const busy = save.isPending || check.isPending;

  return (
    <div className="space-y-5 rounded-md border p-4" data-sign-in-flow={card.provider}>
      <header className="flex items-center justify-between gap-2">
        <h4 className="flex items-center gap-2 text-sm font-semibold">
          <ProviderLogo brand={brand} /> {entry ? `${entry.name}` : `Add ${card.name} sign-in`}
          {current && <span className={`rounded px-1.5 py-0.5 text-xs font-normal ${STATUS[current.status].tone}`}>{STATUS[current.status].label}</span>}
        </h4>
        <button type="button" aria-label="Close" onClick={onClose} className="rounded-md p-1 hover:bg-slate-100 dark:hover:bg-slate-800">
          <X className="h-4 w-4" />
        </button>
      </header>

      <Step n={1} title={`Tell ${card.name} where to send people back`}>
        <p className="text-sm text-slate-600 dark:text-slate-300">{card.steps}</p>
        {card.console && (
          <a href={card.console} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-sm underline">
            Open {card.name}&rsquo;s settings <ExternalLink className="h-3 w-3" />
          </a>
        )}
        <ul className="space-y-1.5">
          {callbacks.map((c) => <CopyLine key={c.url} label={c.label} url={c.url} />)}
        </ul>
        <p className="text-xs text-slate-500">Add every one: people sign in on Test and on the live app, at each of its addresses.</p>
      </Step>

      <Step n={2} title={saml ? "Add the identity provider's details" : `Paste the keys from ${card.name}`}>
        {saml ? (
          <div className="space-y-2">
            <label className="block space-y-1 text-xs text-slate-500">
              <span>Metadata address</span>
              <input value={d.metadataUrl} onChange={(e) => set({ metadataUrl: e.target.value })} className={input}
                placeholder="https://idp.example.com/metadata" />
            </label>
            <label className="block space-y-1 text-xs text-slate-500">
              <span>…or the metadata file</span>
              <input type="file" accept=".xml,text/xml,application/xml" className="block text-sm"
                onChange={(e) => { const f = e.target.files?.[0]; if (f) void f.text().then((t) => set({ metadataXml: t })); }} />
            </label>
            {d.metadataXml && <p className="text-xs text-slate-500">Metadata file read ({d.metadataXml.length.toLocaleString()} characters).</p>}
            {!data.samlBridge && (
              <p className="text-xs text-amber-700 dark:text-amber-300">This platform does not host its SAML bridge yet: the check will read the metadata and say what is missing.</p>
            )}
          </div>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            {card.asks.includes("tenant") && (
              <fieldset className="space-y-1 text-xs text-slate-500 sm:col-span-2">
                <legend>Which Microsoft accounts</legend>
                <label className="flex items-center gap-2 text-sm text-slate-900 dark:text-slate-100">
                  <input type="radio" checked={d.anyTenant} onChange={() => set({ anyTenant: true })} /> Any work, school or personal Microsoft account
                </label>
                <label className="flex items-center gap-2 text-sm text-slate-900 dark:text-slate-100">
                  <input type="radio" checked={!d.anyTenant} onChange={() => set({ anyTenant: false })} /> Only my organisation&rsquo;s accounts
                </label>
                {!d.anyTenant && (
                  <input value={d.tenant} onChange={(e) => set({ tenant: e.target.value })} className={input} aria-label="Tenant ID"
                    placeholder="Tenant ID, from Entra's Overview page (or contoso.onmicrosoft.com)" />
                )}
              </fieldset>
            )}
            {card.asks.includes("issuer") && (
              <label className="space-y-1 text-xs text-slate-500 sm:col-span-2">
                <span>{card.provider === "okta" ? "Okta domain" : "Issuer address"}</span>
                <input value={d.issuer} onChange={(e) => set({ issuer: e.target.value })} className={input}
                  placeholder={card.provider === "okta" ? "acme.okta.com" : "https://id.example.com"} />
              </label>
            )}
            <label className="space-y-1 text-xs text-slate-500">
              <span>Client ID {held(current?.keys.clientId) && <em className="not-italic text-emerald-700 dark:text-emerald-300">· {held(current?.keys.clientId)}</em>}</span>
              <input value={d.clientId} onChange={(e) => set({ clientId: e.target.value })} className={input} autoComplete="off"
                placeholder={current?.keys.clientId.set ? "Leave empty to keep it" : ""} />
            </label>
            <label className="space-y-1 text-xs text-slate-500">
              <span>Client secret {held(current?.keys.clientSecret) && <em className="not-italic text-emerald-700 dark:text-emerald-300">· {held(current?.keys.clientSecret)}</em>}</span>
              <input type="password" value={d.clientSecret} onChange={(e) => set({ clientSecret: e.target.value })} className={input}
                autoComplete="new-password" placeholder={current?.keys.clientSecret.set ? "Leave empty to keep it" : ""} />
            </label>
            {current && !current.issuerFixed && current.issuer && (
              <p className="text-xs text-slate-500 sm:col-span-2">Signs in at <code>{current.issuer}</code></p>
            )}
          </div>
        )}
      </Step>

      <Step n={3} title="Check the connection">
        <button type="button" disabled={busy} onClick={() => { setResult(null); check.mutate(); }}
          className="rounded-md border px-3 py-1.5 text-sm disabled:opacity-50">
          {check.isPending ? "Checking…" : "Save and check connection"}
        </button>
        {result && (
          <p data-sign-in-check="" className={`rounded-md p-2 text-sm ${result.ok === true
            ? "bg-emerald-50 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"
            : result.ok === false ? "bg-red-50 text-red-800 dark:bg-red-950 dark:text-red-300"
              : "bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-300"}`}>{result.said}</p>
        )}
        {check.isError && <p className="text-sm text-red-700 dark:text-red-300">{errorText(check.error)}</p>}
      </Step>

      <Step n={4} title="Who may sign in">
        <fieldset className="space-y-1 text-sm">
          <label className="flex items-center gap-2"><input type="radio" checked={d.who === "anyone"} onChange={() => set({ who: "anyone" })} /> Anyone with a {card.name} account</label>
          <label className="flex items-center gap-2"><input type="radio" checked={d.who === "domains"} onChange={() => set({ who: "domains" })} /> Only these email domains</label>
          {d.who === "domains" && (
            <input value={d.domains} onChange={(e) => set({ domains: e.target.value })} className={input} aria-label="Email domains"
              placeholder="acme.com, acme.co.uk" />
          )}
        </fieldset>
        <fieldset className="space-y-1 text-sm">
          <legend className="text-xs text-slate-500">Someone new</legend>
          <label className="flex flex-wrap items-center gap-2">
            <input type="radio" checked={d.newPeople === "just_in_time"} onChange={() => set({ newPeople: "just_in_time" })} />
            Create their account automatically, as
            <select value={d.signUpRole} onChange={(e) => set({ signUpRole: e.target.value, newPeople: "just_in_time" })}
              className="rounded-md border bg-transparent px-2 py-1 text-sm" aria-label="Role for new people">
              {data.roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-2">
            <input type="radio" checked={d.newPeople === "invite_only"} onChange={() => set({ newPeople: "invite_only" })} />
            Only people already invited may sign in
          </label>
        </fieldset>
        <details className="text-sm">
          <summary className="cursor-pointer text-xs text-slate-500">Give a role by the person&rsquo;s group in {card.name} (optional)</summary>
          <div className="mt-2 space-y-2">
            {d.groups.map((g, i) => (
              <div key={i} className="flex items-center gap-2">
                <input value={g.group} placeholder="Group name" aria-label="Group name" className={input}
                  onChange={(e) => set({ groups: d.groups.map((x, j) => (j === i ? { ...x, group: e.target.value } : x)) })} />
                <span className="text-xs text-slate-500">signs in as</span>
                <select value={g.role} aria-label="Role for the group" className="rounded-md border bg-transparent px-2 py-1 text-sm"
                  onChange={(e) => set({ groups: d.groups.map((x, j) => (j === i ? { ...x, role: e.target.value } : x)) })}>
                  {data.roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                </select>
                <button type="button" aria-label="Remove this group" onClick={() => set({ groups: d.groups.filter((_x, j) => j !== i) })}
                  className="rounded-md p-1 hover:bg-slate-100 dark:hover:bg-slate-800"><X className="h-4 w-4" /></button>
              </div>
            ))}
            <button type="button" className="inline-flex items-center gap-1 text-xs underline"
              onClick={() => set({ groups: [...d.groups, { group: "", role: data.roles[0]?.id ?? "" }] })}>
              <Plus className="h-3 w-3" /> Add a group
            </button>
            <p className="text-xs text-slate-500">The group decides the role on every sign-in, so moving someone between groups moves their role.</p>
          </div>
        </details>
      </Step>

      <details className="text-sm">
        <summary className="flex cursor-pointer items-center gap-1 text-xs text-slate-500"><ChevronDown className="h-3 w-3" /> Advanced</summary>
        <div className="mt-2 grid gap-3 sm:grid-cols-2">
          <label className="space-y-1 text-xs text-slate-500">
            <span>Words on the button</span>
            <input value={d.name} onChange={(e) => set({ name: e.target.value })} className={input} maxLength={60} />
          </label>
          <label className="space-y-1 text-xs text-slate-500">
            <span>Where {card.name} lists a person&rsquo;s groups (claim)</span>
            <input value={d.claim} onChange={(e) => set({ claim: e.target.value })} className={input} />
          </label>
          <p className="text-xs text-slate-500 sm:col-span-2">
            The app reads these keys as <code>{current?.names.clientId ?? `SSO_${id.toUpperCase()}_CLIENT_ID`}</code>,{" "}
            <code>{current?.names.clientSecret ?? `SSO_${id.toUpperCase()}_CLIENT_SECRET`}</code> and{" "}
            <code>{current?.names.issuer ?? `SSO_${id.toUpperCase()}_ISSUER`}</code>, kept for this app alone.
          </p>
        </div>
      </details>

      <footer className="flex flex-wrap items-center gap-3">
        <button type="button" disabled={busy} onClick={() => save.mutate()}
          className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-slate-900">
          {save.isPending ? "Saving…" : "Save"}
        </button>
        {saved && !save.isError && <span className="text-sm text-slate-600 dark:text-slate-300">{saved}</span>}
        {save.isError && <span className="text-sm text-red-700 dark:text-red-300">{errorText(save.error)}</span>}
      </footer>
    </div>
  );
}

export function SignInSection({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const openSection = useAppSettingsStore((s) => s.open);
  const { data, isLoading, error } = useQuery({
    queryKey: signInKey(projectId),
    queryFn: () => api.get<SignInSettings>(`/api/projects/${projectId}/sign-in`),
  });
  const [open, setOpen] = useState<{ card: SignInCard; entry: SignInProvider | null } | null>(null);
  const ways = useMutation({
    mutationFn: (b: { password?: boolean; magicLink?: boolean }) => api.put<Answer>(`/api/projects/${projectId}/sign-in`, b),
    onSuccess: (res) => qc.setQueryData(signInKey(projectId), res.view),
  });
  const twoStep = useMutation({
    mutationFn: (b: { role: string; level: "off" | "optional" | "required" }) =>
      api.put<Answer>(`/api/projects/${projectId}/sign-in/authenticator`, b),
    onSuccess: (res) => qc.setQueryData(signInKey(projectId), res.view),
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.delete<Answer>(`/api/projects/${projectId}/sign-in/providers/${id}`),
    onSuccess: (res) => { qc.setQueryData(signInKey(projectId), res.view); setOpen(null); },
  });
  const cardOf = useMemo(() => (provider: string): SignInCard | undefined =>
    data?.cards.find((c) => c.provider === (provider === "entra" ? "microsoft" : provider)) ?? data?.cards.find((c) => c.provider === "oidc"),
  [data]);

  if (isLoading) return <p className="text-sm text-slate-500">Reading how people sign in…</p>;
  if (error || !data) return <p className="text-sm text-red-700 dark:text-red-300">Could not read how people sign in to this app.</p>;

  return (
    <div className="space-y-5">
      <div className="space-y-2 rounded-md border p-3">
        <h4 className="text-sm font-medium">Ways in</h4>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={data.password} disabled={ways.isPending}
            onChange={(e) => ways.mutate({ password: e.target.checked })} /> Email and password
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={data.magicLink} disabled={ways.isPending}
            onChange={(e) => ways.mutate({ magicLink: e.target.checked })} /> A sign-in link sent by email
        </label>
        {ways.isError && <p className="text-sm text-red-700 dark:text-red-300">{errorText(ways.error)}</p>}
      </div>

      {data.roles.length > 0 && (
        <div className="space-y-2 rounded-md border p-3" data-sign-in-two-step="">
          <h4 className="text-sm font-medium">Two-step sign-in</h4>
          <p className="text-xs text-slate-500">
            After the password, ask for a six-digit code from an authenticator app on the person&apos;s phone. Each
            person gets backup codes when they set it up.
          </p>
          <ul className="divide-y text-sm">
            {data.roles.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
                <span>
                  {r.name}
                  {r.authenticatorSharedWith && r.authenticatorSharedWith.length > 0 && (
                    <span className="ml-2 text-xs text-slate-500">set by a rule shared with {r.authenticatorSharedWith.join(", ")}</span>
                  )}
                </span>
                <select aria-label={`Two-step sign-in for ${r.name}`} className="rounded-md border bg-transparent px-2 py-1 text-sm"
                  value={r.authenticator ?? "off"} disabled={twoStep.isPending}
                  onChange={(e) => twoStep.mutate({ role: r.id, level: e.target.value as "off" | "optional" | "required" })}>
                  <option value="off">Off</option>
                  <option value="optional">Each person chooses</option>
                  <option value="required">Required</option>
                </select>
              </li>
            ))}
          </ul>
          {twoStep.isError && <p className="text-sm text-red-700 dark:text-red-300">{errorText(twoStep.error)}</p>}
        </div>
      )}

      {data.providers.length > 0 && (
        <div className="space-y-2">
          <h4 className="text-sm font-medium">Sign in with</h4>
          <ul className="divide-y rounded-md border text-sm" data-sign-in-providers="">
            {data.providers.map((p) => (
              <li key={p.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
                <span className="flex items-center gap-2">
                  <ProviderLogo brand={p.brand} /> <b>{p.name}</b>
                  <span className={`rounded px-1.5 py-0.5 text-xs ${STATUS[p.status].tone}`}>{STATUS[p.status].label}</span>
                  {p.domains.length > 0 && <span className="text-xs text-slate-500">only {p.domains.map((x) => "@" + x).join(", ")}</span>}
                </span>
                <span className="flex gap-2">
                  <button type="button" className="rounded-md border px-2 py-1 text-xs"
                    onClick={() => { const card = cardOf(p.provider); if (card) setOpen({ card, entry: p }); }}>Edit</button>
                  <button type="button" disabled={remove.isPending} aria-label={`Remove ${p.name}`}
                    onClick={() => { if (window.confirm(`Stop offering “${p.name}” on the sign-in screen? Its keys for this app are removed too.`)) remove.mutate(p.id); }}
                    className="rounded-md border border-red-300 px-2 py-1 text-xs text-red-700 disabled:opacity-50 dark:border-red-800 dark:text-red-300">
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </span>
              </li>
            ))}
          </ul>
          {remove.isError && <p className="text-sm text-red-700 dark:text-red-300">{errorText(remove.error)}</p>}
        </div>
      )}

      {open ? (
        <ProviderFlow key={open.entry?.id ?? open.card.provider} projectId={projectId} data={data} card={open.card}
          entry={open.entry ? data.providers.find((p) => p.id === open.entry?.id) ?? open.entry : null} onClose={() => setOpen(null)} />
      ) : (
        <div className="space-y-2">
          <h4 className="text-sm font-medium">Add a way to sign in</h4>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3" data-sign-in-gallery="">
            {data.cards.map((c) => (
              <button key={c.provider} type="button" data-sign-in-card={c.provider}
                onClick={() => setOpen({ card: c, entry: ONE_EACH.includes(c.provider)
                  ? data.providers.find((p) => (p.provider === "entra" ? "microsoft" : p.provider) === c.provider) ?? null : null })}
                className="flex items-center gap-2 rounded-md border px-3 py-2.5 text-left text-sm hover:bg-slate-50 dark:hover:bg-slate-900">
                <ProviderLogo brand={c.provider} /> {c.name}
              </button>
            ))}
          </div>
        </div>
      )}

      <p className="text-xs text-slate-500">
        Changes reach the app people use when it is published: Test, then the live app.{" "}
        <button type="button" className="underline" onClick={() => openSection("publishing")}>Go to Publishing</button>
      </p>
    </div>
  );
}
