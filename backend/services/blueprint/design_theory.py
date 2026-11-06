"""What every node that shapes a screen is told about how people see one.

Four bodies of knowledge, each said ONCE here and read by every node whose
output a person looks at — the design system, the direction, the page set and
its contracts, the flows, the analytics, the kit, the page writers (web, drawn
and phone) and the reviewer that scores what they wrote.

They used to live in one prompt each. Colour theory was the design system's
alone and the Gestalt rules the page writer's alone, so the kit — whose
`Panel` decides the spacing inside every panel on every page — was never told
that space is how a reader groups, and the phone writer was told nothing of
either (2026-11-06). A rule a node never hears is a rule its output breaks,
and the page that inherits the break cannot fix it: the page writer cannot
edit the kit.

Nothing here names an application; the examples are the kinds of thing any
screen holds.
"""

#: How a reader groups what they see — the Gestalt principles that bite on a
#: product screen. Proximity, common region, similarity, continuity (alignment),
#: figure-ground (one focal point) and whitespace as structure.
PERCEPTION = """\
- SPACE IS HOW A SCREEN SAYS WHAT BELONGS TOGETHER, and it is the thing most often
  got wrong. Things that belong together sit closer than things that do not — a
  label to its own field, a figure to its own caption, a row's actions to that row.
  If the gap inside a group is not visibly smaller than the gap around it, the group
  does not exist to a reader, whatever the markup says. And GROUP A THING ONCE: a
  card, OR a rule, OR a step of space — a bordered card inside a tinted panel under a
  divider says the same thing three times and reads as clutter.
- SAME JOB, SAME SHAPE; DIFFERENT JOB, VISIBLY DIFFERENT. Two things that look alike
  are read as the same kind of thing, so a row that behaves differently must not look
  identical, and two controls that do the same work on different screens must not
  diverge. This is what makes an application feel like one product rather than a set
  of pages.
- FEW ALIGNMENT LINES, AND EVERYTHING ON ONE. The eye follows an edge, so every stray
  left edge is a false trail: prefer one or two alignment lines down a screen over
  centring things individually. Body text and anything scanned in a column is left
  aligned; centring is for a short block that is alone on its ground (an empty state,
  a sign-in card, a confirmation), never for a column of text or a list.
- ONE THING IS LARGEST, AND IT IS THE THING THE SCREEN IS FOR. A screen where everything
  is the same weight has no focal point and is read in no order; a reader should be
  able to say what it is about from across the room. Make the lead element bigger,
  darker or more saturated than its neighbours — not all three.
- WHITESPACE IS STRUCTURE, NOT WHAT IS LEFT OVER. A dense screen needs more of it, not
  less: the room around a group is what makes it a group. And keep a line of prose
  near 50-75 characters (on the web, `max-w-prose` or a column that reaches it),
  because a line spanning a wide screen loses the reader on the way back. That is
  for PROSE: a headline at display or hero size is measured in lines — two or
  three — so it takes the width of its column, and a statement squeezed into a
  narrow one stacks five words high and stops reading as one thought.
- TEXT IS READ AGAINST WHAT IS BEHIND IT. On a brand surface, a gradient, a dark
  card or a photograph, every word takes that surface's own ink — its light
  foreground at full strength for what matters, at most a little softer for what
  supports it — never the page's muted ink, which was chosen for the page's ground."""

#: How a person actually uses a screen — Steve Krug, "Don't Make Me Think".
USABILITY = """\
- A SCREEN MUST ANSWER THREE QUESTIONS WITHOUT BEING STUDIED: what is this, where am
  I, and what can I do here. A heading that names it, a visible sense of where it
  sits in the product, and the actions where a person would look for them.
- PEOPLE SCAN, THEY DO NOT READ, AND THEY TAKE THE FIRST THING THAT LOOKS RIGHT. So
  what most people come for is the most visible thing, every label is in the
  person's words rather than the system's, and anything that earns nothing costs
  something: the second explanation, the restated title, the option nobody picks.
- EVERY CLICK IS A MINDLESS ONE. Nobody should wonder whether a thing can be pressed,
  where a link goes or what a button does: a control says its outcome ("Approve
  refund", not "Submit"), and three obvious steps beat one that needs thought.
- CONVENTION FOR BEHAVIOUR, CHARACTER FOR SURFACE. Where things sit and how they act
  should surprise nobody — a button looks like it does what it says, navigation is
  where navigation lives, a form submits at its end — while the type, colour, depth
  and rhythm belong to this product alone. Unmistakable to look at, unsurprising to
  use."""

