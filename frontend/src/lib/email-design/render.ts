/**
 * THE EMAIL DESIGNER'S RENDERER: a theme and a template's blocks, with the
 * words the email was sent with, made into the HTML every mail client draws.
 *
 * One file, used twice: the application lays out what it sends with it, and
 * Forge's email designer draws its preview with the very same file (a copy
 * kept identical by a test), so what the owner sees is what is sent.
 * It imports nothing and touches nothing: data in, HTML out.
 *
 * Mail clients ignore stylesheets, flexbox and most of CSS, so the email is
 * tables with every style written on the element, 600px wide at most, and a
 * plain-text twin for clients that draw no HTML. Words the owner typed are
 * escaped; the words the email was sent with (`{{content}}`) are the simple
 * HTML a workflow step or the platform writes, and go in as written.
 */

export type EmailBlockType =
  | "heading" | "text" | "content" | "button" | "code" | "image" | "divider" | "spacer" | "note";

export type EmailBlock = {
  id: string;
  type: EmailBlockType;
  text?: string;
  href?: string;
  src?: string;
  alt?: string;
  width?: number;
  align?: "left" | "center" | "right";
  size?: "small" | "medium" | "large";
};

export type EmailTheme = {
  brandColor: string;
  onBrandColor: string;
  backgroundColor: string;
  panelColor: string;
  textColor: string;
  mutedColor: string;
  font: string;
  radius: number;
  header: "band" | "plain" | "none";
  logo: string;
  buttonStyle: "filled" | "outline";
  footer: string;
};

export type EmailTemplate = {
  key: string;
  name?: string;
  on?: boolean;
  subject?: string;
  preheader?: string;
  blocks: EmailBlock[];
};

export type EmailDesign = {
  themeAll?: boolean;
  theme?: Partial<EmailTheme>;
  templates?: EmailTemplate[];
};

/** What an email was sent with: the words, and what they may be named by. */
export type EmailVars = {
  subject: string;
  /** The sent words: text, or the simple HTML a step or the platform wrote. */
  content: string;
  code?: string;
  link?: string;
  appName?: string;
  appLogo?: string;
  recipientEmail?: string;
  recipientName?: string;
  /** Anything else a block may name as {{name}}. */
  extra?: Record<string, string>;
};

export type RenderedEmail = { subject: string; html: string; text: string };

export const DEFAULT_THEME: EmailTheme = {
  brandColor: "#2563eb",
  onBrandColor: "#ffffff",
  backgroundColor: "#f4f5f7",
  panelColor: "#ffffff",
  textColor: "#1f2937",
  mutedColor: "#6b7280",
  font: "Arial, Helvetica, sans-serif",
  radius: 8,
  header: "band",
  logo: "",
  buttonStyle: "filled",
  footer: "© {{year}} {{app.name}}",
};

/**
 * The layout an email kind gets when the owner has designed none for it: the
 * subject as a heading and the sent words, with the code or the link drawn
 * properly when the email carries one.
 */
export function defaultBlocks(key: string): EmailBlock[] {
  const heading: EmailBlock = { id: "heading", type: "heading", text: "{{subject}}" };
  const content: EmailBlock = { id: "content", type: "content" };
  switch (key) {
    case "sign_in_code":
    case "password_reset":
    case "two_step_code":
    case "verify_email":
      return [heading, content, { id: "code", type: "code", text: "{{code}}" },
        { id: "note", type: "note", text: "If you did not ask for this, you can ignore this email." }];
    case "magic_link":
      return [heading, content, { id: "button", type: "button", text: "Sign in", href: "{{link}}" },
        { id: "note", type: "note", text: "If you did not ask for this, you can ignore this email." }];
    case "invite":
      return [heading, content, { id: "button", type: "button", text: "Set up your account", href: "{{link}}" }];
    case "notification":
      return [heading, content, { id: "button", type: "button", text: "Open it", href: "{{link}}" }];
    default:
      return [heading, content];
  }
}

const RTL = /[֐-ࣿיִ-﷿ﹰ-﻿]/;

