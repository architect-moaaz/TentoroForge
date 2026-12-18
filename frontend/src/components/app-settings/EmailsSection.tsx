"use client";

/**
 * Emails: how the app's emails look, without code.
 *
 * Each kind of email the app sends (an invitation, a sign-in code, the emails
 * its workflows send…) is a stack of blocks laid out on one shared theme. The
 * words of an email still come from where it is sent — a workflow's email step,
 * or the platform's own message — and fill the "Message" block. Blocks are
 * dragged in from the palette and dragged to reorder; the theme can be copied
 * from the app's brand, a preset, or another app. The preview is drawn by the
 * very renderer the app sends with (`@/lib/email-design/render`, kept the same
 * byte for byte by a test), so what is seen here is what is sent.
 *
 * Smith changes the same design ("design_email"); both save one Blueprint field.
 */
import { useEffect, useMemo, useState, type DragEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDown, ArrowUp, Copy, GripVertical, Mail, Monitor, Plus, RotateCcw, Send, Smartphone, Trash2,
} from "lucide-react";

import { api } from "@/lib/api";
import {
  DEFAULT_THEME, defaultBlocks, renderEmail, templateFor,
  type EmailBlock, type EmailBlockType, type EmailDesign, type EmailTemplate, type EmailTheme,
} from "@/lib/email-design/render";

type Kind = { key: string; group: string; name: string; about: string; vars: string[] };
type Step = { workflowId: string; workflow: string; step: string; stepName: string; subject: string; template: string };
export type EmailsView = {
  designed: boolean;
  design: EmailDesign;
  kinds: Kind[];
  steps: Step[];
  presets: Record<string, Partial<EmailTheme>>;
  brandTheme: Partial<EmailTheme>;
  ownLayout: boolean;
  app: { name: string; logo: string };
};

export const emailsKey = (projectId: string) => ["app-emails", projectId];

const BLOCKS: { type: EmailBlockType; label: string; make: () => Omit<EmailBlock, "id"> }[] = [
  { type: "heading", label: "Heading", make: () => ({ type: "heading", text: "{{subject}}" }) },
  { type: "content", label: "Message", make: () => ({ type: "content" }) },
  { type: "text", label: "Text", make: () => ({ type: "text", text: "Write something here." }) },
  { type: "button", label: "Button", make: () => ({ type: "button", text: "Open it", href: "{{link}}" }) },
  { type: "code", label: "Code box", make: () => ({ type: "code", text: "{{code}}" }) },
  { type: "image", label: "Image", make: () => ({ type: "image", src: "", alt: "", width: 560 }) },
  { type: "note", label: "Small print", make: () => ({ type: "note", text: "You are receiving this because…" }) },
  { type: "divider", label: "Line", make: () => ({ type: "divider" }) },
  { type: "spacer", label: "Space", make: () => ({ type: "spacer", size: "medium" }) },
];
const LABEL: Record<string, string> = Object.fromEntries(BLOCKS.map((b) => [b.type, b.label]));

const FONTS: [string, string][] = [
  ["Arial, Helvetica, sans-serif", "Arial"],
  ["'Helvetica Neue', Helvetica, Arial, sans-serif", "Helvetica"],
  ["Verdana, Geneva, sans-serif", "Verdana"],
  ["'Trebuchet MS', Tahoma, sans-serif", "Trebuchet"],
  ["Georgia, 'Times New Roman', serif", "Georgia"],
  ["'Times New Roman', Times, serif", "Times"],
  ["'Courier New', Courier, monospace", "Courier"],
];

const COLOURS: [keyof EmailTheme, string][] = [
  ["brandColor", "Brand"], ["onBrandColor", "On brand"], ["backgroundColor", "Background"],
  ["panelColor", "Card"], ["textColor", "Text"], ["mutedColor", "Muted text"],
];

