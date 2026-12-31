import * as React from "react";
import { redirect } from "next/navigation";
import { promises as fs } from "node:fs";
import path from "node:path";
import { auth } from "@/auth";
import { SideNav } from "@tentoroforge/library";
import {
  Activity, ArrowLeftRight, BarChart2, BarChart3, Bell, BookOpen, Box,
  Briefcase, Building, Calendar, CalendarCheck, CalendarClock, Car,
  CheckSquare, Circle, ClipboardList, Clock, CreditCard, Database,
  DollarSign, DoorOpen, Dumbbell, FileText, Flag, Folder, FolderKanban,
  Gavel, GitBranch, Globe, GraduationCap, Heart, HeartPulse, Home, Inbox,
  Layers, LayoutDashboard, Mail, Megaphone, Package, PieChart, Receipt,
  Scale, Search, Settings, Settings2, Shield, ShoppingCart, Star,
  Stethoscope, Tag, Target, Ticket, TrendingUp, Truck, User, UserCheck,
  UserCog, Users, Wallet, Wrench, Zap,
} from "lucide-react";
import { icons as lucideIcons } from "lucide-react";
// The package's top-level exports carry the ALIASES (`PlusCircle` for
// `CirclePlus`, `BarChart3` for `ChartBar`…) that the `icons` object does
// not: a shell naming "plus-circle" drew a bare circle (pcn4owv7, 2026-10-15).
import * as lucideAll from "lucide-react";
import { ShellStateProvider } from "@tentoroforge/renderer";
import { MobileNav } from "./MobileNav";
import { NotificationBell } from "./NotificationBell";
import { OrgSwitcher } from "./OrgSwitcher";
import { OutsideOrganisation } from "./OutsideOrganisation";
import { AppSay, type SayClosed, type SayNotice } from "./AppSay";
import { LanguageSwitch } from "@/sdk/i18n";
import { AccountMenu, type AccountPhoto } from "./AccountMenu";
import { fileUrl } from "@/sdk/files";
import { PlanPrompt } from "./PlanPrompt";
import { MobileTabBar } from "./MobileTabBar";
import { PersonaChrome } from "./PersonaChrome";
import { RouteBreadcrumb, type RouteNode } from "./RouteBreadcrumb";
import { AppNavigator } from "@/components/AppNavigator";
import { BrandMark, BRAND_LOGO } from "@/components/BrandMark";
import DrawnShell, { DRAWN_SHELL } from "@/components/DrawnShell";
import { loadShell } from "@/components/DrawnShellLoad";
import { PhoneFirst } from "@/components/DrawnResponsive";
import { cookies, headers } from "next/headers";
import { schemas } from "@/schemas/registry";

// THE PERSON'S PHOTO ON THE ACCOUNT CHIP: a drawn shell's own read may say who is
// signed in with `user.photoUrl` (a stored file or a URL) and, where the app has a
// place to add or change it, `user.photoHref`. The chip shows the photo and its menu
// offers that place (DITANS 958B: a photo spot with no way to add a photo).
function accountPhoto(data: Record<string, Record<string, unknown>> | undefined): AccountPhoto | undefined {
  for (const d of Object.values(data ?? {})) {
    const u = d?.user as { photoUrl?: unknown; photoHref?: unknown } | undefined;
    const href = typeof u?.photoHref === "string" && /^\/(?!\/)/.test(u.photoHref) ? u.photoHref : null;   // a path inside the app, never "//elsewhere"
    const src = typeof u?.photoUrl === "string" ? fileUrl(u.photoUrl) : null;
    if (href || src) return { src, href };
  }
  return undefined;
}


// The app shell renders the generated SideNav: a collapsible rail that expands on
// hover (desktop) and becomes an off-canvas drawer with a hamburger (mobile, via
// ShellStateProvider). Its menu + colors come from the generated shell.json (which
// carries the dynamically chosen frame, palette, and grouped nav). Falls back to a
// flat menu built from nav-flow.json if shell.json is absent.

// `roles`: who MAY open it (a role-restricted page); `audience`: who it is
// FOR (the page's users) — the projection writes both.
type Sub = { label: string; route: string; icon?: string; roles?: string[]; audience?: string[] };
type Group = { label?: string; icon?: string; route?: string; items?: Sub[]; roles?: string[]; audience?: string[] };
type NavProps = {
  groups: Group[];
  appName?: string;
  mode?: "dark" | "light";
  bg?: string;
  text?: string;
  muted?: string;
  accent?: string;
};
type NavPage = { route?: string; title?: string; shell?: boolean; params?: string[]; roles?: string[] };

function humanize(title: string | undefined, route: string): string {
  let raw = (title || "").replace(/(List|Detail|Create|Edit|Index)?Page$/, "");
  if (!raw) raw = route.split("/").filter(Boolean)[0] || "Home";
  raw = raw.replace(/[-_]/g, " ").replace(/([a-z0-9])([A-Z])/g, "$1 $2").trim();
  const label = raw
    ? raw.split(" ").map((w) => (w ? w[0].toUpperCase() + w.slice(1) : w)).join(" ")
    : "Home";
  // "Matters List" reads as generator output — the list page IS the entity page.
  return label.replace(/\s+List$/, "") || "Home";
}

// Detail pages are reached through their list's rows, not the rail. A menu
// full of "Contract Detail" / "User Detail" entries is a same-generator tell.
function isDetailPage(title: string | undefined, route: string): boolean {
  const t = (title || "").trim();
  // A dynamic route (`/x/[id]`, `/x/[id]/edit`) is reached through a row/action
  // with a concrete id, never from the rail — Next's <Link> refuses a literal
  // "[id]" href. Exclude any route with a dynamic segment, not only ones spelled
  // "detail".
  if (/\[[^\]]+\]/.test(route)) return true;
  return /Detail(Page)?$/.test(t) || /\bDetail\s*$/.test(t) ||
    /(^|[-/])details?($|[-/])/.test(route.toLowerCase());
}

// Nav items need an icon or the rail renders blank glyphs. Map by keyword to a
// lucide-react name (the SideNav resolves these), with a stable fallback so no
// item is icon-less. Only used by the nav-flow fallback below (a shell-provided
// SideNav already carries its own icons).
const ICON_MAP: [RegExp, string][] = [
  [/dash|home|overview/, "layout-dashboard"],
  [/user|member|guest|customer|client|contact|people|staff|employee/, "users"],
  [/room|unit|property|space/, "door-open"],
  [/reserv|book|appointment|schedule|calendar/, "calendar-check"],
  [/invoice|bill|payment|transaction/, "receipt"],
  [/rate|plan|price|pricing|tariff/, "tag"],
  [/project|job|case|deal/, "folder-kanban"],
  [/task|todo|ticket|request|approval/, "check-square"],
  [/product|item|inventory|stock|catalog/, "package"],
  [/order|cart|sale|purchase/, "shopping-cart"],
  [/report|analytic|metric|stat|insight/, "bar-chart-3"],
  [/setting|config|admin|preference/, "settings"],
  [/timeline|activity|log|event/, "activity"],
  [/message|inbox|chat|mail|notification/, "inbox"],
  [/document|file|record|note/, "file-text"],
  // Pages a finance, lifestyle or onboarding app adds to the menu after the
  // shell was drawn ("Onboarding Setup" drew a bare circle, pcn4owv7 2026-10-15).
  [/onboard|setup|welcome|getting.started|wizard/, "compass"],
  [/import|upload/, "upload"],
  [/export|download|backup/, "download"],
  [/budget|wallet|allowance/, "wallet"],
  [/categor|folder|taxonomy/, "folder-tree"],
  [/recur|repeat|subscription|standing/, "repeat"],
  [/scenario|simulat|what.if|forecast/, "sliders-horizontal"],
  [/goal|target|saving/, "target"],
  [/account|profile/, "user"],
  [/help|support|faq/, "life-buoy"],
];
function iconFor(label: string, route: string): string {
  const hay = `${label} ${route}`.toLowerCase();
  for (const [re, icon] of ICON_MAP) if (re.test(hay)) return icon;
  // No keyword: the rail draws the label's initial (`RailGlyph`), never a bare circle.
  return "";
}

function findSideNav(node: unknown): { props?: NavProps } | null {
  if (!node || typeof node !== "object") return null;
  const n = node as { type?: string; props?: NavProps; children?: unknown[] };
  if (n.type === "SideNav") return n;
  for (const c of n.children || []) {
    const r = findSideNav(c);
    if (r) return r;
  }
  return null;
}

/** The rail as this person may use it.
 *
 * A destination carries `roles` when its page is role-restricted (the
 * projection puts them there). Offering the rest to everyone showed a
 * neighbour who had just signed up an "Admin" heading with the dispute queue
 * and the verification queue under it — both of which answer 403 (0l133sp2).
 * A menu that offers what it will refuse is worse than one that says less.
 */
function visibleTo(groups: Group[], role: string): Group[] {
  const mayOpen = (roles?: string[]) => !roles?.length || roles.includes(role);
  // A product with several kinds of user lists each kind's screens for that
  // kind: a parent's dashboard is not on the administrator's rail. Only a
  // signed-in role narrows it; a page for everyone names no audience.
  const forMe = (audience?: string[]) => !role || !audience?.length || audience.includes(role);
  const out: Group[] = [];
  for (const group of groups) {
    if (!mayOpen(group.roles) || !forMe(group.audience)) continue;
    if (!group.items?.length) {
      out.push(group);
      continue;
    }
    const items = group.items.filter((i) => mayOpen(i.roles) && forMe(i.audience));
    // A heading whose every destination is somebody else's goes with them.
    if (items.length) out.push({ ...group, items });
  }
  // ONE HEADING IS NO HEADING. When what is left is a single labelled group
  // (the administrator's, after the parent's and the doctor's went), the
  // label says what the rail already says; its destinations stand alone.
  const labelled = out.filter((g) => g.items?.length);
  if (labelled.length === 1 && out.length === 1) return labelled[0].items!.map((i) => ({ ...i }));
  return out;
}

