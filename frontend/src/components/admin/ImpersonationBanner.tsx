"use client";

import { useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { ShieldAlert } from "lucide-react";
import { useAuthStore } from "@/stores/auth";

/**
 * Shown on every page while a super admin is acting as a person — the
 * person's own organisation pages are where it matters, so it lives in
 * the providers, not in the cockpit's layout.
 *
 * The org and cockpit frames are pinned to the window, so a bar in the flow
 * was drawn over their tops and hid each page's header and tabs. The bar is
 * pinned above them instead and says its height in `--impersonation-bar`,
 * which the frames start below.
 */
const BAR = "--impersonation-bar";
export function ImpersonationBanner() {
  const user = useAuthStore((s) => s.user);
  const endImpersonation = useAuthStore((s) => s.endImpersonation);
  const router = useRouter();
  const queryClient = useQueryClient();
  const bar = useRef<HTMLDivElement>(null);
  const shown = !!user?.impersonated_by;

  useEffect(() => {
    const root = document.documentElement;
    const el = bar.current;
    if (!shown || !el) { root.style.removeProperty(BAR); return; }
    const say = () => root.style.setProperty(BAR, `${el.offsetHeight}px`);
    say();
    // The words wrap onto two lines on a phone, and back when it turns.
    const watch = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(say);
    watch?.observe(el);
    return () => { watch?.disconnect(); root.style.removeProperty(BAR); };
  }, [shown]);

  if (!user?.impersonated_by) return null;

  async function back() {
    await endImpersonation();
    queryClient.clear();
    router.push("/admin/people");
  }

  return (
    <div ref={bar} className="fixed inset-x-0 top-0 z-[60] flex items-center justify-between gap-3 bg-amber-500 px-4 py-2 text-sm text-amber-950">
      <span className="flex items-center gap-2">
        <ShieldAlert className="h-4 w-4" />
        Viewing as <strong>{user.email}</strong> — every change is recorded under {user.impersonated_by.email}.
      </span>
      <button onClick={back} className="rounded-md bg-amber-950 px-3 py-1 text-xs font-medium text-amber-50 hover:bg-amber-900">
        Return to cockpit
      </button>
    </div>
  );
}