/** Sample words for the preview, so every kind shows something real-looking. */
function sampleVars(kind: Kind | undefined, step: Step | undefined, app: EmailsView["app"]) {
  const key = kind?.key ?? "workflow";
  const words: Record<string, string> = {
    sign_in_code: "Use this code to sign in.", password_reset: "Use this code to choose a new password.",
    two_step_code: "Use this code to finish signing in.", verify_email: "Use this code to confirm your email address.",
    magic_link: "Use the button below to sign in.", invite: "You have been invited. Choose your password to get started.",
    new_device: "Someone signed in to your account from a new device.", sign_in_paused: "Signing in has been paused after too many tries.",
    notification: "There is something new for you to look at.",
  };
  return {
    subject: step?.subject || kind?.name || "A message from " + (app.name || "the app"),
    content: words[key] ?? "These are the words your workflow's email step sends. They appear wherever the Message block is.",
    code: "482 913", link: "https://example.com/link",
    appName: app.name, appLogo: app.logo, recipientEmail: "someone@example.com", recipientName: "Sam",
  };
}

function newId(blocks: EmailBlock[], type: string): string {
  let n = 1;
  const taken = new Set(blocks.map((b) => b.id));
  while (taken.has(`${type}${n}`)) n++;
  return `${type}${n}`;
}

function slug(name: string): string {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40) || "design";
}