/** Whether the rail was told who any destination is for. */
function hasAudience(groups: Group[]): boolean {
  return groups.some((g) => g.audience?.length || g.items?.some((i) => i.audience?.length));
}

const AUTH_ROUTES = new Set(["/login", "/signup"]);

// Every route already represented in a SideNav groups array — walks BOTH flat
// groups ({route}) and grouped ones ({items:[{route}]}) so the merge never
// double-lists a curated page.
function existingRoutes(groups: Group[]): Set<string> {
  const s = new Set<string>();
  for (const g of groups) {
    if (g.route) s.add(g.route);
    for (const it of g.items || []) if (it.route) s.add(it.route);
  }
  return s;
}

// Flat nav items for nav-flow shell pages not already in `have`. Mirrors the
// SideNav's visibility rules: shell:true only, no auth entries, no
// parameterized/dynamic ("[") routes, no ".../new" create routes.
function navFlowShellItems(nf: unknown, have: Set<string>): Group[] {
  const pages: NavPage[] = Array.isArray((nf as { pages?: NavPage[] })?.pages)
    ? (nf as { pages: NavPage[] }).pages
    : [];
  const out: Group[] = [];
  const seen = new Set<string>();
  for (const p of pages) {
    if (!p.shell) continue;
    if (p.params && p.params.length) continue;
    const route = p.route ?? "/";
    if (route.includes("[") || route.endsWith("/new")) continue;
    if (AUTH_ROUTES.has(route)) continue;
    if (have.has(route) || seen.has(route)) continue;
    if (isDetailPage(p.title, route)) continue;
    seen.add(route);
    const label = route === "/" ? "Dashboard" : humanize(p.title, route);
    // A merged page keeps the roles nav-flow records for it, so `visibleTo`
    // holds it to the same rule as a curated destination.
    out.push({ label, route, icon: iconFor(label, route), ...(p.roles?.length ? { roles: p.roles } : {}) });
  }
  return out;
}

async function readNavFlow(): Promise<unknown> {
  const np = path.join(process.cwd(), "src", "contracts", "nav-flow.json");
  return JSON.parse(await fs.readFile(np, "utf8"));
}

// Route hierarchy for shell-rendered breadcrumbs. Emitted by
// services.page_nav.write_route_tree_contract. Pages whose schema already
// carries a Breadcrumb are flagged `owned_by_schema` and the shell skips
// them, so a page never shows two trails. Absent contract → no crumbs,
// which is exactly the pre-existing behaviour.
async function loadRouteTree(): Promise<Record<string, RouteNode>> {
  try {
    const rp = path.join(process.cwd(), "src", "contracts", "route-tree.json");
    const parsed = JSON.parse(await fs.readFile(rp, "utf8"));
    return (parsed?.routes ?? {}) as Record<string, RouteNode>;
  } catch {
    return {};
  }
}

// A screen's tabs and record panels, for the breadcrumb ("Support desk ›
// Ticket"). Written by the navigation projection beside the pages; absent in
// an app without screens → no crumb, as before.
//
// Declared here rather than imported, and handed over by spread: an
// application may own its breadcrumb (`frameCode`, changed by Smith) from
// before screens, with neither the type nor the prop. Importing either would
// stop that application compiling; spread, an older breadcrumb ignores it.
type ScreenNode = { title: string; tabs?: Record<string, string>; panels?: Record<string, string> };
async function loadScreens(): Promise<Record<string, ScreenNode>> {
  try {
    const np = path.join(process.cwd(), "src", "contracts", "nav-flow.json");
    const parsed = JSON.parse(await fs.readFile(np, "utf8"));
    return (parsed?.screens ?? {}) as Record<string, ScreenNode>;
  } catch {
    return {};
  }
}

// The app's own design identity for the shell. Every generated app ships a
// design-spec.json with sidebarBg/sidebarText/sidebarActiveItem — without this,
// every shell-less app rendered the identical hardcoded navy rail regardless
// of its palette (a major "all apps look the same" driver). Also carries the
// FRAME decision (sidebar | topbar) so the shell's *structure* — not just its
// paint — varies per app.
type ShellIdentity = Partial<NavProps> & {
  frame: "sidebar" | "topbar" | "persona-pills"; chrome?: string; primary?: string; density?: string;
  skin?: string;
  /** What makes the frame this product's and not another's — the design's
   *  `shell.mark`/`item`/`groups`/`edge` (see SHELL_LOOK_CSS). */
  /** `groupHeads` is the design's `shell.groups` (`groups` is the menu itself). */
  mark?: string; markGlyph?: string; item?: string; groupHeads?: string; edge?: string;
};

// PB-6: nav-flow.personas shape emitted by services/nav_flow_from_plan when a
// product brief was synthesised. Each persona is a top-level pill in the
// persona-pills shell; jobs are its per-persona tab targets.
type NavPersonaJob = { id: string; label: string; route: string; pageId?: string };
// Slice B (2026-08-13) — persona `screens` is the archetype-vocabulary's
// primary_screens_per_persona list, resolved to real routes. Rendered as
// a second-tier sub-nav pill row below the persona pills (Schedule /
// My Bookings / Membership in the yoga demo). Optional; when absent the
// sub-nav row is skipped entirely.
type NavPersonaScreen = { label: string; route: string; icon?: string };
type NavPersona = {
  id: string; name: string; role?: string;
  jobs: NavPersonaJob[];
  screens?: NavPersonaScreen[];
};

// The content frame varies with the app's density DNA — a compact ops tool
// stretches wide with tight gutters; a spacious consumer app reads narrow and
// airy. One constant max-w-7xl frame on every app was a same-generator tell.
//
// Padding ramps up with viewport, NOT down: mobile always gets 16px so a 375px
// screen isn't half-consumed by gutters (the previous `p-8 lg:p-12` cap on
// spacious burned ~48px per side, leaving ~280px of usable content width).
function frameClass(density?: string): string {
  // Widened caps so wide viewports don't leave a large body-bg "dead ring"
  // around narrow content. Previous caps were too tight for 1920px+ displays
  // (max-w-7xl = 1280px left ~320px per side of visible body-bg — read as
  // wasted space, not intentional gutters). New caps land ~1600-1700px so
  // the framed column dominates the viewport while still centering.
  // Mobile step uses an ARBITRARY value (p-[8px]) on purpose: the numeric
  // scale (p-4/p-6) is token-derived per app, and an inflated spec scale
  // (e.g. "6" → 40px) eats most of a 375px viewport. Larger breakpoints
  // keep the scale so desktop density still follows the design tokens.
  if (density === "compact") return "mx-auto w-full max-w-[1600px] p-[8px] sm:p-4 lg:p-6";
  if (density === "spacious") return "mx-auto w-full max-w-[1560px] p-[8px] sm:p-8 lg:p-12";
  return "mx-auto w-full max-w-[1600px] p-[8px] sm:p-6 lg:p-8";
}

const MAX_GLYPH_DESTINATIONS = 8;
/** How many places the rail leads to: every leaf of the shell's groups, plus
 *  the pages the frame appends because the shell left them out. */
async function menuDestinations(): Promise<number> {
  try {
    const props = await loadNavProps();
    return flattenNav(props.groups).length;
  } catch {
    return 0;
  }
}

