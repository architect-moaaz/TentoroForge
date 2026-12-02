---
name: interface-polish
description: How every control in this application feels to use — its states, its motion and the small details that make software feel made. Read by the kit engineer (who builds the parts) and the UI engineer (who builds the pages).
source: distilled from emilkowalski/skills (MIT) — emil-design-eng, animate, review-animations; see backend/skills/vendor/emil-kowalski/SOURCE.md
---

The details no one names are the ones people feel. One of them is invisible; thirty of them, done the
same way on every part, are the difference between a product and a template.

## Every control answers

- **Pressed.** A `<button>` already presses (the app's global style scales it a little on `:active`).
  Anything else a person presses — a card or a row that opens, a tile that is a link — gets the same:
  `active:scale-[0.98]` with `transition-transform`. Subtle: 0.97–0.99, never less.
- **Hovered, only where it informs.** A row or card that opens lifts or tints on hover
  (`hover:shadow-md`, `hover:bg-muted/60`); static content does not react. Hover only exists on a real
  pointer here, so NOTHING may be reachable only by hovering — a phone cannot hover. An action that
  appears on hover must also be there, quieter, without it.
- **Focused.** Every control shows a visible focus ring from the keyboard:
  `focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2`.
  Never remove focus without replacing it.
- **Selected, disabled, busy.** A selected row reads selected at a glance (a tint and a weighted edge,
  not colour alone); a disabled control says why nearby; a button that is working shows it (a spinner in
  place, the label kept, the width unchanged) and cannot be pressed twice.

## Motion: decide in this order

1. **Should it move at all?** How often is it seen? Something done many times a day — typing, keyboard
   shortcuts, switching tabs, opening a menu from the keyboard — does not animate. Hover and list
   navigation barely do. Dialogs, drawers, toasts and panels animate. A first-time moment may delight.
2. **Why does it move?** Name the purpose: it keeps space consistent (a drawer leaves the way it came),
   it shows a state changed, it confirms a press, or it stops something appearing from nowhere. "It looks
   nice" on something seen often is a no.
3. **What moves?** Only `transform` and `opacity` (and colour). Never animate width, height, margin,
   padding, top or left. Name the property: `transition-colors`, `transition-shadow`,
   `transition-transform`, `transition-opacity` — never `transition-all`.
4. **How?** The design owns the timing: `duration-fast` for a press, a hover or a tooltip,
   `duration-normal` for a dropdown, a panel or an expanding row; the plain `transition` utilities already
   carry them. The easing is the design's (`ease-design`, also the default). Something entering or
   leaving eases OUT — it starts fast; never `ease-in` on interface motion. Nothing on the page takes
   longer than about 300ms except a dialog, drawer or sheet.
5. **From where?** A popover, menu or tooltip grows from its trigger, not its centre (Radix gives the
   origin: `origin-[--radix-popover-content-transform-origin]`, and the same for dropdown and tooltip); a
   dialog stays centred. Nothing appears from nothing: start at `scale-95 opacity-0`, never `scale-0`.
6. **Leaving is quicker than arriving** (enter at normal, exit at fast). A press can be slow where the
   person is deciding (hold to confirm); the release always snaps back.
7. **Together.** When several things arrive at once, one entrance per container and a short stagger
   (30–80ms, a few items) — never everything at once, never a long cascade, never blocking the click.

Something that can be triggered again before it finishes (a toggle, a toast, a row expanding) uses a
CSS transition, which picks up from where it is; `motion/react` is for presence (`AnimatePresence`, a
panel sliding in and out) and for anything dragged.

**The application's motion level decides how much of this exists.** `none`: nothing moves — no
transitions you add, no entrances. `subtle`: state changes only (press, hover, open and close), no
entrances. `expressive`: entrances and a short stagger are welcome where a page leads.

**Reduced motion is gentler, not nothing.** Keep opacity and colour, drop movement:
`motion-reduce:transform-none motion-reduce:transition-opacity`, or `useReducedMotion()` from
`motion/react` to give a sliding panel a fade instead.

## The details that compound

- **Numbers line up.** Anything compared down a column, counting up, or changing while watched uses
  `tabular-nums`; amounts right-align in tables.
- **Loading looks like the result.** A skeleton has the shape of what will arrive, so nothing jumps when
  it does; a spinner never pushes content about.
- **One way to do each thing.** The same control looks and moves the same on every page: one press, one
  hover, one focus ring, one way a panel opens. A part decides it once and every page inherits it.
- **Feedback is immediate.** Something visible happens on every press within a frame — even when the
  work behind it takes a second (the toast, the disabled button, the row already marked).
