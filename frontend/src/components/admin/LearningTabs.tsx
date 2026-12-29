"use client";

// The Learning view's own pages, one row of tabs above each.
import Link from "next/link";
import { usePathname } from "next/navigation";

const TABS = [
  { href: "/admin/learning", label: "Overview", exact: true },
  { href: "/admin/learning/patterns", label: "Patterns" },
  { href: "/admin/learning/lessons", label: "Lessons" },
  { href: "/admin/learning/reviewer", label: "Reviewer" },
  { href: "/admin/learning/replay", label: "Replay" },
  { href: "/admin/learning/map", label: "Knowledge map" },
  { href: "/admin/learning/rollout", label: "Rollout" },
  { href: "/admin/learning/experiments", label: "Experiments" },
  { href: "/admin/learning/smith", label: "Smith" },
  { href: "/admin/learning/requirements", label: "Requirements" },
  { href: "/admin/learning/changelog", label: "Changelog" },
];

export function LearningTabs() {
  const path = usePathname() ?? "";
  return (
    <nav className="flex flex-wrap gap-1 border-b" aria-label="Learning">
      {TABS.map((t) => {
        const on = t.exact ? path === t.href : path.startsWith(t.href);
        return (
          <Link key={t.href} href={t.href} aria-current={on ? "page" : undefined}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${on ? "border-slate-900 font-medium dark:border-white" : "border-transparent text-slate-500 hover:text-slate-800"}`}>
            {t.label}
          </Link>
        );
      })}
    </nav>
  );
}