async function shellIdentity(): Promise<ShellIdentity> {
  try {
    // OPTIONAL. Only the old pipeline writes design-spec.json; a Blueprint
    // app has none, and reading it first threw straight to the fallback —
    // before design-dna.json, which the Blueprint DOES write, was ever
    // looked at. Every Blueprint app got the same rail for that alone.
    let spec: any = {};
    try {
      const dp = path.join(process.cwd(), "src", "contracts", "design-spec.json");
      spec = JSON.parse(await fs.readFile(dp, "utf8"));
    } catch { /* no design-spec — the dna and the defaults decide */ }
    const pal = (spec?.colorPalette ?? {}) as Record<string, string>;
    const hex = (v?: string) => (typeof v === "string" && /^#[0-9a-fA-F]{6}/.test(v.trim())
      ? v.trim().slice(0, 7) : undefined);
    const bg = hex(pal.sidebarBg);
    const text = hex(pal.sidebarText);
    const accent = hex(pal.sidebarActiveItem) ?? hex(pal.accent) ?? hex(pal.primary);
    // Perceived luminance decides light-vs-dark rail chrome.
    let mode: "dark" | "light" = "dark";
    if (bg) {
      const r = parseInt(bg.slice(1, 3), 16), g = parseInt(bg.slice(3, 5), 16), b = parseInt(bg.slice(5, 7), 16);
      mode = (0.299 * r + 0.587 * g + 0.114 * b) / 255 > 0.6 ? "light" : "dark";
    }
    const nav = String((spec?.layout ?? {}).navigation ?? "sidebar").toLowerCase();
    let frame: "sidebar" | "topbar" | "persona-pills" = nav.includes("topbar") || nav.includes("top-nav")
      ? "topbar" : "sidebar";
    // Phase 4 (renderer↔schema contract unification): shell.json.frame is the
    // deterministic frame decision made by services/shell_templates.select_frame
    // — informed by IA + nav_flow, not just design_spec. Prefer it when
    // present so shell.json.frame is authoritative, not silently ignored.
    // Legacy values ("rail" | "none") collapse to "sidebar"; "persona-pills"
    // (PB-3) surfaces as its own top-strip frame, rendered from
    // nav-flow.personas rather than the entity-grouped SideNav.
    try {
      const shellPath = path.join(process.cwd(), "src", "schemas", "shell.json");
      const shellJson = JSON.parse(await fs.readFile(shellPath, "utf8"));
      const shellFrame = String(shellJson?.frame ?? "").toLowerCase();
      if (shellFrame === "topbar") frame = "topbar";
      else if (shellFrame === "persona-pills") frame = "persona-pills";
      else if (shellFrame === "sidebar" || shellFrame === "rail" || shellFrame === "none") frame = "sidebar";
    } catch { /* shell.json missing/unreadable — keep design-spec-derived frame */ }
    // Shell CHROME — the structural style of the navigation itself, chosen by
    // the app's design DNA. This is what stops every generated app from
    // shipping the identical hover-expand rail.
    let chrome = String((spec?.layout ?? {}).chrome ?? "standard-rail");
    let skin = String(spec?.skin ?? "");
    let density = String((spec?.layout ?? {}).density ?? "comfortable");
    const look: Pick<ShellIdentity, "mark" | "markGlyph" | "item" | "groupHeads" | "edge"> = {};
    try {
      const dnaRaw = await fs.readFile(
        path.join(process.cwd(), "src", "contracts", "design-dna.json"), "utf8");
      const dna = JSON.parse(dnaRaw);
      chrome = String(dna?.layout?.chrome ?? dna?.shell?.chrome ?? chrome);
      skin = String(dna?.skin ?? "");
      density = String(dna?.layout?.density ?? density);
      for (const [k, from] of [["mark", "mark"], ["markGlyph", "markGlyph"], ["item", "item"],
                               ["groupHeads", "groups"], ["edge", "edge"]] as const) {
        const v = dna?.layout?.[from];
        if (typeof v === "string" && v) look[k] = v;
      }
    } catch { /* design-dna optional */ }
    // A RAIL OF GLYPHS IS FOR A FEW DESTINATIONS. Past MAX_GLYPH_DESTINATIONS
    // the frame shows labels, whichever chrome the design named (pcn4owv7:
    // thirteen unlabeled icons in a 64px strip, 2026-10-15).
    if (["icon-rail", "dock"].includes(chrome) && (await menuDestinations()) > MAX_GLYPH_DESTINATIONS) {
      chrome = "standard-rail";
    }
    return { frame, chrome, density, skin, ...look, ...(bg ? { bg } : {}), ...(text ? { text } : {}),
             ...(accent ? { accent } : {}), mode, primary: hex(pal.primary) };
  } catch {
    return { frame: "sidebar", chrome: "standard-rail", mode: "dark" };
  }
}

// Last-resort menu: when NEITHER the generated shell NOR nav-flow yields a
// single nav item, derive one from the schema registry — every "<entity>/list"
// schema becomes a nav entry, plus a Dashboard link. This is the final guard
// against a blank rail: whatever goes wrong upstream (missing/empty shell.json,
// an all-filtered nav-flow), the app STILL ships a working menu with a
// Dashboard. Empty-menu was the "no menus / no dashboard" demo failure.
function schemaRegistryItems(): Group[] {
  const seen = new Set<string>(["/"]);
  const out: Group[] = [{ label: "Dashboard", route: "/", icon: "layout-dashboard" }];
  const keys = Object.keys(schemas);
  // Old registry format: "<entity>/list" keys (no leading slash).
  const listRoutes = keys
    .filter((k) => k.endsWith("/list"))
    .map((k) => "/" + k.split("/")[0]);
  // Current registry format: route keys ("/appointments", "/admin/users", …).
  // Keep only top-level, non-dynamic, non-CRUD routes — the entity landings a
  // rail should link to.
  const INFRA = new Set(["/shell", "/dashboard", "/home", "/index"]);
  const routeRoutes = keys
    .filter((k) => k.startsWith("/") && !k.includes("["))
    .filter((k) => !/\/(new|edit|list)$/.test(k))
    .filter((k) => k.split("/").filter(Boolean).length === 1)
    .filter((k) => !AUTH_ROUTES.has(k) && !INFRA.has(k));
  for (const r of [...listRoutes, ...routeRoutes].sort()) {
    if (seen.has(r) || r === "/") continue;
    seen.add(r);
    const label = humanize(undefined, r);
    out.push({ label, route: r, icon: iconFor(label, r) });
  }
  return out;
}

/** Flatten SideNav groups (flat + grouped) into one ordered nav-link list. */
function flattenNav(groups: Group[]): Sub[] {
  const out: Sub[] = [];
  for (const g of groups) {
    if (g.route) out.push({ label: g.label ?? g.route, route: g.route, icon: g.icon });
    for (const it of g.items || []) if (it.route) out.push(it);
  }
  return out;
}

/**
 * The TOPBAR shell frame — a premium horizontal header nav, painted with the
 * app's identity. Server component; plain anchors (AppNavigator soft-navigates
 * them). Mobile: the link row scrolls horizontally instead of collapsing, so
 * every destination stays reachable without client-side chrome.
 */
function TopNav({ items, appName, id, right }: { items: Sub[]; appName: string; id: ShellIdentity; right?: React.ReactNode }) {
  // The top bar signed itself with the name alone in every app; it now draws
  // the mark the design chose beside it (a wordmark is the name alone again).
  const dark = id.mode !== "light";
  const bg = id.bg ?? (dark ? "#101418" : "#ffffff");
  const text = id.text ?? (dark ? "#cbd5e1" : "#334155");
  // The product's own primary, not a blue of the scaffold's (every top bar's
  // dot and mark were #2563eb when the old pipeline's paint was absent).
  const accent = id.accent ?? id.primary ?? "hsl(var(--primary))";
  return (
    <>
      {/* Mobile: hamburger + slide-in drawer (client component). Shown only
       * <md; the desktop <header> below is `hidden md:flex`, so they swap
       * cleanly at the breakpoint without ever both being visible. */}
      <MobileNav appName={appName} items={items} bg={bg} text={text} />
      <header data-shell-bar=""
        style={{ background: bg, color: text, borderBottom: dark ? "none" : "1px solid rgba(0,0,0,0.08)" }}
        className="hidden md:flex h-14 shrink-0 items-center gap-6 px-4 lg:px-6"
      >
        <span data-shell-lockup="" className="flex items-center gap-2 text-[15px] font-semibold tracking-tight whitespace-nowrap"
          style={{ fontFamily: "var(--font-heading)" }}>
          <ShellBrand appName={appName} height={28}>
            <ShellMonogram appName={appName} size={26} accent={accent} glyph={markGlyph(id)} />
            <span data-shell-name="">{appName}</span>
          </ShellBrand>
        </span>
        <nav data-shell-nav="" data-tone={dark ? "dark" : "light"} className="flex min-w-0 flex-1 items-center gap-1 overflow-x-auto">
          {items.map((it) => (
            <a
              key={it.route}
              href={it.route}
              data-nav-item="" suppressHydrationWarning
              className="whitespace-nowrap rounded-md px-3 py-1.5 text-[13px] opacity-80 transition-opacity hover:opacity-100"
              style={{ color: text }}
            >
              <span data-nav-label="">{it.label}</span>
            </a>
          ))}
        </nav>
        <span aria-hidden className="h-2 w-2 shrink-0 rounded-full" style={{ background: accent }} />
        {right && <div className="flex shrink-0 items-center gap-2">{right}</div>}
      </header>
    </>
  );
}

/**
 * PB-6 (2026-08-13 refactor): the persona-pills chrome is now rendered
 * by the ``PersonaChrome`` client component (see ./PersonaChrome.tsx).
 * The previous server-side inline-script approach raced hydration —
 * the tracker's ``querySelectorAll`` executed BEFORE the pill / sub-nav
 * DOM was parsed, so the sub-nav row stayed ``display:none`` until the
 * first soft-nav. Using ``usePathname()`` in a client component makes
 * active-pill + sub-nav visibility server-safe AND hydration-safe.
 *
 * This wrapper is kept only for the (unlikely) call sites that still
 * type against the old signature; it just forwards to PersonaChrome.
 */
function PersonaPillsNav({ personas, appName, id, userInitials, plans = false }: {
  personas: NavPersona[]; appName: string; id: ShellIdentity; userInitials?: string; plans?: boolean;
}) {
  const bg = id.bg ?? "#ffffff";
  const text = id.text ?? "#1a1f28";
  const accent = id.accent ?? id.primary ?? "#2563eb";
  return (
    <PersonaChrome
      personas={personas}
      appName={appName}
      chrome={{ bg, text, accent }}
      userInitials={userInitials}
      plans={plans}
    />
  );
}

/** ── LEGACY (2026-08-13): the original inline-script version, no
 *  longer emitted. Kept commented out for one release cycle so a
 *  regression can diff against it. */