#: Colour theory and colour psychology as the design system applies them when
#: it CHOOSES a palette — harmonies on the wheel, shade/tint/tone, tinted
#: neutrals, 60/30/10, temperature, and what a palette makes someone feel.
COLOUR_THEORY = (
    "SAY WHAT THE COLOUR IS FOR: a palette is the first thing anyone reads and most "
    "of what they decide before a word of it. Name what this one should make someone "
    "feel in the first seconds (trusted, quick, cared for, serious, playful) and "
    "choose the hue to say THAT, not to decorate. AND ITS TEMPERATURE IS A DECISION: "
    "warm (red through yellow) reads as energy and welcome, cool (green through "
    "violet) as calm and distance, and a palette that is all of one runs that way "
    "whether you meant it or not. Most considered schemes are mostly one temperature "
    "with the other held back for the accent — say which way round yours runs and "
    "why. NAME THE HARMONY you are using and keep to it: complementary (the accent "
    "180° from the primary — the loudest pairing, so use it where one thing should be "
    "shouted), split-complementary (the accent at 150° or 210° — nearly the same "
    "force, easier to live with), analogous (everything within 60° — calm, editorial, "
    "needs a strong accent to point with), triadic (120° apart — bold and even), "
    "tetradic (four, 90° apart — the richest and the hardest to balance, so let ONE "
    "dominate), or monochromatic (one hue in shades, tints and tones — the most "
    "restrained; a product carrying photography or dense data often wants nothing "
    "more). The accent is a true complement or a near-triad, never a second blue. "
    "KNOW WHICH YOU ARE MAKING: a SHADE is the hue darkened (deeper, and it can "
    "overpower), a TINT is it lightened (softer — right for a wash behind content), a "
    "TONE is it greyed (subtler than a tint and keeps more of the hue's character, "
    "which is usually what a surface someone reads all day wants). Subtle and hover "
    "variants are the primary's own hue at another lightness. THE NEUTRALS ARE "
    "TINTED: the ground, the surface, the borders and the secondary text all carry a "
    "trace of the primary's hue (a few points of saturation), never pure grey — that "
    "is what makes a palette read as one thing. Weight it 60/30/10: the ground and "
    "surfaces carry the screen, the primary structures it, the accent is the ten "
    "percent that says where to act. Status colours stay distinguishable for the 8% "
    "of men with a red-green deficiency."
)

#: Colour psychology: what a hue says, and how little when everyone says it.
HUE_MEANINGS = (
    "WHAT A HUE SAYS is real but weak and cultural, so it decides between near-equals "
    "rather than making the choice: red urgency and appetite, orange warmth and value, "
    "yellow optimism and caution, green growth, health and permission, blue trust, "
    "calm and distance, purple craft and luxury, pink warmth and play, brown and cream "
    "craft and the handmade, black and grey authority and restraint. A hue says least "
    "of all when every competitor already wears it."
)

#: Colour theory and psychology as everyone AFTER the design system spends the
#: palette it chose: the composers never choose a hue, but every screen they
#: write either keeps the harmony and the feeling or quietly breaks them.
COLOUR_IN_USE = """\
- THE PALETTE WAS CHOSEN TO SAY SOMETHING; SPEND IT THAT WAY. The design system
  picked a harmony and the feeling it should give (its personality says which).
  Keep to it: no hue from outside the palette, and a lighter or darker variant is
  the SAME hue as a tint, shade or tone — never its neighbour on the wheel.
- 60/30/10 ON EVERY SCREEN, not only across the app: the ground and surfaces carry
  most of it, the primary structures it, the accent is the ten percent that says
  where to act. A screen that is mostly primary, or has an accent on every row, has
  spent the palette and says nothing.
- COLOUR IS FOR MEANING, NOT STRUCTURE — status, priority, money in or out, the one
  thing to do now. Size, weight and space carry the structure. And NEVER COLOUR
  ALONE: a status also has its word or its icon, because one man in twelve cannot
  tell its red from its green.
- KEEP THE TEMPERATURE, AND SPEND SATURATION LIKE VOLUME. A warm product stays warm
  — a cool panel in it reads as another application. The more saturated a thing,
  the more it claims: full-strength colour for the few things that should claim
  attention, tints and tones for anything large or read for long."""
