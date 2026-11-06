import { defaultTokens } from "@tentoroforge/library";

// Converts defaultTokens (canonical namespace) into the nested objects
// Tailwind expects. The new token shape is already nested, so most groups
// pass through directly.
//
// Cast to `any` here so this file stays independent of the built dist's
// stale declaration and always reads the live defaultTokens shape at runtime.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const tokens = defaultTokens as any;

// Collapse single-key objects whose only key is "default" to a flat string.
// e.g. { border: { default: "#e4e4e7" } } → { border: "#e4e4e7" }
function collapseDefaults(
  group: Record<string, string | Record<string, string>>,
): Record<string, string | Record<string, string>> {
  const out: Record<string, string | Record<string, string>> = {};
  for (const [k, v] of Object.entries(group)) {
    if (typeof v === "object" && Object.keys(v).length === 1 && "default" in v) {
      out[k] = (v as Record<string, string>).default;
    } else {
      out[k] = v;
    }
  }
  return out;
}

// Strip the semantic sub-object from spacing so Tailwind only sees the
// numeric scale values (e.g. "4" → "1rem").
function spacingScale(
  spacing: Record<string, string | Record<string, string>>,
): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(spacing)) {
    if (typeof v === "string") out[k] = v;
  }
  return out;
}

// Depth is the design's, per app, not one fixed library ramp. `shadow-sm/md/lg/xl`
// resolve to the `--shadow-*` the projector writes from designSystem.elevation,
// with the library value baked in as the fallback so a shadow still renders
// before a design fills it (or when there is no design). See look_scale.py.
const shadowVar = (key: string, fallback: string) => `var(--shadow-${key}, ${fallback})`;
const boxShadow: Record<string, string> = Object.fromEntries(
  Object.entries(tokens.shadow as Record<string, string>).map(
    ([k, v]) => [k, shadowVar(k, v)],
  ),
);

// And the type ramp, the same way. The library's own scale stays (it is keyed by
// Tailwind's names and plenty of markup asks for it); these are the SEMANTIC
// steps beside it — `text-h1` is whatever size this application's register makes
// a page title, not a number the author guessed. Written by
// look_scale.type_scale_vars; see the note in standalone-app/tailwind.config.ts
// for why nothing read them until now.
const typeSteps: Record<string, [string, { lineHeight: string; letterSpacing?: string }]> = {
  hero: ["var(--text-hero, 4.5rem)", { lineHeight: "0.98", letterSpacing: "var(--tracking-hero, -0.045em)" }],
  display: ["var(--text-display, 3rem)", { lineHeight: "1.03", letterSpacing: "var(--tracking-display, -0.028em)" }],
  h1: ["var(--text-h1, 2rem)", { lineHeight: "1.15", letterSpacing: "var(--tracking-tight, -0.018em)" }],
  h2: ["var(--text-h2, 1.6rem)", { lineHeight: "1.2", letterSpacing: "var(--tracking-tight, -0.018em)" }],
  h3: ["var(--text-h3, 1.35rem)", { lineHeight: "1.3" }],
  body: ["var(--text-body, 1rem)", { lineHeight: "1.55" }],
  caption: ["var(--text-caption, 0.85rem)", { lineHeight: "1.45" }],
  // Two steps below caption, where a dense product spends most of its type.
  label: ["var(--text-label, 0.72rem)", { lineHeight: "1.35", letterSpacing: "var(--tracking-label, 0.08em)" }],
  micro: ["var(--text-micro, 0.625rem)", { lineHeight: "1.3", letterSpacing: "var(--tracking-label, 0.08em)" }],
};

// A third ink, a brand ink and a hairline of its own — see the note in
// standalone-app/tailwind.config.ts. Passthrough roles, so they carry their
// own value rather than an hsl triplet.
const semanticInk: Record<string, string> = {
  faint: "var(--ink-faint, hsl(var(--muted-foreground)))",
  brand: "var(--ink-brand, hsl(var(--primary)))",
  hairline: "var(--hairline, hsl(var(--border)))",
};

// More than one corner: a card and a chip are cut differently on purpose.
const semanticRadius: Record<string, string> = {
  card: "var(--radius-card, var(--radius))",
  control: "var(--radius-control, calc(var(--radius) - 2px))",
  pill: "var(--radius-pill, 9999px)",
};

// The design's rhythm of space, beside Tailwind's numbers rather than over them.
const semanticSpacing: Record<string, string> = {
  card: "var(--space-card-padding, 1rem)",
  section: "var(--space-section-gap, 1.5rem)",
  row: "var(--space-compact-row-padding, 0.5rem)",
};

export const tailwindTokens: {
  colors: Record<string, string | Record<string, string>>;
  spacing: Record<string, string>;
  fontSize: Record<string, unknown>;
  borderRadius: Record<string, string>;
  boxShadow: Record<string, string>;
  letterSpacing: Record<string, string>;
} = {
  colors: { ...collapseDefaults(tokens.color), ...semanticInk },
  spacing: { ...spacingScale(tokens.spacing), ...semanticSpacing },
  fontSize: { ...tokens.typography.scale, ...typeSteps },
  borderRadius: { ...tokens.radius, ...semanticRadius },
  boxShadow,
  letterSpacing: {
    tight: "var(--tracking-tight, -0.025em)",
    display: "var(--tracking-display, -0.035em)",
    hero: "var(--tracking-hero, -0.045em)",
    label: "var(--tracking-label, 0.08em)",
  },
};
