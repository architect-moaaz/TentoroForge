---
name: no-slop
description: The tells that make an interface look machine-made, and what a designer does instead — quiet chrome, one rich moment per screen, a spacing and type rhythm someone chose, copy in the product's own words. Read by the art director, the design-system author, the kit engineer, the UI engineer and Smith.
source: distilled from heydamir/unslop (CC BY 4.0, by Damir Sokolovsky) and pbakaus/impeccable (Apache-2.0); see backend/skills/vendor/unslop/SOURCE.md and backend/skills/vendor/impeccable/SOURCE.md
---

Generated interfaces fail in the same predictable ways: every surface glows, every label has an
emoji, spacing is whatever was typed that day, and the copy shouts. A screen with none of those faults
can still be a template, and a template is the next failure. The aim is a screen only this product
could have.

The difference between slop and craft is where the richness goes. Slop spreads colour and effect
over the chrome: backgrounds, buttons, borders, labels. Craft keeps the chrome quiet and spends the
richness on one or two moments of content that a person remembers: the leading figure, a chart whose
colours each mean a series, the record's photograph, the product's own object.

## One rich moment, quiet chrome

- Each screen has ONE element that carries the colour and the craft. The rhythm's `lead` is that
  moment; everything around it uses the neutrals and the primary, and nothing competes with it.
- Navigation, buttons, headers and table chrome stay quiet: surface steps (`bg-background`, `bg-card`,
  `bg-muted`), hairlines (`border`), the primary only where it marks the main action, the selection
  and the one figure that matters. The accent covers a few percent of the screen, not every card.
- When everything is highlighted nothing is. If three things on a screen are the primary colour,
  two of them are wrong.

## Surfaces and colour

- Never gradient text, in a heading, a number or a name. Weight and size carry emphasis.
- No coloured glows, halos or zero-offset coloured shadows; no radial colour washes or blurred blobs
  behind content; no glass panels as decoration. Depth comes from surface steps and a hairline, or a
  soft shadow with an offset (`shadow-sm` for small things, `shadow-md`/`shadow-lg` for what floats).
- No hard offset shadows (`shadow-[4px_4px_0]`) unless the direction is deliberately brutalist.
- Neutrals have a temperature: tinted toward the product's world (warm for paper, food, craft and
  people; cool for night, water and instruments) at very low saturation, so a surface never reads as
  a colour of its own. Five near-identical tints of one hue for text is no hierarchy: three text roles
  (`text-foreground`, a secondary, `text-muted-foreground`) from one ramp.
- No purple-to-blue or violet-to-pink unless that really is the brand. Without a brand colour, take
  one from the product's world.
- Light or dark is chosen from where the product is used (who, where, what light), not from its
  category.
- Contrast: body and placeholder text 4.5:1 or more, large text 3:1. Secondary text on a coloured
  surface is tinted from that surface's foreground, never plain grey.

## Spacing and shape

- Every gap is a step of the scale (4, 8, 12, 16, 24, 32, 48, 64): no `mt-[13px]`. Tight inside a
  group, generous between groups, more space above a heading than below it.
- One row height and one gap per list; one padding across sibling cards; balanced space above and
  below a section.
- Radius by size: a tag or keycap tighter than a row or input, a row tighter than a card, a card
  tighter than a panel. Nested corners: inner radius = outer radius − padding, never below 4px. Not
  every element a full pill.
- Never a card inside a card. Never a grid of identical icon + heading + line cards as the structure
  of a page: vary widths, lead with one main block, and let a list be a list.

## Type and numbers

- Few sizes, from the design's ramp (`text-h1` … `text-micro`), and few weights. Hierarchy comes from
  size and space first. Heavy weights belong to the one statement that carries a screen, not to every
  title.
- A small label above a title is there only to say where the person is (the section, the parent
  record). A decorative category word over a heading ("OVERVIEW", "FEATURES") is deleted. Uppercase
  with wide tracking belongs to `text-label` alone; never to a heading or a sentence.
- No section numbers (01 / 02 / 03) unless the order is information the person needs.
- Body text runs 65–75 characters wide (`max-w-prose`). No negative tracking on small text.
- Numbers in one format per screen, `tabular-nums` where they are compared, a change always against
  something ("+12% vs last month", never "+12%!!"). Monospace is for code, data and measurements, never
  a costume for "technical".

## Icons and badges

- No emoji as icons, labels or status, and no emoji inside counts or pills. Icons come from the one
  line set the application uses (lucide), one size and one stroke per context, in a text colour.
- No sparkle for anything AI. No `New`, `PRO` or `Beta` badges scattered about: at most one quiet
  text badge where it is true.
- Counts, plans and shortcuts are quiet text or a keycap, never a glowing pill.

## Charts and figures

- One or two series, a muted grid, and one highlight colour on the thing that matters; never a
  rainbow, never every bar in a different shade of the primary.
- The main chart is wide; the block beside it is a list or a table, not a second chart of the same
  shape. Figures are a label, a number and its change; a sparkline only where the trend over time is
  the point, not on every tile.

## Copy

- The page or period is the title, never a greeting ("Welcome back! 👋"). No exclamation marks.
- Controls name their action ("Save invoice", not "Submit"); errors say what went wrong and what to do
  next. Placeholders are short ("Search", not "Search anything...").
- No hype words (supercharge, seamless, unlock, magic, revolutionise): say what the thing does, in the
  domain's own nouns. No trailing full stops on buttons and labels.
- Sample data inside a product view looks real: plausible names and amounts, never `$123,456` or
  `[X]`. Claims, counts of customers, ratings, quotes and logos are never invented: an empty proof
  slot stays visibly a slot.

## Public and landing pages

- The headline says what the product does for whom; one that fits any product with the name swapped
  is rewritten. No pill badge above it ("✨ Introducing …").
- One primary and at most one secondary action under it, nothing stacked below them.
- No floating blobs, orbs, glowing grid lines or parallax behind the hero; the product itself, or one
  concrete image from its world, is the visual. Not everything stacked and centred: an asymmetric
  split or text set on calm space in a large product view.

## Motion

- One authored moment per screen, not the same fade on every section. Nothing pulses (`animate-pulse`,
  `animate-ping`) that is not live. No `hover:scale` on cards, no bouncy springs on plain interface.

## Before you return

- The direction already chose the rhythm, the faces, the palette and the lead; this skill does not
  overrule them. It removes what nobody chose.
- Read the result back against every heading above. Then ask: could this screen belong to another
  product if the name were swapped? If so, spend the richness on this product's own content.
