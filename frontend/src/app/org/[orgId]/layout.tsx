"use client";

import { use, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import {
  LayoutDashboard,
  Users,
  Building2,
  Network,
  Shield,
  UsersRound,
  Settings,
  ChevronLeft,
  Upload,
  FolderOpen,
  LayoutTemplate,
  Sparkles,
  Globe,
  LogOut,
  PencilRuler,
  ShieldCheck,
  KeyRound,
  Lock,
  Database,
  Menu,
  X,
} from "lucide-react";
import { NotificationBell } from "@/components/NotificationBell";
import { AuthGuard } from "@/components/auth-guard";
import { useAuthStore } from "@/stores/auth";
import { api } from "@/lib/api";
import { useMyPlace } from "@/components/org/useMyPlace";
import { useOrgFeatures, type FeatureKey } from "@/lib/features";
import { LockBadge, LockedPanel, explainLock } from "@/components/features/Locked";

interface Org {
  id: string;
  name: string;
  slug: string;
}

interface NavItem {
  href: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  /** When true, href is used as-is (not org-prefixed). Used for top-level
   *  routes like /editor that aren't scoped to an org. */
  external?: boolean;
  /** The platform feature this item belongs to; locked when the organisation lacks it. */
  feature?: FeatureKey;
}

interface NavGroup {
  label?: string;
  items: NavItem[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    items: [
      { href: "", label: "Dashboard", icon: LayoutDashboard },
      { href: "/portal", label: "Portal", icon: Globe, feature: "portal" },
    ],
  },
  {
    label: "BUILD",
    items: [
      { href: "/projects", label: "Projects", icon: FolderOpen },
      { href: "/drafts-room", label: "Drafts Room", icon: PencilRuler, feature: "drafts_room" },
      { href: "/discover", label: "Discover", icon: Sparkles, feature: "discover" },
      { href: "/templates", label: "Templates", icon: LayoutTemplate, feature: "templates" },
    ],
  },
  {
    label: "DATA",
    items: [
      { href: "/data-studio", label: "Data Studio", icon: Database, feature: "data_studio" },
    ],
  },
  {
    label: "ORGANIZATION",
    items: [
      { href: "/people", label: "People", icon: Users },
      { href: "/departments", label: "Departments", icon: Building2 },
      { href: "/teams", label: "Teams", icon: UsersRound },
      { href: "/org-chart", label: "Org Chart", icon: Network },
      { href: "/roles", label: "Roles", icon: Shield },
      { href: "/groups", label: "Groups", icon: UsersRound },
      { href: "/app-access", label: "App access", icon: Lock },
    ],
  },
  {
    items: [
      { href: "/import", label: "Import", icon: Upload },
      { href: "/settings", label: "Settings", icon: Settings },
    ],
  },
];

function OrgLayout({
  children,
  orgId,
}: {
  children: React.ReactNode;
  orgId: string;
}) {
  const pathname = usePathname();
  const { user, logout } = useAuthStore();
  const features = useOrgFeatures(orgId);
  // Requests to open an app that wait for an admin.
  const { waiting } = useMyPlace(orgId);
  // The feature behind the page in view, when the organisation lacks it.
  const lockedHere = NAV_GROUPS.flatMap((g) => g.items).find(
    (it) => it.feature && it.href && pathname.startsWith(`/org/${orgId}${it.href}`) && !features.allowed(it.feature),
  );

  const { data: org } = useQuery({
    queryKey: ["org", orgId],
    queryFn: () => api.get<Org>(`/api/orgs/${orgId}`),
  });

  const initials = user?.email
    ? user.email.charAt(0).toUpperCase()
    : "?";

  // ON A PHONE THE SIDEBAR IS A DRAWER. Open, it took ~220px of a 375px screen and
  // left every org page a strip (2026-12-09). Below `md` it slides in from a menu
  // button and closes on a page change, Escape, a tap outside or its own button.
  const [navOpen, setNavOpen] = useState(false);
  const menuButton = useRef<HTMLButtonElement>(null);
  const drawer = useRef<HTMLElement>(null);
  useEffect(() => { setNavOpen(false); }, [pathname]);
  useEffect(() => {
    if (!navOpen) return;
    // a frame later: until then the drawer is still hidden and cannot take focus
    const frame = requestAnimationFrame(() => drawer.current?.querySelector<HTMLElement>("nav a, nav button")?.focus());
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") setNavOpen(false); };
    window.addEventListener("keydown", key);
    return () => { cancelAnimationFrame(frame); window.removeEventListener("keydown", key); menuButton.current?.focus(); };
  }, [navOpen]);

  return (
    // THE FRAME IS THE WINDOW, AND IT NEVER SCROLLS. It was `h-screen` with
    // nothing clipped, so anything inside that reached past the window — an
    // absolutely placed element, a focused field, a long review — made the
    // DOCUMENT scrollable: scrolling at the bottom slid the whole app up and
    // left white below it (forge-v3, 2026-10-09). Pinned to the viewport and
    // clipped (`clip`, not `hidden`: a hidden box can still be scrolled by
    // focus or scrollIntoView), every page scrolls inside `main` instead.
    // Its top sits below the "Viewing as" bar while one shows: pinned at 0 the
    // bar covered the page's own header and tabs (forge-v3, 2026-12-27).
    <div className="fixed inset-x-0 bottom-0 top-[var(--impersonation-bar,0px)] flex flex-col overflow-clip bg-slate-50 md:flex-row dark:bg-slate-950">
      {/* On a phone: a slim bar with the menu */}
      <div className="flex shrink-0 items-center gap-2 border-b border-slate-200/80 bg-white px-3 py-2 md:hidden dark:border-slate-800 dark:bg-slate-900">
        <button
          ref={menuButton}
          type="button"
          onClick={() => setNavOpen(true)}
          aria-expanded={navOpen}
          aria-controls="org-sidebar"
          aria-label="Open the menu"
          className="flex h-9 w-9 items-center justify-center rounded-lg text-slate-600 hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 dark:text-slate-300 dark:hover:bg-slate-800"
        >
          <Menu className="h-5 w-5" />
        </button>
        <p className="min-w-0 flex-1 truncate text-sm font-semibold text-slate-900 dark:text-white">{org?.name || "..."}</p>
      </div>
      {navOpen && (
        <div aria-hidden="true" onClick={() => setNavOpen(false)} className="fixed inset-0 z-40 bg-slate-900/40 md:hidden" />
      )}
      {/* Sidebar: always there from md up; a drawer below it */}
      <aside
        id="org-sidebar"
        ref={drawer}
        aria-label="Organisation menu"
        className={`flex flex-col bg-white border-r border-slate-200/80 dark:bg-slate-900 dark:border-slate-800
          max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:z-50 max-md:w-[min(280px,85vw)]
          md:w-[220px] md:shrink-0 ${navOpen
            // shown at once (so it can take focus), hidden only once it has slid away
            ? "max-md:translate-x-0 max-md:shadow-2xl max-md:[transition:transform_200ms_ease-out,visibility_0s]"
            : "max-md:invisible max-md:-translate-x-full max-md:[transition:transform_200ms_ease-in,visibility_0s_200ms]"}`}
      >
        {/* Org header */}
        <div className="flex items-center gap-2.5 px-4 py-4 border-b border-slate-100 dark:border-slate-800">
          <Link
            href="/"
            className="flex h-7 w-7 items-center justify-center rounded-md text-slate-400 hover:bg-slate-100 hover:text-slate-600 transition-colors dark:hover:bg-slate-800"
          >
            <ChevronLeft className="h-4 w-4" />
          </Link>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold text-slate-900 dark:text-white">
              {org?.name || "..."}
            </p>
            <p className="truncate text-[11px] text-slate-400">
              /{org?.slug}
            </p>
          </div>
          <button
            type="button"
            onClick={() => setNavOpen(false)}
            aria-label="Close the menu"
            className="flex h-8 w-8 items-center justify-center rounded-md text-slate-400 hover:bg-slate-100 hover:text-slate-600 md:hidden dark:hover:bg-slate-800"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Navigation */}
        <nav className="flex-1 overflow-y-auto px-3 py-3">
          {NAV_GROUPS.map((group, gi) => (
            <div key={gi} className={gi > 0 ? "mt-5" : ""}>
              {group.label && (
                <p className="mb-2 px-2 text-[10px] font-semibold uppercase tracking-widest text-slate-400 dark:text-slate-500">
                  {group.label}
                </p>
              )}
              <div className="space-y-0.5">
                {group.items.map(({ href, label, icon: Icon, external, feature }) => {
                  const fullHref = external ? href : `/org/${orgId}${href}`;
                  if (feature && !features.allowed(feature)) {
                    return (
                      <button
                        key={href}
                        type="button"
                        onClick={() => explainLock(features.nameOf(feature))}
                        aria-disabled="true"
                        data-locked={feature}
                        className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-[7px] text-[13px] text-slate-400 hover:bg-slate-50 dark:text-slate-500 dark:hover:bg-slate-800/60"
                      >
                        <Icon className="h-[15px] w-[15px] text-slate-300" />
                        {label}
                        <LockBadge className="ml-auto" />
                      </button>
                    );
                  }
                  const isActive =
                    href === ""
                      ? pathname === fullHref
                      : pathname.startsWith(fullHref);

                  return (
                    <Link
                      key={href}
                      href={fullHref}
                      className={`flex items-center gap-2.5 rounded-lg px-2.5 py-[7px] text-[13px] transition-all duration-150 ${
                        isActive
                          ? "bg-brand-900 text-white font-medium shadow-sm"
                          : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-white"
                      }`}
                    >
                      <Icon className={`h-[15px] w-[15px] ${isActive ? "text-white" : "text-slate-400"}`} />
                      {label}
                      {href === "/app-access" && waiting > 0 && (
                        <span aria-label={`${waiting} waiting`} className="ml-auto flex h-4 min-w-4 items-center justify-center rounded-full bg-rose-600 px-1 text-[10px] font-semibold text-white">
                          {waiting > 99 ? "99+" : waiting}
                        </span>
                      )}
                    </Link>
                  );
                })}
              </div>
            </div>
          ))}
        </nav>

        {/* User footer */}
        <div className="border-t border-slate-100 px-3 py-3 dark:border-slate-800">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-slate-100 text-xs font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
              {initials}
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs font-medium text-slate-700 dark:text-slate-300">
                {user?.email?.split("@")[0]}
              </p>
              <p className="truncate text-[10px] text-slate-400">
                {user?.email}
              </p>
            </div>
            <NotificationBell />
            {user?.platform_role === "super_admin" && !user.impersonated_by && (
              <Link
                href="/admin"
                className="flex h-7 w-7 items-center justify-center rounded-md text-slate-400 hover:bg-slate-100 hover:text-slate-600 transition-colors dark:hover:bg-slate-800"
                title="Platform cockpit"
              >
                <ShieldCheck className="h-3.5 w-3.5" />
              </Link>
            )}
            <Link
              href="/account/security"
              className="flex h-7 w-7 items-center justify-center rounded-md text-slate-400 hover:bg-slate-100 hover:text-slate-600 transition-colors dark:hover:bg-slate-800"
              title="Two-step sign-in"
            >
              <KeyRound className="h-3.5 w-3.5" />
            </Link>
            <button
              onClick={logout}
              className="flex h-7 w-7 items-center justify-center rounded-md text-slate-400 hover:bg-slate-100 hover:text-slate-600 transition-colors dark:hover:bg-slate-800"
              title="Sign out"
            >
              <LogOut className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </aside>

      {/* Main content */}
      <main className="min-h-0 min-w-0 flex-1 overflow-y-auto">{lockedHere ? <LockedPanel name={features.nameOf(lockedHere.feature!)} /> : children}</main>
    </div>
  );
}