function _LegacyPersonaPillsNav({ personas, appName, id }: {
  personas: NavPersona[]; appName: string; id: ShellIdentity;
}) {
  const bg = id.bg ?? "#ffffff";
  const text = id.text ?? "#1a1f28";
  const accent = id.accent ?? id.primary ?? "#2563eb";
  // Client-side script: mark the pill whose persona owns the current URL
  // as active by setting [data-persona-active="true"], and mark the
  // corresponding sub-nav row as visible via [data-persona-subnav].
  // The sub-nav pills carry [data-nav-item] so the existing activeTracker
  // handles their per-link active state. Re-runs on soft nav.
  //
  // Slice B (2026-08-13) — the sub-nav row rendering:
  //   1. All persona sub-nav rows render server-side but start hidden.
  //   2. The active-persona pass toggles [data-persona-subnav="true"]
  //      on the row matching the current URL prefix.
  //   3. That flip is what actually shows the second-tier pills.
  const activePersonaTracker = `(function(){function m(){var pills=document.querySelectorAll("[data-persona-pill]");var subnavs=document.querySelectorAll("[data-persona-subnav-row]");var url=location.pathname;var activeId="";pills.forEach(function(a){var routes=(a.getAttribute("data-persona-routes")||"").split("|").filter(Boolean);var hit=routes.some(function(r){return url===r||url.indexOf(r+"/")===0});a.setAttribute("data-persona-active",String(hit));if(hit)activeId=a.getAttribute("data-persona-id")||"";});subnavs.forEach(function(s){s.setAttribute("data-persona-subnav",String(s.getAttribute("data-persona-subnav-row")===activeId));});}m();addEventListener("popstate",m);var p=history.pushState;history.pushState=function(){p.apply(this,arguments);setTimeout(m,0)}})()`;
  return (
    <>
      <script dangerouslySetInnerHTML={{ __html: activePersonaTracker }} />
      <header
        style={{ background: bg, color: text }}
        className="hidden md:flex h-16 shrink-0 items-center justify-between px-6 lg:px-8"
      >
        {/* Brand mark + wordmark, left */}
        <div className="flex items-center gap-3">
          <div
            aria-hidden
            className="h-9 w-9 rounded-full flex items-center justify-center text-sm font-semibold text-white"
            style={{ background: accent }}
          >
            {(appName || "A").trim().charAt(0).toUpperCase()}
          </div>
          <span
            className="text-[17px] font-semibold tracking-tight whitespace-nowrap"
            style={{ fontFamily: "var(--font-heading)" }}
          >
            {appName}
          </span>
        </div>
        {/* Persona pill container, right */}
        <nav
          aria-label="Persona"
          className="flex items-center gap-1 rounded-full p-1"
          style={{ background: "rgba(15,18,32,0.05)" }}
        >
          {personas.map((persona) => {
            const jobs = persona.jobs || [];
            const first = jobs[0];
            const target = first?.route ?? "/";
            // Slice B (2026-08-13) — persona pill "owns" both its jobs'
            // routes AND its screens' routes so the active-persona pass
            // catches URLs that only appear in the second-tier sub-nav.
            const screens = persona.screens || [];
            const allRoutes = [
              ...jobs.map((j) => j.route),
              ...screens.map((s) => s.route),
            ].filter(Boolean).join("|");
            return (
              <a
                key={persona.id}
                href={target}
                data-persona-pill=""
                data-persona-id={persona.id}
                data-persona-routes={allRoutes}
                data-persona-active="false"
                className="rounded-full px-4 py-1.5 text-[13px] font-medium transition-colors"
                style={{
                  color: text,
                  // Inactive by default; the [data-persona-active="true"]
                  // rule below flips it to a filled pill.
                }}
              >
                {persona.name}
              </a>
            );
          })}
        </nav>
      </header>
      {/* Slice B (2026-08-13) — second-tier sub-nav row per persona.
       * One row per persona is rendered (all initially hidden); the
       * active-persona tracker flips [data-persona-subnav="true"] on
       * the row whose persona owns the current URL. Personas with no
       * screens produce no row at all (the map returns null). */}
      {personas.some((p) => (p.screens || []).length > 0) && (
        <div
          className="hidden md:block"
          style={{ background: bg, borderBottom: "1px solid rgba(15,18,32,0.06)" }}
        >
          {personas.map((persona) => {
            const screens = persona.screens || [];
            if (!screens.length) return null;
            return (
              <nav
                key={`subnav-${persona.id}`}
                aria-label={`${persona.name} navigation`}
                data-persona-subnav-row={persona.id}
                data-persona-subnav="false"
                className="items-center gap-1 px-6 lg:px-8 py-2 flex"
                style={{
                  // Rows are display:none by default; the active row is
                  // flipped to display:flex via [data-persona-subnav="true"].
                  display: "none",
                }}
              >
                {screens.map((screen) => (
                  <a
                    key={screen.route}
                    href={screen.route}
                    data-nav-item="" suppressHydrationWarning
                    data-persona-subnav-link=""
                    data-nav-active="false"
                    className="rounded-full px-3 h-8 inline-flex items-center text-[12.5px] font-medium transition-colors"
                    style={{ color: text, opacity: 0.75 }}
                  >
                    {screen.label}
                  </a>
                ))}
              </nav>
            );
          })}
        </div>
      )}
      {/* Mobile: keep the existing MobileNav drawer working. */}
      <style dangerouslySetInnerHTML={{ __html: `
        [data-persona-pill][data-persona-active="true"] {
          background: ${bg};
          box-shadow: 0 1px 2px rgba(0,0,0,0.06), 0 1px 3px rgba(0,0,0,0.04);
        }
        [data-persona-pill][data-persona-active="false"]:hover {
          background: rgba(255,255,255,0.6);
        }
        /* Slice B — flip only the active persona's sub-nav row into view. */
        [data-persona-subnav-row][data-persona-subnav="true"] { display: flex !important; }
        [data-persona-subnav-link][data-active="true"],
        [data-persona-subnav-link][data-nav-active="true"] {
          background: ${accent}14;
          color: ${accent};
          opacity: 1;
        }
        [data-persona-subnav-link]:hover { opacity: 1; }
      ` }} />
    </>
  );
}

async function readNavPersonas(): Promise<NavPersona[]> {
  try {
    const nf = await readNavFlow() as { personas?: NavPersona[] };
    return Array.isArray(nf?.personas) ? nf.personas : [];
  } catch {
    return [];
  }
}

// A mobile-first application's bottom tabs (shell.json `mobile.tabs`), or none.
/** Does the app sell plans? Its payments settings say (`@/lib/payments-config`,
 *  which every app the frame is refreshed in carries — `install_runtime`).
 *  Read as data: importing the billing library for this also opened the
 *  database, and when that import failed the frame said the app sold nothing,
 *  so a member's plan went unshown on some loads (Zenith Yoga, 2026-11-11). */
async function sellsPlans(): Promise<boolean> {
  try {
    const { PAYMENTS } = await import("@/lib/payments-config");
    const plans = (PAYMENTS?.plans ?? []).filter((p) => p && p.id && Object.keys(p.prices ?? {}).length);
    return Boolean(PAYMENTS?.needed) && (PAYMENTS?.models ?? []).includes("subscription") && plans.length > 0;
  } catch {
    return false;
  }
}

