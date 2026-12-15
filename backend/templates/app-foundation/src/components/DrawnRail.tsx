// The design draws no sidebar to work from: the application's own rails draw it.
// A server module: the layout reads DRAWN_RAIL as the value it is. The drawing
// projector (`services/drawn`) overwrites this file when the design's sidebar was
// cut into a working menu; until then the layout never picks the "drawn-rail"
// chrome, and if a stale design-dna names it, falls back to the standard rail.
import * as React from "react";

export const DRAWN_RAIL = false;

/** One entry of the application's own menu: a link, or a group with links in it. */
export type RailItem = { label: string; route: string; icon?: string };
export type RailGroup = { label?: string; icon?: string; route?: string; items?: RailItem[] };

/** Where you are, in the menu's words — none without a drawn menu. */
export function railTrail(_path: string): string {
  return "";
}

export default function DrawnRail(_props: {
  groups: RailGroup[]; appName: string; caption?: string; role?: string; footer?: React.ReactNode;
}) {
  return null;
}