export function EmailsSection({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: emailsKey(projectId),
    queryFn: () => api.get<EmailsView>(`/api/projects/${projectId}/emails`),
  });
  const apps = useQuery({
    queryKey: ["app-emails-apps", projectId],
    queryFn: () => api.get<{ apps: { id: string; name: string }[] }>(`/api/projects/${projectId}/emails/apps`),
  });

  const [design, setDesign] = useState<EmailDesign | null>(null);
  const [dirty, setDirty] = useState(false);
  const [kindKey, setKindKey] = useState("workflow");
  const [selected, setSelected] = useState<string | null>(null);
  const [tab, setTab] = useState<"layout" | "theme">("layout");
  const [width, setWidth] = useState<"desktop" | "phone">("desktop");
  const [dragging, setDragging] = useState<string | null>(null);
  const [note, setNote] = useState("");

  useEffect(() => { if (data && !dirty) setDesign(data.design); }, [data, dirty]);

  const save = useMutation({
    mutationFn: (d: EmailDesign | null) => api.put<EmailsView>(`/api/projects/${projectId}/emails`, { design: d }),
    onSuccess: (v) => { qc.setQueryData(emailsKey(projectId), v); setDesign(v.design); setDirty(false); setNote("Saved. The app sends with this design from its next publish."); },
    onError: (e: Error) => setNote(e.message),
  });
  const chooseStep = useMutation({
    mutationFn: (b: { workflowId: string; step: string; template: string }) => api.put<EmailsView>(`/api/projects/${projectId}/emails/steps`, b),
    onSuccess: (v) => qc.setQueryData(emailsKey(projectId), { ...v, design: design ?? v.design }),
    onError: (e: Error) => setNote(e.message),
  });
  const preview = useMutation({
    mutationFn: (b: { subject: string; html: string }) => api.post<{ sentTo: string }>(`/api/projects/${projectId}/emails/preview`, b),
    onSuccess: (r) => setNote(`A preview was sent to ${r.sentTo}.`),
    onError: (e: Error) => setNote(e.message),
  });

  const d = design ?? data?.design ?? {};
  const customs = (d.templates ?? []).filter((t) => t.key.startsWith("custom_"));
  const kinds: Kind[] = useMemo(() => [
    ...(data?.kinds ?? []),
    ...customs.map((t) => ({ key: t.key, group: "Designs for chosen steps", name: t.name || t.key, about: "Used by the workflow email steps that choose it.", vars: [] })),
  ], [data?.kinds, d.templates]); // eslint-disable-line react-hooks/exhaustive-deps
  const kind = kinds.find((k) => k.key === kindKey) ?? kinds[0];
  const own = (d.templates ?? []).find((t) => t.key === kind?.key);
  const shown: EmailTemplate | null = own ?? (kind ? templateFor(d, kind.key) : null);
  const blocks = own?.blocks ?? shown?.blocks ?? [];
  const block = blocks.find((b) => b.id === selected);
  const step = data?.steps.find((s) => (kind?.key === "workflow" ? s.template === "workflow" : s.template === kind?.key));

  const rendered = useMemo(() => {
    if (!data || !kind) return null;
    const t = shown ?? { key: kind.key, blocks: defaultBlocks(kind.key) };
    try { return renderEmail(d, t, sampleVars(kind, step, data.app)); } catch { return null; }
  }, [d, shown, kind, step, data]);

  if (isLoading || !design && !data) return <p className="text-sm text-slate-500">Reading the app&rsquo;s emails…</p>;
  if (error || !data) return <p className="text-sm text-red-700 dark:text-red-300">Could not read the app&rsquo;s emails.</p>;

  const change = (next: EmailDesign) => { setDesign(next); setDirty(true); setNote(""); };
  const setTheme = (patch: Partial<EmailTheme>) => change({ ...d, theme: { ...(d.theme ?? {}), ...patch } });
  const setTemplate = (t: EmailTemplate) => {
    const others = (d.templates ?? []).filter((x) => x.key !== t.key);
    change({ ...d, templates: [...others, t] });
  };
  const ownTemplate = (): EmailTemplate => own ?? { key: kind.key, name: kind.name, on: true, blocks: (shown?.blocks ?? defaultBlocks(kind.key)).map((b) => ({ ...b })) };
  const setBlocks = (next: EmailBlock[]) => setTemplate({ ...ownTemplate(), blocks: next });
  const insertAt = (type: EmailBlockType, at: number) => {
    const spec = BLOCKS.find((b) => b.type === type)!;
    const id = newId(blocks, type);
    const next = [...blocks];
    next.splice(at, 0, { id, ...spec.make() } as EmailBlock);
    setBlocks(next); setSelected(id);
  };
  const move = (from: number, to: number) => {
    if (to < 0 || to >= blocks.length || from === to) return;
    const next = [...blocks];
    const [b] = next.splice(from, 1);
    next.splice(to, 0, b);
    setBlocks(next);
  };
  const patchBlock = (id: string, patch: Partial<EmailBlock>) => setBlocks(blocks.map((b) => (b.id === id ? { ...b, ...patch } : b)));

  // Drag and drop: palette items carry "new:<type>", canvas rows "row:<index>".
  const onDragStart = (e: DragEvent, what: string) => { e.dataTransfer.setData("text/plain", what); e.dataTransfer.effectAllowed = "move"; setDragging(what); };
  const onDrop = (e: DragEvent, at: number) => {
    e.preventDefault();
    const what = e.dataTransfer.getData("text/plain") || dragging || "";
    setDragging(null);
    if (what.startsWith("new:")) insertAt(what.slice(4) as EmailBlockType, at);
    else if (what.startsWith("row:")) { const from = Number(what.slice(4)); move(from, from < at ? at - 1 : at); }
  };

  const status = (k: Kind) => {
    const t = (d.templates ?? []).find((x) => x.key === k.key);
    if (t) return t.on === false ? "Sent as before" : "Designed";
    return d.themeAll === false ? "Sent as before" : "Theme";
  };
  const copyTheme = async (from: string) => {
    if (from === "brand") return setTheme(data.brandTheme);
    if (from.startsWith("preset:")) return setTheme(data.presets[from.slice(7)] ?? {});
    if (from.startsWith("app:")) {
      try {
        const r = await api.get<{ name: string; theme: Partial<EmailTheme> }>(`/api/projects/${projectId}/emails/theme-from/${from.slice(4)}`);
        setTheme({ ...r.theme }); setNote(`Copied the theme of ${r.name}. Save to keep it.`);
      } catch (e) { setNote((e as Error).message); }
    }
  };
  const addCustom = () => {
    const name = window.prompt("Name the new design (for example: Order updates)")?.trim();
    if (!name) return;
    const key = `custom_${slug(name)}`;
    if ((d.templates ?? []).some((t) => t.key === key)) { setKindKey(key); return; }
    change({ ...d, templates: [...(d.templates ?? []), { key, name, on: true, blocks: defaultBlocks("workflow") }] });
    setKindKey(key);
  };
  const theme: EmailTheme = { ...DEFAULT_THEME, ...(d.theme ?? {}) } as EmailTheme;
  const groups = Array.from(new Set(kinds.map((k) => k.group)));
  const input = "w-full rounded-md border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900";

  return (
    <div className="space-y-4" data-emails-designer="">
      {data.ownLayout && (
        <p className="rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200">
          This app lays its emails out in its own code. A kind you design here is sent with your design instead; the
          others keep the app&rsquo;s own layout.
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={d.themeAll !== false} onChange={(e) => change({ ...d, themeAll: e.target.checked })} />
          Lay out every email with the theme, even the ones not designed one by one
        </label>
        <div className="ml-auto flex gap-2">
          {dirty && (
            <button type="button" className="flex items-center gap-1 rounded-md border px-3 py-1.5 text-sm" onClick={() => { setDirty(false); setDesign(data.design); }}>
              <RotateCcw className="h-4 w-4" /> Discard
            </button>
          )}
          <button type="button" disabled={!dirty || save.isPending} className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-40 dark:bg-white dark:text-slate-900"
            onClick={() => save.mutate(d)}>{save.isPending ? "Saving…" : data.designed ? "Save" : "Save and use this design"}</button>
        </div>
      </div>
      {note && <p className="text-sm text-slate-600 dark:text-slate-300" role="status">{note}</p>}

      <div className="grid gap-4 lg:grid-cols-[13rem_minmax(0,1fr)_minmax(0,1.1fr)]">
        {/* The kinds of email */}
        <nav aria-label="Kinds of email" className="space-y-3">
          {groups.map((g) => (
            <div key={g}>
              <h4 className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">{g}</h4>
              {kinds.filter((k) => k.group === g).map((k) => (
                <button key={k.key} type="button" onClick={() => { setKindKey(k.key); setSelected(null); }} aria-current={k.key === kind?.key ? "true" : undefined}
                  className={`mb-0.5 flex w-full items-center justify-between rounded-md px-2 py-1 text-left text-sm ${k.key === kind?.key ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900" : "hover:bg-slate-100 dark:hover:bg-slate-800"}`}>
                  <span className="truncate">{k.name}</span>
                  <span className="ml-2 shrink-0 text-[10px] opacity-70">{status(k)}</span>
                </button>
              ))}
            </div>
          ))}
          <button type="button" onClick={addCustom} className="flex items-center gap-1 text-sm text-blue-700 dark:text-blue-300">
            <Plus className="h-4 w-4" /> New design for chosen steps
          </button>
        </nav>

        {/* Layout / theme */}
        <div className="min-w-0 space-y-3">
          <div role="tablist" className="flex gap-1">
            {(["layout", "theme"] as const).map((t) => (
              <button key={t} role="tab" aria-selected={tab === t} type="button" onClick={() => setTab(t)}
                className={`rounded-md px-3 py-1 text-sm ${tab === t ? "bg-slate-200 dark:bg-slate-700" : "text-slate-500"}`}>
                {t === "layout" ? "Layout" : "Theme"}
              </button>
            ))}
          </div>

          {tab === "layout" && kind && (
            <>
              <p className="text-xs text-slate-500">{kind.about}</p>
              <div className="flex flex-wrap gap-1" aria-label="Blocks to add">
                {BLOCKS.map((b) => (
                  <button key={b.type} type="button" draggable onDragStart={(e) => onDragStart(e, `new:${b.type}`)} onDragEnd={() => setDragging(null)}
                    onClick={() => insertAt(b.type, blocks.length)} title="Drag into the email, or click to add at the end"
                    className="flex cursor-grab items-center gap-1 rounded-md border border-dashed border-slate-300 px-2 py-1 text-xs dark:border-slate-600">
                    <Plus className="h-3 w-3" /> {b.label}
                  </button>
                ))}
              </div>
              <ol className="space-y-1 rounded-md border border-slate-200 p-2 dark:border-slate-800" aria-label="The email, top to bottom"
                onDragOver={(e) => e.preventDefault()} onDrop={(e) => onDrop(e, blocks.length)}>
                {blocks.map((b, i) => (
                  <li key={b.id} draggable onDragStart={(e) => onDragStart(e, `row:${i}`)} onDragEnd={() => setDragging(null)}
                    onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.stopPropagation(); onDrop(e, i); }}
                    onClick={() => setSelected(b.id)}
                    className={`flex items-center gap-2 rounded-md border px-2 py-1.5 text-sm ${b.id === selected ? "border-blue-500 bg-blue-50 dark:bg-blue-950" : "border-slate-200 dark:border-slate-700"}`}>
                    <GripVertical className="h-4 w-4 shrink-0 cursor-grab text-slate-400" aria-hidden />
                    <span className="w-20 shrink-0 text-xs font-medium">{LABEL[b.type] ?? b.type}</span>
                    <span className="min-w-0 flex-1 truncate text-xs text-slate-500">
                      {b.type === "content" ? "The words the email is sent with" : b.text || b.src || ""}
                    </span>
                    <button type="button" aria-label="Move up" onClick={(e) => { e.stopPropagation(); move(i, i - 1); }}><ArrowUp className="h-3.5 w-3.5" /></button>
                    <button type="button" aria-label="Move down" onClick={(e) => { e.stopPropagation(); move(i, i + 1); }}><ArrowDown className="h-3.5 w-3.5" /></button>
                    <button type="button" aria-label="Remove" onClick={(e) => { e.stopPropagation(); setBlocks(blocks.filter((x) => x.id !== b.id)); }}><Trash2 className="h-3.5 w-3.5" /></button>
                  </li>
                ))}
                {!blocks.length && <li className="p-3 text-center text-xs text-slate-500">Drag blocks here.</li>}
              </ol>
              {!blocks.some((b) => b.type === "content") && (
                <p className="text-xs text-amber-700 dark:text-amber-300">This layout has no Message block, so the words the email is sent with are not shown.</p>
              )}

              {block && (
                <fieldset className="space-y-2 rounded-md border border-slate-200 p-3 dark:border-slate-800">
                  <legend className="px-1 text-xs font-medium">{LABEL[block.type]}</legend>
                  {["heading", "text", "button", "code", "note"].includes(block.type) && (
                    <label className="block text-xs">Words
                      <textarea className={input} rows={block.type === "text" ? 4 : 2} value={block.text ?? ""} onChange={(e) => patchBlock(block.id, { text: e.target.value })} />
                    </label>
                  )}
                  {(block.type === "button" || block.type === "image") && (
                    <label className="block text-xs">Opens
                      <input className={input} value={block.href ?? ""} placeholder="{{link}} or https://…" onChange={(e) => patchBlock(block.id, { href: e.target.value })} />
                    </label>
                  )}
                  {block.type === "image" && (
                    <>
                      <label className="block text-xs">Picture address
                        <input className={input} value={block.src ?? ""} placeholder="https://… or {{app.logo}}" onChange={(e) => patchBlock(block.id, { src: e.target.value })} />
                      </label>
                      <label className="block text-xs">Described as
                        <input className={input} value={block.alt ?? ""} onChange={(e) => patchBlock(block.id, { alt: e.target.value })} />
                      </label>
                      <label className="block text-xs">Width ({block.width ?? 560}px)
                        <input type="range" min={16} max={600} value={block.width ?? 560} onChange={(e) => patchBlock(block.id, { width: Number(e.target.value) })} className="w-full" />
                      </label>
                    </>
                  )}
                  {["heading", "text", "button", "image", "note", "code"].includes(block.type) && (
                    <label className="block text-xs">Alignment
                      <select className={input} value={block.align ?? ""} onChange={(e) => patchBlock(block.id, { align: (e.target.value || undefined) as EmailBlock["align"] })}>
                        <option value="">As the design</option><option value="left">Left</option><option value="center">Centre</option><option value="right">Right</option>
                      </select>
                    </label>
                  )}
                  {(block.type === "heading" || block.type === "spacer") && (
                    <label className="block text-xs">Size
                      <select className={input} value={block.size ?? "medium"} onChange={(e) => patchBlock(block.id, { size: e.target.value as EmailBlock["size"] })}>
                        <option value="small">Small</option><option value="medium">Medium</option><option value="large">Large</option>
                      </select>
                    </label>
                  )}
                  <p className="text-[11px] text-slate-500">
                    Words may name {"{{subject}}"}, {"{{app.name}}"}, {"{{recipient.name}}"}, {"{{year}}"}
                    {kind.vars.includes("code") || ["sign_in_code", "password_reset", "two_step_code", "verify_email"].includes(kind.key) ? ", {{code}}" : ""}
                    {kind.vars.includes("link") || ["magic_link", "invite", "notification"].includes(kind.key) ? ", {{link}}" : ""}.
                  </p>
                </fieldset>
              )}

              <fieldset className="space-y-2 rounded-md border border-slate-200 p-3 dark:border-slate-800">
                <legend className="px-1 text-xs font-medium">This email</legend>
                {kind.key.startsWith("custom_") && (
                  <label className="block text-xs">Name
                    <input className={input} value={own?.name ?? ""} onChange={(e) => setTemplate({ ...ownTemplate(), name: e.target.value })} />
                  </label>
                )}
                <label className="block text-xs">Subject (empty: the subject it is sent with)
                  <input className={input} value={own?.subject ?? ""} placeholder="{{subject}}" onChange={(e) => setTemplate({ ...ownTemplate(), subject: e.target.value })} />
                </label>
                <label className="block text-xs">Preview line in the inbox
                  <input className={input} value={own?.preheader ?? ""} onChange={(e) => setTemplate({ ...ownTemplate(), preheader: e.target.value })} />
                </label>
                {own && (
                  <div className="flex flex-wrap gap-3 text-xs">
                    <label className="flex items-center gap-1">
                      <input type="checkbox" checked={own.on !== false} onChange={(e) => setTemplate({ ...own, on: e.target.checked })} /> Use this design
                    </label>
                    <button type="button" className="text-red-700 dark:text-red-300" onClick={() => {
                      change({ ...d, templates: (d.templates ?? []).filter((t) => t.key !== own.key) });
                      if (own.key.startsWith("custom_")) setKindKey("workflow");
                    }}>{own.key.startsWith("custom_") ? "Delete this design" : "Back to the theme's default layout"}</button>
                  </div>
                )}
              </fieldset>

              {(kind.key === "workflow" || kind.key.startsWith("custom_")) && data.steps.length > 0 && (
                <fieldset className="space-y-1 rounded-md border border-slate-200 p-3 dark:border-slate-800">
                  <legend className="px-1 text-xs font-medium">Workflow email steps</legend>
                  <p className="text-[11px] text-slate-500">The words come from each step; choose the design each one is laid out in.</p>
                  {data.steps.map((s) => (
                    <label key={`${s.workflowId}/${s.step}`} className="flex items-center gap-2 text-xs">
                      <span className="min-w-0 flex-1 truncate">{s.workflow} › {s.stepName}</span>
                      <select className="rounded-md border px-1 py-0.5 text-xs dark:bg-slate-900" value={s.template} disabled={chooseStep.isPending}
                        onChange={(e) => {
                          const t = e.target.value;
                          if (t !== "workflow" && !(data.design.templates ?? []).some((x) => x.key === t)) {
                            setNote("Save the new design first, then choose it for a step."); return;
                          }
                          chooseStep.mutate({ workflowId: s.workflowId, step: s.step, template: t });
                        }}>
                        <option value="workflow">Workflow emails</option>
                        {customs.map((t) => <option key={t.key} value={t.key}>{t.name || t.key}</option>)}
                      </select>
                    </label>
                  ))}
                </fieldset>
              )}
            </>
          )}

          {tab === "theme" && (
            <div className="space-y-3">
              <label className="block text-xs">Copy the theme from
                <select className={input} value="" onChange={(e) => { void copyTheme(e.target.value); }}>
                  <option value="">Choose…</option>
                  <option value="brand">This app&rsquo;s brand</option>
                  {Object.keys(data.presets).map((p) => <option key={p} value={`preset:${p}`}>Style: {p}</option>)}
                  {(apps.data?.apps ?? []).map((a) => <option key={a.id} value={`app:${a.id}`}>Another app: {a.name}</option>)}
                </select>
              </label>
              <div className="grid grid-cols-2 gap-2">
                {COLOURS.map(([k, label]) => (
                  <label key={k} className="flex items-center gap-2 text-xs">
                    <input type="color" value={/^#[0-9a-f]{6}$/i.test(String(theme[k])) ? String(theme[k]) : "#000000"} onChange={(e) => setTheme({ [k]: e.target.value } as Partial<EmailTheme>)} />
                    <span className="flex-1">{label}</span>
                    <input className="w-20 rounded border px-1 py-0.5 font-mono text-[11px] dark:bg-slate-900" value={String(theme[k])} onChange={(e) => setTheme({ [k]: e.target.value } as Partial<EmailTheme>)} />
                  </label>
                ))}
              </div>
              <label className="block text-xs">Font
                <select className={input} value={theme.font} onChange={(e) => setTheme({ font: e.target.value })}>
                  {FONTS.some(([f]) => f === theme.font) ? null : <option value={theme.font}>{theme.font}</option>}
                  {FONTS.map(([f, n]) => <option key={f} value={f}>{n}</option>)}
                </select>
              </label>
              <label className="block text-xs">Corners ({theme.radius}px)
                <input type="range" min={0} max={24} value={theme.radius} onChange={(e) => setTheme({ radius: Number(e.target.value) })} className="w-full" />
              </label>
              <div className="grid grid-cols-2 gap-2">
                <label className="block text-xs">Header
                  <select className={input} value={theme.header} onChange={(e) => setTheme({ header: e.target.value as EmailTheme["header"] })}>
                    <option value="band">A band in the brand colour</option><option value="plain">Logo on the card</option><option value="none">None</option>
                  </select>
                </label>
                <label className="block text-xs">Buttons
                  <select className={input} value={theme.buttonStyle} onChange={(e) => setTheme({ buttonStyle: e.target.value as EmailTheme["buttonStyle"] })}>
                    <option value="filled">Filled</option><option value="outline">Outline</option>
                  </select>
                </label>
              </div>
              <label className="block text-xs">Logo (empty: the app name)
                <input className={input} value={theme.logo} placeholder="{{app.logo}} or https://…" onChange={(e) => setTheme({ logo: e.target.value })} />
              </label>
              <label className="block text-xs">Footer
                <textarea className={input} rows={2} value={theme.footer} onChange={(e) => setTheme({ footer: e.target.value })} />
              </label>
            </div>
          )}
        </div>

        {/* The preview: the very renderer the app sends with */}
        <div className="min-w-0 space-y-2">
          <div className="flex items-center gap-2">
            <Mail className="h-4 w-4 text-slate-500" />
            <span className="min-w-0 flex-1 truncate text-sm font-medium" title={rendered?.subject}>{rendered?.subject ?? ""}</span>
            <button type="button" aria-label="Desktop width" aria-pressed={width === "desktop"} onClick={() => setWidth("desktop")}><Monitor className="h-4 w-4" /></button>
            <button type="button" aria-label="Phone width" aria-pressed={width === "phone"} onClick={() => setWidth("phone")}><Smartphone className="h-4 w-4" /></button>
          </div>
          {shown === null && (
            <p className="text-xs text-slate-500">This kind is sent as before (not with the designer). The preview shows how it would look.</p>
          )}
          <div className="flex justify-center rounded-md border border-slate-200 bg-slate-50 p-2 dark:border-slate-800 dark:bg-slate-900">
            <iframe title="Email preview" sandbox="" srcDoc={rendered?.html ?? ""} className="h-[560px] rounded bg-white"
              style={{ width: width === "phone" ? 375 : "100%" }} />
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={!rendered || preview.isPending} className="flex items-center gap-1 rounded-md border px-3 py-1.5 text-sm disabled:opacity-40"
              onClick={() => rendered && preview.mutate({ subject: rendered.subject, html: rendered.html })}>
              <Send className="h-4 w-4" /> {preview.isPending ? "Sending…" : "Email me this preview"}
            </button>
            <button type="button" className="flex items-center gap-1 rounded-md border px-3 py-1.5 text-sm"
              onClick={() => { void navigator.clipboard?.writeText(JSON.stringify(d.theme ?? {}, null, 2)); setNote("The theme was copied. Paste it into another app's Emails → Theme → Paste."); }}>
              <Copy className="h-4 w-4" /> Copy theme
            </button>
            <button type="button" className="flex items-center gap-1 rounded-md border px-3 py-1.5 text-sm"
              onClick={async () => {
                try {
                  const t = JSON.parse((await navigator.clipboard.readText()) || "{}");
                  if (t && typeof t === "object" && !Array.isArray(t)) { setTheme(t); setNote("Theme pasted. Save to keep it."); }
                } catch { setNote("The clipboard does not hold a copied theme."); }
              }}>
              Paste theme
            </button>
            {data.designed && (
              <button type="button" className="ml-auto text-sm text-red-700 dark:text-red-300" disabled={save.isPending}
                onClick={() => { if (window.confirm("Send every email as it was before the designer?")) save.mutate(null); }}>
                Turn the designer off
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
