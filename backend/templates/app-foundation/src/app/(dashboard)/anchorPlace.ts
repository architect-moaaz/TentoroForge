// Where a panel opened from a button goes, so it stays on the screen (AnchoredPanel).
// Pure arithmetic over the button's box, the panel's size and the window's size.

const GAP = 8;      // between the button and the panel
const EDGE = 8;     // kept clear of the window's edges

export type Place = { top?: number; bottom?: number; left: number; width: number; maxHeight: number };

export function place(anchor: DOMRect, panel: { width: number; height: number },
                      view: { width: number; height: number }): Place {
  const width = Math.min(panel.width, view.width - EDGE * 2);
  const below = view.height - anchor.bottom - GAP - EDGE;
  const above = anchor.top - GAP - EDGE;
  const down = panel.height <= below || below >= above;
  // A button in the left half (a left rail) opens rightward from its left edge;
  // one in the right half (a top bar's corner) lines up with its right edge.
  const fromLeft = anchor.left + anchor.width / 2 < view.width / 2;
  const wanted = fromLeft ? anchor.left : anchor.right - width;
  const left = Math.max(EDGE, Math.min(wanted, view.width - width - EDGE));
  return down
    ? { top: anchor.bottom + GAP, left, width, maxHeight: Math.max(120, below) }
    : { bottom: view.height - anchor.top + GAP, left, width, maxHeight: Math.max(120, above) };
}
