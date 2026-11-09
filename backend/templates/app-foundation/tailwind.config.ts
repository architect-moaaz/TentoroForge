import type { Config } from "tailwindcss";
// tailwindTokens converts @tentoroforge/library's flat token map into nested
// Tailwind theme objects so that Tailwind utility classes (e.g. text-primary-500,
// p-4) are generated from the same token values used by the schema renderer.
// NOTE: this import runs at build time (Next.js/PostCSS processes tailwind.config.ts
// via its own module system); the @tentoroforge/library dep is available after
// `npm install` in a generated app that includes the file: reference below.
import { tailwindTokens } from "./src/theme/tailwind-tokens";

const config: Config = {
  // PAGE SCHEMAS ARE SOURCE FOR TAILWIND, for the same reason the safelist
  // below exists: JIT compiles only what it can SEE by scanning, and a
  // class it never sees renders in the DOM with no rule behind it.
  //
  // A Figma-derived page carries its design in `className` — 398 distinct
  // classes on one real dashboard, 376 of them arbitrary values such as
  // `bg-[#ededed]`, `gap-[16px]`, `font-['Clash_Display:Medium']`. Those
  // live in `src/schemas/*.json`, read at runtime, so scanning JS/TS alone
  // missed every one: the fidelity survived extraction, composition, the
  // contract and the projection, and was lost here.
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/schemas/**/*.json",
  ],
  // Grid/library components compose some utility names dynamically
  // (`lg:grid-cols-${n}`), which the JIT scanner can never see —
  // without a safelist those classes render in the DOM with no CSS
  // rule and multi-column layouts silently collapse to the fallback.
  safelist: [
    { pattern: /^grid-cols-(1|2|3|4|5|6)$/, variants: ["sm", "md", "lg", "xl"] },
  ],
  theme: {
    extend: {
      // Merge token-derived values with the existing shadcn/radix CSS-var-based
      // colors so both systems are available in the same Tailwind build.
      colors: {
        ...tailwindTokens.colors,
        background: "hsl(var(--background) / <alpha-value>)",
        foreground: "hsl(var(--foreground) / <alpha-value>)",
        card: { DEFAULT: "hsl(var(--card) / <alpha-value>)", foreground: "hsl(var(--card-foreground) / <alpha-value>)" },
        popover: { DEFAULT: "hsl(var(--popover) / <alpha-value>)", foreground: "hsl(var(--popover-foreground) / <alpha-value>)" },
        muted: { DEFAULT: "hsl(var(--muted) / <alpha-value>)", foreground: "hsl(var(--muted-foreground) / <alpha-value>)" },
        // The accent is the ONE thing to act on now; `subtle` is its tint for a
        // selected chip or a highlighted item, read with `subtle-foreground`.
        accent: {
          DEFAULT: "hsl(var(--accent) / <alpha-value>)",
          foreground: "hsl(var(--accent-foreground) / <alpha-value>)",
          subtle: "hsl(var(--accent-subtle, var(--muted)) / <alpha-value>)",
          "subtle-foreground": "hsl(var(--accent-subtle-foreground, var(--foreground)) / <alpha-value>)",
        },
        // The dark surface for the one card that leads a screen.
        inverse: {
          DEFAULT: "hsl(var(--inverse, 222 47% 11%) / <alpha-value>)",
          foreground: "hsl(var(--inverse-foreground, 210 20% 98%) / <alpha-value>)",
        },
        // The brand gradient's stops, for `from-gradient-start to-gradient-end`.
        "gradient-start": "hsl(var(--gradient-start, var(--primary)) / <alpha-value>)",
        "gradient-end": "hsl(var(--gradient-end, var(--accent)) / <alpha-value>)",
        "gradient-foreground": "hsl(var(--gradient-foreground, var(--primary-foreground)) / <alpha-value>)",
        destructive: {
          DEFAULT: "hsl(var(--destructive) / <alpha-value>)",
          foreground: "hsl(var(--destructive-foreground) / <alpha-value>)",
          subtle: "hsl(var(--destructive-subtle, 0 86% 97%) / <alpha-value>)",
          "subtle-foreground": "hsl(var(--destructive-subtle-foreground, 0 74% 32%) / <alpha-value>)",
        },
        border: "hsl(var(--border) / <alpha-value>)",
        input: "hsl(var(--input) / <alpha-value>)",
        ring: "hsl(var(--ring) / <alpha-value>)",
        // Status palette. The single source is the token contract
        // (packages/library/src/theme/token-contract.json): the blueprint
        // projector fills `--success` / `--success-subtle` / … from
        // designSystem, so `bg-success` / `bg-success-subtle` reach the app's
        // real palette. The legacy `generate.py` path fills `--color-success`
        // instead (design_agent), so it is kept as a fallback; the bare hsl
        // triplet is the last resort so a status class never silently drops.
        // Each status carries the locked 4-token shape (solid + foreground +
        // subtle + subtle-foreground) so a Badge tint and a solid fill both
        // resolve to the design's colour.
        success: {
          DEFAULT: "hsl(var(--success, var(--color-success, 142 71% 45%)) / <alpha-value>)",
          foreground: "hsl(var(--success-foreground, var(--color-success-foreground, 0 0% 100%)) / <alpha-value>)",
          subtle: "hsl(var(--success-subtle, 141 79% 93%) / <alpha-value>)",
          "subtle-foreground": "hsl(var(--success-subtle-foreground, 142 71% 22%) / <alpha-value>)",
        },
        warning: {
          DEFAULT: "hsl(var(--warning, var(--color-warning, 38 92% 50%)) / <alpha-value>)",
          foreground: "hsl(var(--warning-foreground, var(--color-warning-foreground, 0 0% 100%)) / <alpha-value>)",
          subtle: "hsl(var(--warning-subtle, 48 96% 89%) / <alpha-value>)",
          "subtle-foreground": "hsl(var(--warning-subtle-foreground, 31 92% 30%) / <alpha-value>)",
        },
        info: {
          DEFAULT: "hsl(var(--info, var(--color-info, 217 91% 60%)) / <alpha-value>)",
          foreground: "hsl(var(--info-foreground, var(--color-info-foreground, 0 0% 100%)) / <alpha-value>)",
          subtle: "hsl(var(--info-subtle, 204 94% 94%) / <alpha-value>)",
          "subtle-foreground": "hsl(var(--info-subtle-foreground, 201 96% 26%) / <alpha-value>)",
        },
      },
      spacing: tailwindTokens.spacing,
      // The design's families (tokens.css). `font-heading` is the display face
      // for page and card titles; `font-sans` is the body.
      // A var() WITH A FALLBACK: an app whose design names no body face has no
      // `--font-body`, and a bare var() makes the whole font-family invalid at
      // computed time, so every page fell back to the browser's serif (PR #34 review).
      fontFamily: {
        sans: ["var(--font-body, ui-sans-serif)", "ui-sans-serif", "system-ui", "sans-serif"],
        heading: ["var(--font-heading, var(--font-body, ui-sans-serif))", "ui-sans-serif", "system-ui", "sans-serif"],
      },
      fontSize: tailwindTokens.fontSize,
      borderRadius: {
        ...tailwindTokens.borderRadius,
        lg: "var(--radius)",
        md: "calc(var(--radius) - 2px)",
        sm: "calc(var(--radius) - 4px)",
      },
      boxShadow: tailwindTokens.boxShadow,
    },
  },
  plugins: [],
};

export default config;