export default function OrgLayoutWrapper({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = use(params);
  return (
    <AuthGuard>
      {ORG_ID.test(orgId) ? <OrgLayout orgId={orgId}>{children}</OrgLayout> : <OrgBySlug slug={orgId} />}
    </AuthGuard>
  );
}

const ORG_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// AN ORGANISATION CAN BE OPENED BY ITS SHORT NAME. The sidebar shows "/acme-1a2b"
// under the name, so people type /org/acme-1a2b/…, but every org API takes the id:
// the page asked /api/orgs/acme-1a2b, got a 422, and Data Studio said "Not copied
// yet" over data that was there (2026-12-23). The short name is looked up among the
// person's own organisations and the same page opens under the id.
function OrgBySlug({ slug }: { slug: string }) {
  const router = useRouter();
  const pathname = usePathname();
  const { data: orgs, isError } = useQuery({
    queryKey: ["orgs"],
    queryFn: () => api.get<Org[]>("/api/orgs"),
  });
  const found = orgs?.find((o) => o.slug.toLowerCase() === slug.toLowerCase());
  useEffect(() => {
    if (!found) return;
    const rest = pathname.slice(`/org/${slug}`.length);
    router.replace(`/org/${found.id}${rest}${window.location.search}${window.location.hash}`);
  }, [found, pathname, slug, router]);
  if (found || (!orgs && !isError)) return <div className="p-8 text-sm text-gray-500">Opening the organisation…</div>;
  return (
    <div className="p-8 text-sm text-gray-700">
      You are not in an organisation called “{slug}”. <Link href="/" className="font-medium text-indigo-600 hover:underline">See your organisations</Link>
    </div>
  );
}
