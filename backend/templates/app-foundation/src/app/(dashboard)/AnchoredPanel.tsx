"use client";
// A PANEL THAT OPENS FROM A BUTTON AND STAYS ON THE SCREEN — the account menu
// and the bell's panel, wherever the frame puts them.
//
// Both opened downward and lined up with their button's right edge, which is
// right for a top bar and wrong for the foot of a side rail: at the bottom of
// NGage's rail the account menu opened below the screen and past its left edge,
// and the rail's own scrolling clipped what was left to a blank box (6syqqixq,
// 2026-12-04). So a panel is placed against the WINDOW, from where its button
// actually is: below it when there is room, above it when there is more room
// there; lined up with the button's right edge, its left edge in a left rail,
// and always held inside the window; as tall as the space allows and scrolling
// beyond it. It is drawn on the page's own top layer (a portal into <body>), so
// no frame that scrolls or clips can cut it.

import * as React from "react";
import { createPortal } from "react-dom";

import { place, type Place } from "./anchorPlace";

export function AnchoredPanel({ anchor, panelRef, width, className, children, ...rest }: {
  anchor: React.RefObject<HTMLElement | null>;
  panelRef: React.RefObject<HTMLDivElement | null>;
  /** The panel's preferred width in px; never wider than the window allows. */
  width: number;
  className?: string;
  children: React.ReactNode;
} & Omit<React.HTMLAttributes<HTMLDivElement>, "className" | "style" | "children">) {
  const [where, setWhere] = React.useState<Place | null>(null);
  const measure = React.useCallback(() => {
    const a = anchor.current;
    if (!a) return;
    const height = panelRef.current?.scrollHeight ?? 320;
    setWhere(place(a.getBoundingClientRect(), { width, height },
                   { width: window.innerWidth, height: window.innerHeight }));
  }, [anchor, panelRef, width]);
  React.useLayoutEffect(() => {
    measure();
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);       // a scrolling rail moves the button
    return () => { window.removeEventListener("resize", measure); window.removeEventListener("scroll", measure, true); };
  }, [measure]);
  // Measured once more after the first paint, now that the panel's own height is known.
  React.useEffect(() => { const t = window.requestAnimationFrame(measure); return () => window.cancelAnimationFrame(t); }, [measure]);
  if (typeof document === "undefined") return null;
  return createPortal(
    <div ref={panelRef} {...rest} data-anchored-panel=""
      className={"fixed z-[60] overflow-y-auto " + (className ?? "")}
      style={where
        ? { top: where.top, bottom: where.bottom, left: where.left, width: where.width, maxHeight: where.maxHeight }
        : { visibility: "hidden", top: 0, left: 0, width }}>
      {children}
    </div>,
    document.body,
  );
}
