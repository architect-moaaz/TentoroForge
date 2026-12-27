"use client";
// Data Studio's small kit: the page frame, buttons, panels, notices, dialogs and
// empty states every Studio screen is built from, on the ds-* palette in
// globals.css. One place decides how Studio looks; the screens decide what it says.

import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Loader2, MoreHorizontal, X } from "lucide-react";
import { StudioHeader } from "@/components/data-studio/StudioHeader";

// ── the frame ─────────────────────────────────────────────────────────────

export function StudioPage({ orgId, children, wide = false }: { orgId: string; children: ReactNode; wide?: boolean }) {
  return (
    <div className="flex min-h-full flex-col bg-ds-wash text-ds-ink">
      <StudioHeader orgId={orgId} />
      <main className={wide ? "w-full flex-1 space-y-6 px-5 py-8 lg:px-10" : "mx-auto w-full max-w-5xl flex-1 space-y-8 px-5 py-10 lg:px-8"}>
        {children}
      </main>
    </div>
  );
}

export function PageHead({ title, lead, actions, children }: {
  title: ReactNode; lead?: ReactNode; actions?: ReactNode; children?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-4">
      <div className="min-w-0 max-w-2xl space-y-2">
        {typeof title === "string" ? <h1 className="text-[28px] font-semibold leading-tight tracking-[-0.015em] text-ds-ink">{title}</h1> : title}
        {lead && <p className="text-[15px] leading-relaxed text-ds-ink-2">{lead}</p>}
        {children}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

// ── buttons and fields ────────────────────────────────────────────────────

type Kind = "primary" | "secondary" | "quiet" | "danger";
const KIND: Record<Kind, string> = {
  primary: "bg-ds-act text-white hover:bg-ds-act-strong dark:text-ds-wash",
  secondary: "border border-ds-line bg-ds-paper text-ds-ink hover:border-ds-ink-3",
  quiet: "text-ds-act hover:bg-ds-act-soft",
  danger: "text-ds-bad hover:bg-ds-bad-soft",
};

/** A button's classes, so a Link can look like one too. */
export function btn(kind: Kind = "secondary", size: "md" | "sm" = "md"): string {
  const s = size === "sm" ? "h-8 gap-1.5 rounded-lg px-3 text-[13px]" : "h-10 gap-2 rounded-[10px] px-4 text-sm";
  return `inline-flex shrink-0 items-center justify-center font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ds-act focus-visible:ring-offset-2 focus-visible:ring-offset-ds-wash disabled:pointer-events-none disabled:opacity-50 ${s} ${KIND[kind]}`;
}

export function Busy({ on, children }: { on: boolean; children?: ReactNode }) {
  return on ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <>{children}</>;
}

export const field =
  "w-full rounded-[10px] border border-ds-line bg-ds-paper px-3 py-2 text-sm text-ds-ink placeholder:text-ds-ink-3 focus:border-ds-act focus:outline-none focus:ring-2 focus:ring-ds-act/20 disabled:opacity-60";

export const pick =
  "rounded-lg border border-ds-line bg-ds-paper px-2.5 py-1.5 text-sm text-ds-ink focus:border-ds-act focus:outline-none focus:ring-2 focus:ring-ds-act/20";

export function Label({ text, hint, children, className = "" }: { text: string; hint?: string; children: ReactNode; className?: string }) {
  return (
    <label className={`block space-y-1.5 ${className}`}>
      <span className="block text-[13px] font-medium text-ds-ink-2">{text}</span>
      {children}
      {hint && <span className="block text-xs text-ds-ink-3">{hint}</span>}
    </label>
  );
}

// ── surfaces ──────────────────────────────────────────────────────────────

export function Panel({ title, aside, children, className = "", tight = false }: {
  title?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string; tight?: boolean;
}) {
  return (
    <section className={`rounded-2xl border border-ds-line bg-ds-paper ${tight ? "p-4" : "p-6"} ${className}`}>
      {(title || aside) && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          {typeof title === "string" ? <h2 className="text-base font-semibold text-ds-ink">{title}</h2> : title}
          {aside}
        </div>
      )}
      {children}
    </section>
  );
}

type Tone = "info" | "good" | "warn" | "bad";
const TONE: Record<Tone, string> = {
  info: "bg-ds-act-soft text-ds-ink",
  good: "bg-ds-good-soft text-ds-good",
  warn: "bg-ds-warn-soft text-ds-warn",
  bad: "bg-ds-bad-soft text-ds-bad",
};

export function Notice({ tone = "info", children, action }: { tone?: Tone; children: ReactNode; action?: ReactNode }) {
  return (
    <div role={tone === "bad" ? "alert" : "status"} className={`flex flex-wrap items-center justify-between gap-3 rounded-xl px-4 py-3 text-sm leading-relaxed ${TONE[tone]}`}>
      <div className="min-w-0">{children}</div>
      {action}
    </div>
  );
}

export function Badge({ tone = "plain", children, title }: { tone?: Tone | "plain"; children: ReactNode; title?: string }) {
  const t = tone === "plain" ? "bg-ds-wash text-ds-ink-2 ring-1 ring-inset ring-ds-line" : TONE[tone];
  return <span title={title} className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ${t}`}>{children}</span>;
}

/** Facts about something, set apart by space and a hairline rather than dots. */
export function Facts({ items }: { items: (ReactNode | null | false | undefined)[] }) {
  const shown = items.filter(Boolean);
  return (
    <span className="inline-flex flex-wrap items-center gap-y-1 text-[13px] text-ds-ink-2">
      {shown.map((it, i) => (
        <span key={i} className={i ? "ml-3 border-l border-ds-line pl-3" : ""}>{it}</span>
      ))}
    </span>
  );
}

export function Empty({ icon, title, body, children }: { icon: ReactNode; title: string; body?: ReactNode; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-start gap-4 rounded-2xl border border-dashed border-ds-line bg-ds-paper/60 px-6 py-8 sm:flex-row sm:items-center sm:gap-6">
      <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-ds-act-soft text-ds-act">{icon}</div>
      <div className="min-w-0 flex-1 space-y-1">
        <p className="text-base font-semibold text-ds-ink">{title}</p>
        {body && <p className="text-sm leading-relaxed text-ds-ink-2">{body}</p>}
      </div>
      {children && <div className="flex flex-wrap gap-2">{children}</div>}
    </div>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 py-6 text-sm text-ds-ink-2" role="status">
      <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />{label}…
    </div>
  );
}

// ── a dialog ──────────────────────────────────────────────────────────────

export function Dialog({ title, onClose, children, width = "max-w-lg", footer }: {
  title: ReactNode; onClose: () => void; children: ReactNode; width?: string; footer?: ReactNode;
}) {
  const box = useRef<HTMLElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {   // once: focus inside, Escape closes, focus goes back where it was
    const before = document.activeElement as HTMLElement | null;
    box.current?.querySelector<HTMLElement>("input, select, textarea, button:not([data-close])")?.focus();
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") close.current(); };
    window.addEventListener("keydown", key);
    return () => { window.removeEventListener("keydown", key); before?.focus?.(); };
  }, []);
  // Drawn on <body>, not where it is opened. Studio's header is blurred (backdrop-filter), and a blurred box
  // becomes the frame of every `fixed` thing inside it: the "Who can do what" dialog, opened from the
  // header, was shut inside the header's strip, cut off after its first row (forge-v3, 2026-12-27).
  const dialog = (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-ds-ink/30 p-4 backdrop-blur-[2px] sm:p-10" onClick={onClose}>
      <section ref={box} role="dialog" aria-modal="true" aria-label={typeof title === "string" ? title : undefined} onClick={(e) => e.stopPropagation()}
        className={`ds-rise w-full ${width} rounded-2xl border border-ds-line bg-ds-paper text-ds-ink shadow-[0_24px_60px_-20px_rgba(27,42,64,0.35)]`}>
        <div className="flex items-start justify-between gap-4 border-b border-ds-line px-6 py-4">
          {typeof title === "string" ? <h2 className="text-lg font-semibold leading-snug">{title}</h2> : title}
          <button type="button" data-close aria-label="Close" onClick={onClose} className="-mr-2 rounded-lg p-1.5 text-ds-ink-3 hover:bg-ds-wash hover:text-ds-ink"><X className="h-4 w-4" /></button>
        </div>
        <div className="space-y-5 px-6 py-5">{children}</div>
        {footer && <div className="flex flex-wrap items-center justify-end gap-2 border-t border-ds-line px-6 py-4">{footer}</div>}
      </section>
    </div>
  );
  return typeof document === "undefined" ? dialog : createPortal(dialog, document.body);
}

// ── a small menu for the less-used actions ───────────────────────────────

export function More({ label = "More", children }: { label?: string; children: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    window.addEventListener("keydown", key);
    return () => { document.removeEventListener("mousedown", away); window.removeEventListener("keydown", key); };
  }, [open]);
  return (
    <div ref={box} className="relative">
      <button type="button" aria-label={label} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)} className={`${btn("secondary")} w-10 px-0`}>
        <MoreHorizontal className="h-4 w-4" />
      </button>
      {open && (
        <div role="menu" className="ds-rise absolute right-0 z-40 mt-2 min-w-[200px] overflow-hidden rounded-xl border border-ds-line bg-ds-paper py-1 shadow-[0_16px_40px_-16px_rgba(27,42,64,0.35)]">
          {children(() => setOpen(false))}
        </div>
      )}
    </div>
  );
}

export function MenuItem({ onClick, children, danger = false }: { onClick: () => void; children: ReactNode; danger?: boolean }) {
  return (
    <button type="button" role="menuitem" onClick={onClick}
      className={`flex w-full items-center gap-2.5 px-3.5 py-2 text-left text-sm ${danger ? "text-ds-bad hover:bg-ds-bad-soft" : "text-ds-ink hover:bg-ds-wash"}`}>
      {children}
    </button>
  );
}
