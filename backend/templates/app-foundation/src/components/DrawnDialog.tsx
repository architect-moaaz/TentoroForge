"use client";
import * as React from "react";

/**
 * A DIALOG FROM THE DESIGN, SHOWN OVER ITS PAGE. A design draws a dialog as its
 * own frame — the card — opened over the page it belongs to (`pages[].frames`,
 * `as: "dialog"`). The card is the drawing's (`./parts/<View>`); this is only
 * what every dialog needs around it and a drawing does not draw as such: the
 * dimmed page behind it, the card centred and scrollable, and closing on Escape
 * or a press outside the card. A page's view shows it with no markup of its own:
 *
 *   {open && <DrawnDialog width={560} onClose={() => setOpen(false)}><DiscussTermsContent … /></DrawnDialog>}
 */
export function DrawnDialog({ width, onClose, children }: {
  /** The card's drawn width, in pixels. */
  width: number;
  onClose: () => void;
  children: React.ReactNode;
}) {
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", onKey);
    const before = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = before;
    };
  }, [onClose]);
  return (
    <div role="dialog" aria-modal="true" className="fixed inset-0 z-50 overflow-y-auto"
         style={{ background: "rgba(15,20,31,0.48)" }}
         onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="mx-auto max-w-[calc(100vw-32px)]" style={{ width, marginTop: 48, marginBottom: 40 }}>
        {children}
      </div>
    </div>
  );
}