async function readMobileTabs(): Promise<Sub[]> {
  try {
    const sp = path.join(process.cwd(), "src", "schemas", "shell.json");
    const shell = JSON.parse(await fs.readFile(sp, "utf8"));
    const tabs = shell?.mobile?.style === "tabs" ? shell.mobile.tabs : null;
    return Array.isArray(tabs)
      ? tabs.filter((t: Sub) => t && t.route && !/\[/.test(t.route))
          .map((t: Sub) => ({ ...t, icon: t.icon || iconFor(t.label ?? "", t.route) }))
      : [];
  } catch {
    return [];
  }
}

async function readShellAppName(): Promise<string | undefined> {
  // 2026-08-13 — shell.json now carries a top-level `appName` string
  // (shell_templates.build_shell_deterministic). Prefer it so the
  // persona-pills frame (which has no SideNav to dig it out of) still
  // gets a real brand name instead of the "__APP_NAME__" placeholder.
  try {
    const sp = path.join(process.cwd(), "src", "schemas", "shell.json");
    const shell = JSON.parse(await fs.readFile(sp, "utf8")) as { appName?: unknown };
    if (typeof shell.appName === "string" && shell.appName.trim()) {
      return shell.appName.trim();
    }
  } catch { /* shell.json missing/unreadable */ }
  return undefined;
}

async function loadNavProps(): Promise<NavProps> {
  // Prefer the generated shell — it already computed the frame, palette, and
  // curated groups. But that menu is FROZEN at generation time, so any page
  // added later (a refine pass, or the visual editor's addPage) is missing
  // from it. MERGE in nav-flow shell pages the curated menu doesn't already
  // list, appended after the curated groups — so an editor-added page is never
  // orphaned from the sidebar, while the hand-curated grouping is preserved.
  const topLevelAppName = await readShellAppName();
  try {
    const sp = path.join(process.cwd(), "src", "schemas", "shell.json");
    const shell = JSON.parse(await fs.readFile(sp, "utf8"));
    const sn = findSideNav(shell);
    if (sn?.props?.groups?.length) {
      const props = sn.props;
      if (topLevelAppName && (!props.appName || props.appName === "__APP_NAME__")) {
        props.appName = topLevelAppName;
      }
      try {
        const extra = navFlowShellItems(await readNavFlow(), existingRoutes(props.groups));
        if (extra.length) props.groups = [...props.groups, ...extra];
      } catch {
        /* nav-flow missing/unreadable — keep the curated shell menu as-is */
      }
      return props;
    }
  } catch {
    /* fall through to the nav-flow-only menu */
  }
  // Fallback: a flat menu from nav-flow (shell.json absent entirely), painted
  // with the app's OWN design identity instead of the hardcoded navy rail.
  const { frame: _f, primary: _p, ...rail } = await shellIdentity();
  let groups: Group[] = [];
  try {
    groups = navFlowShellItems(await readNavFlow(), new Set());
  } catch {
    /* nav-flow missing/unreadable — fall through to the registry menu */
  }
  // The rail must NEVER be empty. If nav-flow gave nothing (missing, or every
  // page filtered out), synthesize a menu from the schema registry so the app
  // always has navigation + a Dashboard.
  if (!groups.length) groups = schemaRegistryItems();
  return { groups, appName: topLevelAppName || "__APP_NAME__", ...rail };
}


// ── Shell CHROME variants ───────────────────────────────────────────────────
// Five structurally different navigation shells, chosen per app by the design
// DNA. The single hover-expand SideNav used to be the only shell — the most
// visible "every app looks the same" signal.

// Covers the FULL icon vocabulary the shell generator emits (plus common
// LLM-authored names). The audit found 12/18 nav items rendering the Circle
// fallback because this map knew 16 names while shell.json used 42.
const GLYPHS: Record<string, React.ComponentType<{ size?: number; strokeWidth?: number }>> = {
  "layout-dashboard": LayoutDashboard, users: Users, "door-open": DoorOpen,
  "calendar-check": CalendarCheck, receipt: Receipt, tag: Tag,
  "folder-kanban": FolderKanban, "check-square": CheckSquare, package: Package,
  "shopping-cart": ShoppingCart, "bar-chart-3": BarChart3, settings: Settings,
  activity: Activity, inbox: Inbox, "file-text": FileText, circle: Circle,
  "arrow-left-right": ArrowLeftRight, "bar-chart-2": BarChart2, bell: Bell,
  "book-open": BookOpen, book: BookOpen, box: Box, briefcase: Briefcase,
  building: Building, calendar: Calendar, "calendar-clock": CalendarClock,
  car: Car, chart: BarChart3, "clipboard-list": ClipboardList, clock: Clock,
  "credit-card": CreditCard, database: Database, "dollar-sign": DollarSign,
  dumbbell: Dumbbell, flag: Flag, folder: Folder, gavel: Gavel,
  "git-branch": GitBranch, globe: Globe, "graduation-cap": GraduationCap,
  heart: Heart, "heart-pulse": HeartPulse, home: Home, layers: Layers,
  "layout-kanban": FolderKanban, mail: Mail, megaphone: Megaphone,
  "pie-chart": PieChart, scale: Scale, search: Search,
  stethoscope: Stethoscope, "settings-2": Settings2,
  shield: Shield, star: Star, target: Target, ticket: Ticket,
  "trending-up": TrendingUp, truck: Truck, user: User,
  "user-check": UserCheck, "user-cog": UserCog, wallet: Wallet,
  wrench: Wrench, zap: Zap,
};

// Any lucide icon the Blueprint names ("map-pin", "hammer"), not only the
// ones listed above: the architect picks the icon that depicts a destination
// in this product. Resolved here, on the server, so no icon set ships to the
// browser.
type Glyph = React.ComponentType<{ size?: number; strokeWidth?: number }>;
function lucideByName(name: string): Glyph | undefined {
  const pascal = name.split(/[-_\s]+/).filter(Boolean).map((w) => w[0]!.toUpperCase() + w.slice(1)).join("");
  const canonical = (lucideIcons as Record<string, Glyph>)[pascal];
  if (canonical) return canonical;
  // An alias ("plus-circle", "bar-chart-3") lives on the package, not in `icons`.
  const alias = (lucideAll as unknown as Record<string, unknown>)[pascal];
  return typeof alias === "function" || (alias !== null && typeof alias === "object" && "render" in (alias as object))
    ? (alias as Glyph) : undefined;
}

/** The glyph for a menu item: its icon by name — canonical or alias — else the
 *  label's initial in a small chip. Never a bare circle: thirteen icons with
 *  two anonymous circles among them read as a broken menu. */
function RailGlyph({ name, label, size = 17 }: { name?: string; label?: string; size?: number }) {
  const key = (name || "").toLowerCase();
  const C = key ? (GLYPHS[key] ?? lucideByName(key)) : undefined;
  if (C) return <C size={size} strokeWidth={2} />;
  const initial = (label || "").trim().charAt(0).toUpperCase();
  if (!initial) return <Circle size={size} strokeWidth={2} />;
  return (
    <span aria-hidden="true" className="grid place-items-center rounded-md font-semibold leading-none"
      style={{ width: size + 4, height: size + 4, fontSize: Math.max(10, Math.round(size * 0.62)),
               background: "currentColor", opacity: 0.9 }}>
      <span style={{ color: "var(--sk-nav-bg, #101418)" }}>{initial}</span>
    </span>
  );
}

/** Wide sectioned rail: 272px, uppercase group labels, pill actives, footer. */
/**
 * How a shell says which application it is.
 *
 * ONE RULE, EVERY CHROME: the owner's mark REPLACES the app-name lockup — the
 * letter-in-a-box, the name in text, or both. It is not set beside the name,
 * because a logo is how a company writes its name and the two together read as
 * a stutter ("Bright Care | Bright Care") — worst exactly where the mark is a
 * wordmark, which is what most of them are.
 *
 * Every branch below drew that lockup itself, and the logo landed in only one
 * of them (`standard-rail`, through the library's SideNav). An application
 * whose design DNA chose `wide-rail`, `icon-rail`, `dock`, `topbar` or
 * `persona-pills` showed the owner's logo on its sign-in screen and an initial
 * in its own shell.
 *
 * An application that gave no mark keeps the lockup it has always had; this
 * renders nothing of its own.
 */
function ShellBrand({ appName, height, children }: {
  appName: string;
  height: number;
  /** The lockup this surface draws when there is no mark. */
  children: React.ReactNode;
}) {
  if (BRAND_LOGO) return <BrandMark height={height} alt={appName} />;
  return <>{children}</>;
}

/**
 * THE PRODUCT'S OWN SIGN, WHEN IT HAS NO LOGO. Every frame drew the same
 * lockup — the initial on an accent tile — so two products with different
 * menus still read as one (2026-12-31). The design chooses the form
 * (`shell.mark`): the tile, a ring, the name alone, or a symbol for what the
 * product does (`shell.markGlyph`). The tile is drawn here; SHELL_LOOK_CSS
 * turns it into the others by the frame's `data-shell-mark`, which is also how
 * the library's own sidebar lockup (`data-shell-monogram`) follows it.
 */
function ShellMonogram({ appName, size, accent, glyph }: {
  appName: string; size: number; accent: string;
  /** The symbol to draw instead of the initial — only when the mark is `glyph`. */
  glyph?: string;
}) {
  if (glyph) {
    return (
      <span data-shell-monogram="" data-shell-glyph="" aria-hidden="true"
        className="grid shrink-0 place-items-center" style={{ width: size, height: size, color: accent }}>
        <RailGlyph name={glyph} label={appName} size={Math.round(size * 0.66)} />
      </span>
    );
  }
  return (
    <span data-shell-monogram="" aria-hidden="true"
      className="grid shrink-0 place-items-center rounded-[var(--radius)] font-bold text-white"
      style={{ width: size, height: size, background: accent, fontSize: Math.round(size * 0.44) }}>
      {appName.slice(0, 1)}
    </span>
  );
}

/**
 * THE FRAME'S LOOK, DRAWN FROM WHAT THE DESIGN CHOSE: the mark, how a
 * destination is drawn and lit, how the menu's groups are headed and where the
 * frame meets the page. Each is a data attribute on the frame's outer element,
 * so every chrome — this file's rails, the top bar, the dock and the library's
 * sidebar — follows one decision. An app whose design-dna says nothing carries
 * no attribute and keeps the frame it had: a filled tile, a rounded fill,
 * spaced capitals and a hairline.
 */
const SHELL_LOOK_CSS = [
  // mark
  `[data-shell-mark="outlined"] [data-shell-monogram]{background:transparent!important;color:hsl(var(--primary))!important;box-shadow:inset 0 0 0 1.5px currentColor;border-radius:999px!important}`,
  `[data-shell-mark="wordmark"] [data-shell-monogram]{background:transparent!important;color:inherit!important;font-family:var(--font-heading)}`,
  `[data-shell-mark="wordmark"] [data-shell-lockup] [data-shell-monogram]{display:none!important}`,
  `[data-shell-mark="wordmark"] [data-shell-name]{font-family:var(--font-heading);font-size:17px!important;letter-spacing:-0.01em}`,
  `[data-shell-mark="glyph"] .tf-sidenav [data-shell-monogram]{background:transparent!important;color:hsl(var(--primary))!important;box-shadow:inset 0 0 0 1.5px currentColor;border-radius:999px!important}`,
  `[data-shell-nav][data-tone="dark"] [data-shell-glyph],[data-shell-mark="outlined"] [data-shell-nav][data-tone="dark"] [data-shell-monogram]{color:inherit!important}`,
  // item
  `[data-shell-item="bar"] [data-nav-item]{border-radius:0!important}`,
  `[data-shell-item="bar"] [data-nav-item][data-active="true"]{background:hsl(var(--primary) / .07)!important;box-shadow:inset 3px 0 0 currentColor}`,
  `[data-shell-item="bar"] [data-shell-nav][data-tone="dark"] [data-nav-item][data-active="true"]{background:rgba(255,255,255,.08)!important}`,
  // Across a bar or a dock the line is under the entry, not beside it; as
  // specific as the dark-rail rule above, so coming after it, it wins.
  `[data-shell-item="bar"] [data-shell-bar] [data-shell-nav] [data-nav-item][data-active="true"],[data-shell-item="bar"] [data-shell-nav][data-dock] [data-nav-item][data-active="true"]{background:transparent!important;box-shadow:inset 0 -2px 0 currentColor}`,
  `[data-shell-item="block"] [data-nav-item]{border-radius:var(--radius)!important}`,
  `[data-shell-item="block"] [data-nav-item][data-active="true"]{background:hsl(var(--primary))!important;color:hsl(var(--primary-foreground))!important}`,
  `[data-shell-item="block"] [data-shell-nav][data-tone="dark"] [data-nav-item][data-active="true"]{background:hsl(var(--background))!important;color:hsl(var(--foreground))!important}`,
  `[data-shell-item="ink"] [data-nav-item][data-active="true"]{background:transparent!important;color:hsl(var(--primary))!important;font-weight:650}`,
  `[data-shell-item="ink"] [data-shell-nav][data-tone="dark"] [data-nav-item][data-active="true"]{background:transparent!important;color:#fff!important}`,
  // groups
  `[data-shell-groups="quiet"] [data-nav-heading]{text-transform:none!important;letter-spacing:0!important;font-size:12px!important;font-weight:500!important}`,
  `[data-shell-groups="rules"] [data-nav-heading]{font-size:0!important;line-height:0!important;padding:0!important;height:1px;margin:10px 10px 6px;background:currentColor;opacity:.14!important}`,
  `[data-shell-groups="rules"] [data-nav-heading][data-first]{display:none}`,
  // edge
  `[data-shell-edge="shadow"] [data-shell-rail],[data-shell-edge="shadow"] .tf-sidenav{border-right:none!important;border-left:none!important;box-shadow:6px 0 28px -18px rgb(0 0 0 / .4)}`,
  `[data-shell-edge="shadow"] [data-shell-bar]{border-bottom:none!important;box-shadow:0 6px 28px -18px rgb(0 0 0 / .4)}`,
  `[data-shell-edge="seamless"] [data-shell-rail],[data-shell-edge="seamless"] .tf-sidenav,[data-shell-edge="seamless"] [data-shell-bar]{border-right:none!important;border-left:none!important;border-bottom:none!important;box-shadow:none!important}`,
].join("");

/** The frame's look as attributes for its outer element (absent when unstated). */
function shellLook(id: ShellIdentity): Record<string, string | undefined> {
  return { "data-shell-mark": id.mark, "data-shell-item": id.item, "data-shell-groups": id.groupHeads,
           "data-shell-edge": id.edge };
}

/** The symbol the mark draws — only when the design chose a glyph and named one. */
function markGlyph(id: ShellIdentity): string | undefined {
  return id.mark === "glyph" && id.markGlyph ? id.markGlyph : undefined;
}

/**
 * A RAIL IS DARK WHEN ITS COLOUR IS DARK. `props.mode` is the app's tone, and a
 * dark app may well have a light (inverted) rail: judged by the tone, the lit
 * entry was painted white on lavender and the menu was unreadable (the
 * ride-hailing build, 2026-11-11).
 */
function railIsDark(props: { bg?: string; mode?: string }): boolean {
  const bg = props.bg;
  if (typeof bg === "string" && /^#[0-9a-fA-F]{6}$/.test(bg)) {
    const r = parseInt(bg.slice(1, 3), 16), g = parseInt(bg.slice(3, 5), 16), b = parseInt(bg.slice(5, 7), 16);
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255 <= 0.6;
  }
  return props.mode !== "light";
}

function WideRail({ props, appName, caption, footer, glyph }: {
  props: NavProps; appName: string;
  /** The mark's symbol, when the design's mark is a glyph. */
  glyph?: string;
  /** Who this rail is for — the signed-in role, when the product has several. */
  caption?: string;
  /** The frame's own controls (notifications, the account) — in the rail,
   *  not floating over the page's header where they collided with its
   *  primary action. */
  footer?: React.ReactNode;
}) {
  const dark = railIsDark(props);
  const bg = props.bg ?? (dark ? "#141a18" : "#ffffff");
  const text = props.text ?? (dark ? "#c9d2ce" : "#3f4a45");
  const accent = props.accent ?? "#5B8DEF";
  const pillBg = dark ? "rgba(255,255,255,0.08)" : "rgba(0,0,0,0.06)";
  return (
    <nav data-shell-nav="" data-tone={dark ? "dark" : "light"} data-shell-rail="" className="hidden h-full shrink-0 flex-col overflow-y-auto md:flex"
      style={{ width: "var(--sk-nav-w, 272px)", background: bg, color: text,
               borderRight: dark ? "none" : "1px solid rgba(0,0,0,0.08)" }}>
      <div className="px-5 pb-2 pt-5">
        <div data-shell-lockup="" className="flex items-center gap-2.5">
          <ShellBrand appName={appName} height={32}>
            <ShellMonogram appName={appName} size={32} accent={accent} glyph={glyph} />
            <span data-shell-name="" className="text-[15px] font-semibold tracking-tight"
              style={{ fontFamily: "var(--font-heading)" }}>{appName}</span>
          </ShellBrand>
        </div>
        {caption && (
          <div data-rail-caption="" className="mt-1.5 text-[11px] font-medium uppercase tracking-[0.12em] opacity-60">{caption}</div>
        )}
      </div>
      <div className="flex-1 px-3 py-3">
        {props.groups.map((g, gi) => (
          <div key={gi} className="mb-1.5">
            {g.items?.length ? (
              <>
                <div data-nav-group-label="" data-nav-heading="" data-first={gi === 0 ? "" : undefined}
                  className="px-2.5 pb-1 pt-3 text-[10px] font-semibold uppercase tracking-[0.12em] opacity-55">
                  {g.label ?? ""}
                </div>
                {g.items.map((it) => (
                  <a key={it.route} href={it.route} data-nav-item="" suppressHydrationWarning
                    className="mb-0.5 flex items-center gap-2.5 rounded-full px-3 py-[7px] text-[13px] opacity-85 transition hover:opacity-100"
                    style={{ color: text }}>
                    <span data-nav-icon="" className="inline-flex"><RailGlyph name={it.icon} label={it.label} size={16} /></span>
                    <span data-nav-label="">{it.label}</span>
                  </a>
                ))}
              </>
            ) : g.route ? (
              <a href={g.route} data-nav-item="" suppressHydrationWarning
                className="mb-0.5 flex items-center gap-2.5 rounded-full px-3 py-[7px] text-[13px] opacity-85 transition hover:opacity-100"
                style={{ color: text }}>
                <span data-nav-icon="" className="inline-flex"><RailGlyph name={g.icon} label={g.label} size={16} /></span>
                <span data-nav-label="">{g.label ?? g.route}</span>
              </a>
            ) : null}
          </div>
        ))}
      </div>
      {footer && (
        <div data-rail-footer="" className="mx-3 mb-4 flex items-center justify-between gap-2 rounded-[var(--radius)] px-2 py-2"
          style={{ background: pillBg }}>
          {footer}
        </div>
      )}
    </nav>
  );
}

/** Icon-only rail: 64px of pure glyphs — dense, technical, maximal canvas. */
function IconRail({ props, appName, footer, glyph }: { props: NavProps; appName: string; footer?: React.ReactNode; glyph?: string }) {
  const dark = railIsDark(props);
  const bg = props.bg ?? (dark ? "#101418" : "#ffffff");
  const text = props.text ?? (dark ? "#c7d2de" : "#334155");
  const accent = props.accent ?? "#5B8DEF";
  // THE GROUPS THE NAVIGATION AGENT DREW STAY GROUPS: a header glyph for a
  // group of pages, its children under it, a hairline and some air between
  // groups. Flattened, thirteen glyphs ran as one column (pcn4owv7, 2026-10-15).
  const leaf = (it: Sub, size: number) => (
    <a key={it.route} href={it.route} title={it.label} data-nav-item="" suppressHydrationWarning
      className="grid h-10 w-10 place-items-center rounded-[var(--radius)] opacity-75 transition hover:opacity-100"
      style={{ color: text }}>
      <span data-nav-icon="" className="inline-flex"><RailGlyph name={it.icon} label={it.label} size={size} /></span>
    </a>
  );
  return (
    <nav data-shell-nav="" data-tone={dark ? "dark" : "light"} data-shell-rail="" className="hidden h-full shrink-0 flex-col items-center overflow-y-auto md:flex"
      style={{ width: "var(--sk-nav-w, 64px)", background: bg, color: text,
               borderRight: dark ? "none" : "1px solid rgba(0,0,0,0.08)" }}>
      {/* 64px of rail. `BrandMark` caps the mark at its container, so a wide
          wordmark letterboxes into the width rather than pushing the rail
          open — legible at 64px in a way it is not at the 28px the
          hover-expand rail collapses to. */}
      <div className="mb-4 mt-4 flex w-full justify-center px-2">
        <ShellBrand appName={appName} height={36}>
          <ShellMonogram appName={appName} size={36} accent={accent} glyph={glyph} />
        </ShellBrand>
      </div>
      <div className="flex flex-1 flex-col items-center gap-1 pb-4">
        {props.groups.map((g, gi) => {
          const subs = (g.items || []).filter((it) => it.route);
          if (!g.route && subs.length === 0) return null;
          return (
            <div key={g.route || g.label || gi} data-nav-group="" className="flex flex-col items-center gap-1">
              {gi > 0 && <div aria-hidden="true" className="my-1.5 h-px w-6" style={{ background: "currentColor", opacity: 0.18 }} />}
              {g.route ? leaf({ label: g.label ?? g.route, route: g.route, icon: g.icon }, 18) : (
                <span title={g.label} data-nav-group-head="" aria-label={g.label}
                  className="grid h-7 w-10 place-items-center opacity-45" style={{ color: text }}>
                  <RailGlyph name={g.icon} label={g.label} size={14} />
                </span>
              )}
              {subs.map((it) => leaf(it, 18))}
            </div>
          );
        })}
      </div>
      {footer && <div data-rail-footer="" className="mb-4 flex flex-col items-center gap-2">{footer}</div>}
    </nav>
  );
}

/** DOCK — floating bottom-centre bar; content runs full-bleed above it.
 *  A structurally different nav pattern (not a rail, not a topbar). */
function DockNav({ props, appName, glyph }: { props: NavProps; appName: string; glyph?: string }) {
  const dark = railIsDark(props);
  const accent = props.accent ?? "#5B8DEF";
  const bg = props.bg ?? (dark ? "rgba(16,20,24,.92)" : "rgba(255,255,255,.94)");
  const text = props.text ?? (dark ? "#c7d2de" : "#334155");
  // Show EVERY page — never silently drop menu items. The dock scrolls
  // horizontally if there are more than fit (was `.slice(0, 8)`, which made
  // pages 9+ unreachable on dock-chrome apps).
  const items = flattenNav(props.groups);
  return (
    <nav data-shell-nav="" data-tone={dark ? "dark" : "light"} data-dock=""
      className="fixed bottom-4 left-1/2 z-40 flex max-w-[calc(100vw-1rem)] -translate-x-1/2 items-center gap-1 overflow-x-auto rounded-2xl px-2 py-1.5 shadow-2xl backdrop-blur"
      style={{ background: bg, color: text, border: "1px solid rgba(127,127,127,.18)" }}>
      <span className="mx-1.5 flex items-center text-[13px] font-bold tracking-tight"
        style={{ fontFamily: "var(--font-heading)" }}>
        <ShellBrand appName={appName} height={20}><ShellMonogram appName={appName} size={24} accent={accent} glyph={glyph} /></ShellBrand>
      </span>
      {items.map((it) => (
        <a key={it.route} href={it.route} data-nav-item="" suppressHydrationWarning title={it.label}
          className="flex flex-col items-center gap-0.5 rounded-xl px-2.5 py-1.5 opacity-80 transition hover:opacity-100"
          style={{ color: text }}>
          <span data-nav-icon="" className="inline-flex"><RailGlyph name={it.icon} label={it.label} size={17} /></span>
          <span data-nav-label="" className="text-[10px] leading-none">{it.label.split(" ")[0]}</span>
        </a>
      ))}
    </nav>
  );
}

/** WHAT THE APPLICATION SAYS IN ITS SHELL (`src/lib/app-hooks/shell.ts`):
 *  the parts of it closed to this person and the notices it has for them.
 *  Its flags, its maintenance and its release notes are the application's;
 *  the shell only shows them. A hook that throws, or none, says nothing. */
async function appSay(user: { id?: string; email?: string | null; role?: string } | undefined):
    Promise<{ closed: SayClosed[]; notices: SayNotice[] }> {
  const none = { closed: [] as SayClosed[], notices: [] as SayNotice[] };
  if (!user?.id) return none;
  try {
    const hooks: any = await import("@/lib/app-hooks/shell");
    if (typeof hooks?.shellFor !== "function") return none;
    const lang = (await cookies()).get("forge-lang")?.value ?? "";
    const out: any = await hooks.shellFor({ id: String(user.id), email: user.email ?? null, role: user.role ?? null }, { lang });
    const text = (v: unknown) => typeof v === "string" || (v != null && typeof v === "object");
    return {
      closed: (Array.isArray(out?.closed) ? out.closed : [])
        .filter((c: any) => c && typeof c.path === "string" && c.path.startsWith("/") && text(c.title)),
      notices: (Array.isArray(out?.notices) ? out.notices : [])
        .filter((n: any) => n && n.id != null && text(n.title)).map((n: any) => ({ ...n, id: String(n.id) })),
    };
  } catch (err) {
    console.warn("[app-hooks] shellFor could not answer; the shell says nothing of its own:", err);
    return none;
  }
}

export default async function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const session = await auth();
  if (!session) redirect("/login");
  // AT ANOTHER ORGANISATION'S ADDRESS: nothing of it, and where to go instead.
  const outside = (session.user as { outsideOrg?: string } | undefined)?.outsideOrg;
  if (outside) return <OutsideOrganisation userId={String((session.user as { id?: string }).id ?? "")} slug={outside} />;

  const navProps = await loadNavProps();
  const role = String((session.user as { role?: string } | undefined)?.role ?? "");
  const scoped = hasAudience(navProps.groups);
  navProps.groups = visibleTo(navProps.groups, role);
  const identity = await shellIdentity();
  // THE FRAME'S OWN CONTROLS. Rendered once, and placed where the frame has
  // room for them: a rail's footer, a top bar's right end, or — for the
  // chromes with neither — a row above the page. Floating over the page's
  // header they sat on top of its primary action.
  const chromeName = identity.chrome ?? "standard-rail";
  // A 64px RAIL HOLDS TWO CONTROLS. The organisation switch and the language
  // stacked into its foot clipped and truncated (pcn4owv7, 2026-10-15); in the
  // icon rail they live inside the account menu. THERE IS NO "Install app" HERE:
  // it sat in every app's menu, installable or not, and the owner did not want
  // it (2026-10-26). The browser's own install offer, and the /install page of an
  // app made as a PWA, are how a phone gets the app.
  const compact = chromeName === "icon-rail";
  const extras = (
    <>
      <OrgSwitcher />
      <LanguageSwitch />
    </>
  );
  const plansOnSale = await sellsPlans();
  const clusterFor = (photo?: AccountPhoto) => session?.user ? (
    <>
      {!compact && extras}
      <NotificationBell />
      <AccountMenu name={session.user.name} email={session.user.email} photo={photo}
                   role={(session.user as { role?: string }).role}
                   compact={compact} extras={compact ? extras : undefined} plans={plansOnSale} />
    </>
  ) : null;
  const cluster = clusterFor();
  const clusterInRail = ["wide-rail", "icon-rail", "right-rail", "floating-rail"].includes(chromeName);
  const clusterInBar = chromeName === "topbar" || identity.frame === "topbar";
  const caption = scoped && role ? role : undefined;
  const routeTree = await loadRouteTree();
  const screens = await loadScreens();
  // Every frame below renders `body` rather than `children` directly, so
  // the crumb lands above page content in all four shell shapes without
  // four copies of the same JSX.
  const say = await appSay(session.user as { id?: string; email?: string | null; role?: string } | undefined);
  const page = <AppSay closed={say.closed} notices={say.notices}>{children}</AppSay>;
  const mobileTabs = (await readMobileTabs()).filter(
    (t) => !t.roles?.length || t.roles.includes(String((session.user as { role?: string } | undefined)?.role ?? "")));
  const body = (
    <>
      {/* The frame's own row: where you are, and what the app told you. */}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1"><RouteBreadcrumb routes={routeTree} {...({ screens } as Record<string, unknown>)} /></div>
        {/* THE WAY TO A PLAN, where the app sells plans and this person may
            hold none (an app's sign-in from before plans never says). */}
        {plansOnSale && (session.user as { subscribed?: boolean } | undefined)?.subscribed !== true && <PlanPrompt />}
        {/* THE WAY OUT. Only the persona frame had one; every other app
            shipped with no way to sign out at all. */}
        {cluster && !clusterInRail && !clusterInBar && (
          <div className="flex shrink-0 items-center gap-2">{cluster}</div>
        )}
      </div>
      {page}
      {mobileTabs.length > 0 && (
        <>
          {/* Room under the last row for the bar, on a phone only. */}
          <div aria-hidden="true" className="h-20 md:hidden" />
          <React.Suspense fallback={null}>
            <MobileTabBar tabs={mobileTabs.map((t) => ({ label: t.label ?? t.route, route: t.route,
                                                        icon: <RailGlyph name={t.icon} label={t.label} size={20} /> }))} />
          </React.Suspense>
        </>
      )}
    </>
  );
  const appName = navProps.appName || "__APP_NAME__";

  // TOPBAR frame — chosen by the app's design identity (layout.navigation).
  // A structurally different shell, not just different paint.
  // Highlights the current destination in every rail/dock (server components
  // can't know the URL; this tiny tracker follows soft navigations too).
  // THE CURRENT PAGE IS LIT IN EVERY FRAME. The tracker ran once, as it was
  // parsed — before the frame it sits in front of existed — so it found no
  // item and nothing was ever lit; and it matched only the exact address, so
  // a record page under a destination lit nothing either. F&B's admin clicked
  // Menu Items and the rail stayed as it was (2026-10-02). Now: run when the
  // page is ready and on every navigation; the destination whose address is
  // the longest prefix of where you are is the one lit; the style is below.
  // It sets `data-active` and `aria-current` before React hydrates, so every
  // nav item says `suppressHydrationWarning`: without it each page logged a
  // hydration mismatch, and every trial of every page read as broken
  // (F&B live test, 2026-10-02).
  const activeTracker = `(function(){function m(){var path=location.pathname,here=path+location.search;var items=Array.prototype.slice.call(document.querySelectorAll("[data-nav-item]"));var best="";items.forEach(function(a){var h=a.getAttribute("href")||"";if(!h||h.charAt(0)!=="/")return;var bare=h.split("?")[0];var hit=h===here||bare===path||(bare!=="/"&&path.indexOf(bare+"/")===0);if(hit&&(h===here||bare.length>best.length))best=h===here?here:bare;});items.forEach(function(a){var h=a.getAttribute("href")||"";var on=!!best&&(h===best||(h.split("?")[0]===best&&!items.some(function(b){return b.getAttribute("href")===here})));a.setAttribute("data-active",String(on));if(on)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current");});}function soon(){m();setTimeout(m,0);}if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",soon);else soon();addEventListener("popstate",soon);var p=history.pushState;history.pushState=function(){p.apply(this,arguments);setTimeout(m,0)};var r=history.replaceState;history.replaceState=function(){r.apply(this,arguments);setTimeout(m,0)}})()`;
  const trackerTag = (
    <>
      <style dangerouslySetInnerHTML={{ __html: `[data-nav-item][data-active="true"]{opacity:1!important;background:hsl(var(--primary) / .14)!important;color:hsl(var(--primary))!important;font-weight:600}` +
        // ON A DARK RAIL THE LIT ENTRY IS LIGHT. Painted in the primary, it vanished
        // into Criterion's deep-purple rail — indigo on purple (kkb5mzo3, 2026-11-03).
        `[data-shell-nav][data-tone="dark"] [data-nav-item][data-active="true"]{background:rgba(255,255,255,.16)!important;color:#fff!important}` +
        SHELL_LOOK_CSS }} />
      <script dangerouslySetInnerHTML={{ __html: activeTracker }} />
    </>
  );
  // THE DESIGN'S OWN FRAME. A design built as drawn draws its sidebar and top
  // bar; they are converted once (`services/drawn`) and every page is shown in
  // them, with the application's notifications and account menu where the
  // drawing puts its bell. Without one, `DRAWN_SHELL` is false.
  if (DRAWN_SHELL) {
    // WHO IS SIGNED IN, as each shell's own read finds them: the drawing's
    // sample person and organisation stood in every sidebar (wzml1sa6).
    const shellData = await loadShell();
    // A PHONE IS DRAWN AS A PHONE FROM THE FIRST PAINT: the width this browser
    // last measured (`forge-phone`, written by useIsPhone), else a phone's user
    // agent. Guessed after mount, the shell swapped its frame for the phone
    // page and remounted the page — a redirecting page then threw React #310
    // (DITANS, 2026-12-10). See DrawnResponsive.
    const measured = (await cookies()).get("forge-phone")?.value;
    const asked = await headers();
    const phone = measured === "1" || measured === "0" ? measured === "1"
      : asked.get("sec-ch-ua-mobile") === "?1" || /Mobi|iPhone|iPod/i.test(asked.get("user-agent") ?? "");
    return (
      <ShellStateProvider>
        {trackerTag}
        <PhoneFirst phone={phone}>
        <DrawnShell controls={clusterFor(accountPhoto(shellData))} role={role} data={shellData}>{page}</DrawnShell>
        </PhoneFirst>
      </ShellStateProvider>
    );
  }
  // PB-6: persona-pills frame — the Claude-yoga-demo top-strip. When the
  // deterministic shell picker (services/shell_templates.select_frame) chose
  // "persona-pills" (i.e. 2-4 personas in nav-flow.personas, attached by
  // PB-4 when a product brief was synthesised), render a top pill switcher
  // instead of any sidebar/rail. If personas somehow arrive empty (defensive
  // — the picker shouldn't have chosen this frame in that case), fall
  // through to the normal branches below rather than shipping empty chrome.
  if (identity.frame === "persona-pills") {
    const personas = await readNavPersonas();
    if (personas.length >= 2) {
      // Session user initials feed the top-bar avatar. Falls back to "U"
      // in the client component when name/email are absent.
      const rawName = (session?.user?.name || session?.user?.email || "").trim();
      const userInitials = rawName
        ? rawName
            .split(/[\s@.]+/)
            .filter(Boolean)
            .slice(0, 2)
            .map((s) => s[0]!)
            .join("")
        : undefined;
      return (
        <ShellStateProvider>
          <AppNavigator>
            <div data-skin={identity.skin || undefined} {...shellLook(identity)} className="flex h-screen flex-col overflow-hidden bg-background">
              {trackerTag}
              <PersonaPillsNav
                personas={personas}
                appName={appName}
                id={identity}
                userInitials={userInitials}
                plans={plansOnSale}
              />
              <main data-shell-main className="min-h-0 flex-1 overflow-y-auto">
                <div className={frameClass(identity.density)}>{body}</div>
              </main>
            </div>
          </AppNavigator>
        </ShellStateProvider>
      );
    }
    // Personas array empty despite frame=persona-pills — fall through to
    // topbar (safer than an empty chrome header).
  }

  // The DNA's chrome choice is authoritative. It used to be checked only in
  // the branch BELOW, so `chrome: "topbar"` silently fell through to the
  // default sidebar — an app that chose a horizontal nav shipped a rail
  // identical to every other app's (verified live on two generations).
  if (identity.chrome === "topbar" || identity.frame === "topbar") {
    return (
      <ShellStateProvider>
        <AppNavigator>
          <div data-skin={identity.skin || undefined} {...shellLook(identity)} className="flex h-screen flex-col overflow-hidden bg-background">
            {trackerTag}
            {/* THE TOP BAR WEARS THE TONE TOO. It read only the old pipeline's
                design-spec paint, so every top-bar app (38 of 95 on disk,
                2026-12-31) drew one dark bar whatever its design's tone; the
                rails had the tone's paint from shell.json all along. */}
            <TopNav items={flattenNav(navProps.groups)} appName={appName} right={cluster}
              id={{ ...identity, ...(navProps.bg ? { bg: navProps.bg, text: navProps.text, mode: railIsDark(navProps) ? "dark" : "light" } : {}),
                       ...(navProps.accent ? { accent: navProps.accent } : {}) }} />
            <main data-shell-main className="min-h-0 flex-1 overflow-y-auto">
              <div className={frameClass(identity.density)}>{body}</div>
            </main>
          </div>
        </AppNavigator>
      </ShellStateProvider>
    );
  }

  // The shell CHROME — five structurally different navigation shells. The
  // choice was made by this app's design DNA; every branch is painted from the
  // app's own identity, so both structure AND surface differ per app.
  const chrome = identity.chrome ?? "standard-rail";
  const main = (
    <main data-shell-main className="flex-1 overflow-y-auto min-w-0 h-full">
      <div className={frameClass(identity.density)}>{body}</div>
    </main>
  );
  // Mobile navigation for the rail chromes (they are `hidden md:flex`, so they
  // vanish below 768px). Shown only below md; complements the desktop rail.
  const mobileNav = (
    <MobileNav
      appName={appName}
      items={flattenNav(navProps.groups)}
      bg={navProps.bg}
      text={navProps.text}
    />
  );
  let shell: React.ReactNode;
  if (chrome === "wide-rail") {
    shell = (
      <div className="flex h-screen flex-col overflow-hidden bg-background">
        {mobileNav}
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <WideRail props={navProps} appName={appName} caption={caption} footer={cluster} glyph={markGlyph(identity)} />{main}
        </div>
      </div>
    );
  } else if (chrome === "icon-rail") {
    shell = (
      <div className="flex h-screen flex-col overflow-hidden bg-background">
        {mobileNav}
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <IconRail props={navProps} appName={appName} footer={cluster} glyph={markGlyph(identity)} />{main}
        </div>
      </div>
    );
  } else if (chrome === "dock") {
    // No rail at all — a floating bottom dock; content runs full-bleed.
    shell = (
      <div className="relative h-screen overflow-hidden bg-background">
        <main data-shell-main className="h-full overflow-y-auto pb-24">
          <div className={frameClass(identity.density)}>{body}</div>
        </main>
        {/* A phone has the tab bar; two bottom bars would overlap. */}
        <div className={mobileTabs.length ? "hidden md:block" : undefined}>
          <DockNav props={navProps} appName={appName} glyph={markGlyph(identity)} />
        </div>
      </div>
    );
  } else if (chrome === "right-rail") {
    // Navigation on the RIGHT — content leads, nav follows. One more axis on
    // which two apps can be spatially different products.
    shell = (
      <div className="flex h-screen flex-col overflow-hidden bg-background">
        {mobileNav}
        <div className="flex min-h-0 flex-1 flex-row-reverse overflow-hidden">
          <WideRail props={navProps} appName={appName} caption={caption} footer={cluster} glyph={markGlyph(identity)} />{main}
        </div>
      </div>
    );
  } else if (chrome === "floating-rail") {
    // The rail floats detached from the viewport edge — card-like, elevated.
    shell = (
      <div className="flex h-screen flex-col overflow-hidden bg-background">
        {mobileNav}
        <div className="flex min-h-0 flex-1 gap-1 overflow-hidden p-3">
          <div className="hidden overflow-hidden rounded-2xl shadow-xl md:block">
            <WideRail props={navProps} appName={appName} caption={caption} footer={cluster} glyph={markGlyph(identity)} />
          </div>
          {main}
        </div>
      </div>
    );
  } else {
    // standard-rail: the classic hover-expand SideNav.
    shell = (
      <div className="flex h-screen overflow-hidden bg-background">
        {/* Each destination's icon drawn here, where any icon the Blueprint
            names resolves; the library's own list is short on purpose. */}
        <SideNav {...navProps} appName={appName}
          groups={navProps.groups.map((g) => ({
            ...g, glyph: <RailGlyph name={g.icon} label={g.label} size={20} />,
            items: g.items?.map((it) => ({ ...it, glyph: <RailGlyph name={it.icon} label={it.label} size={17} /> })),
          }))} />
        {main}
      </div>
    );
  }

  return (
    <ShellStateProvider>
      {/* AppNavigator makes schema-driven navigation soft AND hosts the routed
          modal overlay: navigations to /[entity]/new, /[entity]/[id], and
          /[entity]/[id]/edit open as a Dialog/Drawer over the current page
          (URL-synced via history) instead of a full-page navigation. */}
      <AppNavigator><div data-skin={identity.skin || undefined} {...shellLook(identity)} className="contents">{trackerTag}{shell}</div></AppNavigator>
    </ShellStateProvider>
  );
}
