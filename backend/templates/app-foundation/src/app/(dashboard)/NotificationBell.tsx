"use client";
// The signed-in person's notifications — what workflows told them
// (`send_notification`: "A neighbour has requested to borrow your tool").
// The runtime wrote these rows from the start and nothing showed them: one
// chrome drew a bell with no handler, the others none at all. Rendered once
// beside the breadcrumb, so every shell has it.

import { apiPath } from "@/lib/api-path";
import { AnchoredPanel } from "./AnchoredPanel";
import { pushState, subscribeToPush } from "@/components/PwaRegister";
import * as React from "react";
import { Bell, Check } from "lucide-react";

type Note = { id: string; title: string; message: string; type: string; read: boolean; createdAt: string | null; link?: string | null; entityId?: string | null };

// A handoff notification is for someone who works the Handoffs inbox: clicking it opens that conversation there.
const BASE = (process.env.NEXT_PUBLIC_BASE_PATH ?? "") as string;
const opens = (n: Note): string | null => (n.type === "handoff" ? `${BASE}/handoffs${n.entityId ? `?id=${encodeURIComponent(n.entityId)}` : ""}` : null);

function ago(iso: string | null): string {
  if (!iso) return "";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short" }).format(new Date(iso));
}

export function NotificationBell() {
  const [notes, setNotes] = React.useState<Note[]>([]);
  const [open, setOpen] = React.useState(false);
  const box = React.useRef<HTMLDivElement>(null);
  const trigger = React.useRef<HTMLButtonElement>(null);
  const panel = React.useRef<HTMLDivElement>(null);

  const load = React.useCallback(async () => {
    try {
      const r = await fetch(apiPath("/api/notifications"), { cache: "no-store" });
      if (r.ok) setNotes(await r.json());
    } catch { /* offline — keep what is shown */ }
  }, []);

  React.useEffect(() => {
    void load();
    // A hidden tab does not ask: every ask is a database read, and a tab left
    // open behind others asked twice a minute all day. Seen again, it asks once.
    const t = setInterval(() => { if (document.visibilityState !== "hidden") void load(); }, 30_000);
    const onFocus = () => void load();
    const onVisible = () => { if (document.visibilityState === "visible") void load(); };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisible);
    // A workflow that just ran may have told someone something.
    window.addEventListener("forge:workflow-done", onFocus);
    return () => {
      clearInterval(t);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("forge:workflow-done", onFocus);
    };
  }, [load]);

  React.useEffect(() => {
    if (!open) return;
    // The panel is drawn outside this box (AnchoredPanel), so a press inside it is not "away".
    const close = (e: MouseEvent) => {
      const t = e.target as Node;
      if (box.current?.contains(t) || panel.current?.contains(t)) return;
      setOpen(false);
    };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [open]);

  // PUSH TO THIS DEVICE, when the application sends it: offered until the
  // device is subscribed; the browser asks the person's consent on the tap.
  const [push, setPush] = React.useState<"on" | "off" | "unavailable">("unavailable");
  const [pushSaid, setPushSaid] = React.useState<string | null>(null);
  React.useEffect(() => { void pushState().then(setPush); }, [open]);
  const turnOn = async () => {
    const out = await subscribeToPush();
    setPushSaid(out.ok ? "Notifications will reach this device." : (out.why ?? null));
    if (out.ok) setPush("on");
  };

  const unread = notes.filter((n) => !n.read).length;
  const mark = async (body: Record<string, unknown>) => {
    setNotes((cur) => cur.map((n) => (body.all || n.id === body.id ? { ...n, read: true } : n)));
    try { await fetch(apiPath("/api/notifications"), { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); } catch { /* retried on next load */ }
  };

  return (
    <div ref={box} className="relative shrink-0">
      <button type="button" ref={trigger} onClick={() => setOpen((o) => !o)}
        aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"} aria-expanded={open}
        className="relative grid h-9 w-9 place-items-center rounded-full border border-border bg-card text-foreground transition-colors hover:bg-muted">
        <Bell className="h-4 w-4" />
        {unread > 0 && (
          <span className="absolute -right-1 -top-1 grid h-5 min-w-5 place-items-center rounded-full bg-accent px-1 text-[11px] font-semibold text-accent-foreground">
            {unread > 9 ? "9+" : unread}
          </span>
        )}
      </button>
      {open && (
        <AnchoredPanel anchor={trigger} panelRef={panel} width={352} role="dialog" aria-label="Notifications"
          className="rounded-xl border border-border bg-popover text-popover-foreground shadow-xl">
          <div className="flex items-center justify-between border-b border-border px-4 py-3">
            <p className="text-sm font-semibold">Notifications</p>
            {unread > 0 && (
              <button type="button" onClick={() => void mark({ all: true })}
                className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline">
                <Check className="h-3.5 w-3.5" /> Mark all read
              </button>
            )}
          </div>
          {push === "off" && (
            <div className="border-b border-border px-4 py-2">
              <button type="button" data-push-subscribe onClick={() => void turnOn()}
                className="text-xs font-medium text-primary hover:underline">Turn on notifications on this device</button>
              {pushSaid && <p className="mt-1 text-xs text-muted-foreground">{pushSaid}</p>}
            </div>
          )}
          <ul className="max-h-96 overflow-y-auto">
            {notes.length === 0 && (
              <li className="px-4 py-8 text-center text-sm text-muted-foreground">Nothing yet — you'll see updates here.</li>
            )}
            {notes.map((n) => (
              <li key={n.id}>
                <button type="button" onClick={() => {
                    if (!n.read) void mark({ id: n.id });
                    // A notification opens what it is about, where it lives.
                    if (n.link && n.link.startsWith("/")) { setOpen(false); window.location.assign(n.link); return; }
                    const to = opens(n);
                    if (to) window.location.href = to;
                    else if (n.type === "handoff_reply") { setOpen(false); window.dispatchEvent(new Event("forge:open-agent-chat")); }
                  }}
                  className={"flex w-full gap-3 px-4 py-3 text-left transition-colors hover:bg-muted " + (n.read ? "" : "bg-accent-subtle/60")}>
                  <span aria-hidden="true" className={"mt-1.5 h-2 w-2 shrink-0 rounded-full " + (n.read ? "bg-transparent" : "bg-accent")} />
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm font-medium">{n.title}</span>
                    {n.message && <span className="mt-0.5 block text-sm text-muted-foreground">{n.message}</span>}
                    <span className="mt-1 block text-xs text-muted-foreground">{ago(n.createdAt)}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {notes.some((n) => n.type === "handoff") && (
            <a href={`${BASE}/handoffs`} className="block border-t border-border px-4 py-2.5 text-center text-sm font-medium text-primary hover:bg-muted">
              Open Handoffs
            </a>
          )}
        </AnchoredPanel>
      )}
    </div>
  );
}