function esc(s: string): string {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

/** A colour the owner typed, or the fallback: nothing else reaches a style attribute. */
function colour(v: unknown, fallback: string): string {
  const s = String(v ?? "").trim();
  return /^(#[0-9a-fA-F]{3,8}|rgba?\([\d\s.,%]+\)|[a-zA-Z]{3,20})$/.test(s) ? s : fallback;
}

function fontOf(v: unknown, fallback: string): string {
  const s = String(v ?? "").trim();
  return /^[\w\s,'"-]{1,200}$/.test(s) ? s.replace(/"/g, "'") : fallback;
}

/** An address a link or a picture may have: http(s), mailto, cid or a data picture. */
function safeUrl(v: string): string {
  const s = v.trim();
  if (/^(https?:|mailto:|cid:)/i.test(s)) return s;
  if (/^data:image\/(png|jpe?g|gif|webp);base64,/i.test(s)) return s;
  return "";
}

export function themeOf(design: EmailDesign | null | undefined): EmailTheme {
  const t = { ...DEFAULT_THEME, ...((design && design.theme) || {}) } as EmailTheme;
  return {
    brandColor: colour(t.brandColor, DEFAULT_THEME.brandColor),
    onBrandColor: colour(t.onBrandColor, DEFAULT_THEME.onBrandColor),
    backgroundColor: colour(t.backgroundColor, DEFAULT_THEME.backgroundColor),
    panelColor: colour(t.panelColor, DEFAULT_THEME.panelColor),
    textColor: colour(t.textColor, DEFAULT_THEME.textColor),
    mutedColor: colour(t.mutedColor, DEFAULT_THEME.mutedColor),
    font: fontOf(t.font, DEFAULT_THEME.font),
    radius: Math.max(0, Math.min(24, Math.round(Number(t.radius) || 0))),
    header: t.header === "plain" || t.header === "none" ? t.header : "band",
    logo: String(t.logo ?? ""),
    buttonStyle: t.buttonStyle === "outline" ? "outline" : "filled",
    footer: String(t.footer ?? ""),
  };
}

/** The words of a block with what it names filled in. `html`: values escaped for HTML. */
function fill(text: string, vars: EmailVars, html: boolean): string {
  const table: Record<string, string> = {
    subject: vars.subject,
    code: vars.code ?? "",
    link: vars.link ?? "",
    "app.name": vars.appName ?? "",
    "app.logo": vars.appLogo ?? "",
    "recipient.email": vars.recipientEmail ?? "",
    "recipient.name": vars.recipientName ?? "",
    year: String(new Date().getUTCFullYear()),
    ...(vars.extra || {}),
  };
  const out = text.replace(/\{\{\s*([\w.]+)\s*\}\}/g, (_m, k: string) => {
    if (k === "content") return html ? "" : plainOf(vars.content);
    const v = table[k];
    return v == null ? "" : html ? esc(v) : v;
  });
  return html ? out : out;
}

/** Owner-typed words as HTML: escaped first, then their placeholders filled (escaped too), line breaks kept. */
function words(text: string | undefined, vars: EmailVars): string {
  const escaped = esc(String(text ?? ""));
  return fill(escaped, vars, true).replace(/\n/g, "<br>");
}

/** The sent words, readable as plain text. */
export function plainOf(htmlish: string): string {
  return String(htmlish ?? "")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<\/(p|div|li|h[1-6]|tr)>/gi, "\n")
    .replace(/<a\s[^>]*href="([^"]*)"[^>]*>(.*?)<\/a>/gi, (_m, href, label) => (label && label !== href ? `${label} (${href})` : href))
    .replace(/<[^>]+>/g, "")
    .replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'")
    .replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
}

/** The sent words as the body of the email: simple HTML stays, bare text gets paragraphs. */
function contentHtml(content: string, theme: EmailTheme): string {
  const c = String(content ?? "").trim();
  if (!c) return "";
  const hasTags = /<\/?(p|br|a|strong|b|em|i|ul|ol|li|div|span|h[1-6]|table)\b/i.test(c);
  // A body written to sit inside one paragraph ("words</p><p>more") is given its outer paragraph.
  const wrapped = hasTags && !/^<(p|div|ul|ol|table|h[1-6])\b/i.test(c) ? `<p style="margin:0 0 16px">${c}</p>` : c;
  const body = hasTags ? wrapped : c.split(/\n{2,}/).map((p) => `<p style="margin:0 0 16px">${esc(p).replace(/\n/g, "<br>")}</p>`).join("");
  // links in the sent words take the brand colour
  return body.replace(/<p>/gi, '<p style="margin:0 0 16px">').replace(/<a\s(?![^>]*style=)/gi, `<a style="color:${theme.brandColor}" `);
}

function block(b: EmailBlock, theme: EmailTheme, vars: EmailVars, dir: "ltr" | "rtl"): { html: string; text: string } {
  const start = dir === "rtl" ? "right" : "left";
  const align = b.align ?? (b.type === "button" || b.type === "code" || b.type === "image" ? "center" : start);
  const td = (inner: string, pad = "0 32px 16px") =>
    `<tr><td style="padding:${pad};text-align:${align};font-family:${theme.font};color:${theme.textColor}">${inner}</td></tr>`;
  switch (b.type) {
    case "heading": {
      const px = b.size === "small" ? 18 : b.size === "large" ? 28 : 22;
      const t = words(b.text ?? "{{subject}}", vars);
      return t ? { html: td(`<h1 style="margin:0;font-size:${px}px;line-height:1.3;font-weight:700;color:${theme.textColor}">${t}</h1>`, "28px 32px 12px"),
        text: fill(b.text ?? "{{subject}}", vars, false) } : { html: "", text: "" };
    }
    case "text": {
      const t = words(b.text, vars);
      return t ? { html: td(`<p style="margin:0;font-size:15px;line-height:1.6">${t}</p>`), text: fill(b.text ?? "", vars, false) } : { html: "", text: "" };
    }
    case "note": {
      const t = words(b.text, vars);
      return t ? { html: td(`<p style="margin:0;font-size:13px;line-height:1.5;color:${theme.mutedColor}">${t}</p>`), text: fill(b.text ?? "", vars, false) } : { html: "", text: "" };
    }
    case "content": {
      const h = contentHtml(vars.content, theme);
      return h ? { html: td(`<div style="font-size:15px;line-height:1.6">${h}</div>`, "0 32px 8px"), text: plainOf(vars.content) } : { html: "", text: "" };
    }
    case "code": {
      const code = fill(b.text ?? "{{code}}", vars, false).trim();
      if (!code) return { html: "", text: "" };
      return {
        html: td(`<div style="display:inline-block;padding:14px 28px;border-radius:${theme.radius}px;background:${theme.backgroundColor};font-family:'Courier New',monospace;font-size:28px;font-weight:700;letter-spacing:6px;color:${theme.textColor}">${esc(code)}</div>`, "8px 32px 20px"),
        text: code,
      };
    }
    case "button": {
      const href = safeUrl(fill(b.href ?? "{{link}}", vars, false));
      const label = fill(b.text ?? "Open", vars, false).trim() || "Open";
      if (!href) return { html: "", text: "" };
      const filled = theme.buttonStyle === "filled";
      const style = `display:inline-block;padding:12px 28px;border-radius:${theme.radius}px;font-family:${theme.font};font-size:15px;font-weight:700;text-decoration:none;`
        + (filled ? `background:${theme.brandColor};color:${theme.onBrandColor};border:2px solid ${theme.brandColor}`
                  : `background:transparent;color:${theme.brandColor};border:2px solid ${theme.brandColor}`);
      return {
        html: td(`<a href="${esc(href)}" style="${style}">${esc(label)}</a>`
          + `<p style="margin:12px 0 0;font-size:12px;color:${theme.mutedColor};word-break:break-all">${esc(href)}</p>`, "8px 32px 20px"),
        text: `${label}: ${href}`,
      };
    }
    case "image": {
      const src = safeUrl(fill(b.src ?? "", vars, false));
      if (!src) return { html: "", text: "" };
      const w = Math.min(536, Math.max(16, Number(b.width) || 536));
      let img = `<img src="${esc(src)}" alt="${esc(b.alt ?? "")}" width="${w}" style="display:inline-block;max-width:100%;height:auto;border:0;border-radius:${theme.radius}px">`;
      const href = b.href ? safeUrl(fill(b.href, vars, false)) : "";
      if (href) img = `<a href="${esc(href)}">${img}</a>`;
      return { html: td(img), text: b.alt ? `[${b.alt}]` : "" };
    }
    case "divider":
      return { html: `<tr><td style="padding:8px 32px 16px"><div style="border-top:1px solid ${theme.backgroundColor};font-size:0;line-height:0">&nbsp;</div></td></tr>`, text: "—" };
    case "spacer": {
      const h = b.size === "small" ? 8 : b.size === "large" ? 40 : 20;
      return { html: `<tr><td style="height:${h}px;font-size:0;line-height:0">&nbsp;</td></tr>`, text: "" };
    }
  }
  return { html: "", text: "" };
}

/** The template a kind of email is laid out with, or null (send it as before). */
export function templateFor(design: EmailDesign | null | undefined, key: string): EmailTemplate | null {
  if (!design) return null;
  const own = (design.templates || []).find((t) => t && t.key === key);
  if (own) return own.on === false ? null : own;
  if (design.themeAll === false) return null;
  return { key, blocks: defaultBlocks(key) };
}

/** A theme and a template, with the words the email was sent with, as the email itself. */
export function renderEmail(design: EmailDesign | null | undefined, template: EmailTemplate, vars: EmailVars): RenderedEmail {
  const theme = themeOf(design);
  const dir: "ltr" | "rtl" = RTL.test(`${vars.subject} ${plainOf(vars.content)}`) ? "rtl" : "ltr";
  const subjectOut = template.subject && template.subject.trim()
    ? fill(template.subject, vars, false).trim() || vars.subject
    : vars.subject;
  const v: EmailVars = { ...vars, subject: subjectOut };
  const blocks = (template.blocks && template.blocks.length ? template.blocks : defaultBlocks(template.key));
  // A code or a link the email carries is never lost: when the design has no
  // block that shows it, and the sent words do not hold it, it is added.
  const shown = blocks.map((b) => `${b.text ?? ""} ${b.href ?? ""}`).join(" ");
  const extra: EmailBlock[] = [];
  if (v.code && !/\{\{\s*code\s*\}\}/.test(shown) && !(blocks.some((b) => b.type === "content") && v.content.includes(v.code)))
    extra.push({ id: "auto_code", type: "code", text: "{{code}}" });
  if (v.link && !/\{\{\s*link\s*\}\}/.test(shown) && !(blocks.some((b) => b.type === "content") && v.content.includes(v.link)))
    extra.push({ id: "auto_link", type: "button", text: "Open", href: "{{link}}" });
  const parts = [...blocks, ...extra].map((b) => block(b, theme, v, dir));

  const logo = safeUrl(fill(theme.logo || "", v, false)) || safeUrl(v.appLogo || "");
  const name = esc(v.appName || "");
  const onBand = theme.header === "band";
  const mark = logo
    ? `<img src="${esc(logo)}" alt="${name}" height="40" style="display:inline-block;height:40px;width:auto;border:0">`
    : `<span style="font-family:${theme.font};font-size:20px;font-weight:700;color:${onBand ? theme.onBrandColor : theme.textColor}">${name}</span>`;
  const header = theme.header === "none" || (!logo && !name) ? ""
    : onBand
      ? `<tr><td style="background:${theme.brandColor};padding:20px 32px;text-align:${dir === "rtl" ? "right" : "left"};border-radius:${theme.radius}px ${theme.radius}px 0 0">${mark}</td></tr>`
      : `<tr><td style="padding:24px 32px 0;text-align:${dir === "rtl" ? "right" : "left"}">${mark}</td></tr>`;
  const footerText = fill(esc(theme.footer || ""), v, true);
  const footer = footerText
    ? `<tr><td style="padding:16px 32px 0;text-align:center;font-family:${theme.font};font-size:12px;line-height:1.5;color:${theme.mutedColor}">${footerText.replace(/\n/g, "<br>")}</td></tr>`
    : "";
  const pre = template.preheader ? fill(template.preheader, v, false) : "";

  const html = `<!DOCTYPE html><html lang="${dir === "rtl" ? "ar" : "en"}" dir="${dir}"><head><meta charset="utf-8">`
    + `<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light"><title>${esc(subjectOut)}</title></head>`
    + `<body style="margin:0;padding:0;background:${theme.backgroundColor}">`
    + (pre ? `<div style="display:none;max-height:0;overflow:hidden;opacity:0">${esc(pre)}</div>` : "")
    + `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:${theme.backgroundColor}"><tr><td align="center" style="padding:24px 12px">`
    + `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" dir="${dir}" style="max-width:600px;background:${theme.panelColor};border-radius:${theme.radius}px">`
    + header + parts.map((p) => p.html).join("") + `<tr><td style="height:16px;font-size:0;line-height:0">&nbsp;</td></tr>`
    + `</table>`
    + `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px">${footer}</table>`
    + `</td></tr></table></body></html>`;
  const text = [...parts.map((p) => p.text), fill(theme.footer || "", v, false)]
    .map((s) => s.trim()).filter(Boolean).join("\n\n");
  return { subject: subjectOut, html, text };
}
