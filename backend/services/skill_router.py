"""Which agents read a skill: decided PER SKILL, never "everyone who reads its category".

A skill is written guidance. The build is a graph of agents that each author ONE
part of an application (the art direction, the design system, the page code, the
data model, the workflows, the security model, ...). A design skill belongs to
the agents that decide how the app looks; a data skill to the one that models
data; a skill about advertising, shipping or writing pull requests to none of
the build agents at all, only to Smith, who applies it when a person asks.

THE ORDER OF DECISION (first that answers wins; every step is deterministic, so
the same skill always goes to the same agents, in a library, an import or a test):

  1. `agents` written on the skill itself (`skill.json`), checked against
     `AGENTS`: a person curating the library has the last word.
  2. a SPECIFIC rule: what the skill is about, read from its slug, name and tags
     (not its prose, which mentions everything): native mobile, a stack Forge
     does not build with, a motion or a payment skill, ...
  3. its CATEGORY's default.
  4. nothing matched: Smith only. A wrong agent is worse than no agent, because
     a skill in the wrong prompt is noise in every call that agent makes.

Smith reads every skill that is in use for the app (it edits any part of it), so
`smith` is always in the answer. The build agents are the ones this module narrows.

`AGENTS` is the one list of agents that can read a skill. A test keeps it in step
with the build graph (`orchestrator.DAG`): an agent that calls a model must be
here or be declared as reading none, so a new agent cannot be forgotten, and an
agent here that never calls a model (a code generator) is refused, because a
skill sent to it would be read by nobody.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

#: agent -> what it authors (shown to people, and the reason it may read a skill).
AGENTS: dict[str, str] = {
    "ui_director": "Art direction: the look and feel every page follows",
    "accessibility": "The design system: colours, type scale, spacing, accessibility",
    "ui_engineer": "Page code: the React for every screen, and its interactions and motion",
    "kit_engineer": "The component kit every page is built from",
    "page_design": "Pages: what each screen holds, its copy, its flows and its search appearance",
    "solution_architecture": "UX architecture: modules, navigation and page hierarchy",
    "product_analysis": "The product: positioning, audience, scope, mobile needs",
    "requirement": "Requirements: what the app must do, as testable statements",
    "domain_intelligence": "Domain reference: what a practitioner expects of this kind of product",
    "data_model": "The data model: entities, fields, relations, constraints",
    "analytics": "Dashboards: the metrics, charts and widgets",
    "workflow": "Workflows: the steps that run on events, schedules and approvals",
    "business_rules": "Business rules: pricing, limits, eligibility, the policies the app enforces",
    "integration": "Integrations: payments, email, outside services and their APIs",
    "security": "Security: roles, permissions, sign-in, privacy and compliance",
    "native_engineer": "The native mobile app (Expo / React Native)",
    "smith": "Smith, the chat agent that changes an app after it is built",
}

#: Build agents that read no skill by design (they check, assemble or remember).
READS_NONE: frozenset[str] = frozenset({"figma_intelligence", "memory", "verification", "build"})
#: Agents in the build graph that run no model: code generators and services. A
#: skill sent to one would be read by nobody, so they may not be targets.
GENERATORS: frozenset[str] = frozenset({"api", "backend", "frontend", "page_template"})

SMITH = ("smith",)

_BUILD = tuple(a for a in AGENTS if a != "smith")


def _with_smith(*agents: str) -> tuple[str, ...]:
    out = [a for a in agents if a in AGENTS and a != "smith"]
    return tuple(dict.fromkeys(out)) + SMITH


#: Category -> the build agents that read it by default. Narrow on purpose.
CATEGORY_DEFAULT: dict[str, tuple[str, ...]] = {
    "design": ("ui_director", "accessibility", "ui_engineer", "kit_engineer"),
    "frontend": ("ui_engineer", "kit_engineer"),
    "content": ("page_design",),
    "marketing": ("page_design",),
    "seo": ("page_design",),
    "data": ("analytics",),
    "product": ("requirement", "product_analysis"),
    "research": ("product_analysis", "domain_intelligence"),
    "security": ("security",),
    "quality": (),
    "integrations": ("integration",),
    "engineering": (),
    "documents": (),
}


@dataclass(frozen=True)
class Rule:
    why: str
    pattern: re.Pattern[str]
    agents: tuple[str, ...]
    #: only for these categories ("" = any)
    categories: frozenset[str] = frozenset()


def _r(why: str, pattern: str, agents: Iterable[str], categories: Iterable[str] = ()) -> Rule:
    return Rule(why, re.compile(pattern, re.I), tuple(agents), frozenset(categories))


# Read from `slug name tags` only (see `_signal`). `\b` works on the hyphenated slug.
RULES: tuple[Rule, ...] = (
    # --- a stack Forge does not generate: Smith can apply it if a person asks, a build agent must not ---
    _r("another stack than the one Forge builds", r"\b(vue|nuxt|angular|svelte|astro|cloudflare|wrangler|"
       r"fastapi|django|flask|rails|laravel|transformers-js|firebase|supabase)\b", ()),
    # --- native mobile: only the native agent (and the design agents, for pure visual direction) ---
    _r("mobile-first visual direction", r"\bmobile-design\b", ("ui_director", "accessibility", "native_engineer")),
    _r("native mobile app", r"\b(expo|react-native|swiftui|testflight|eas)\b", ("native_engineer",),
       ("frontend", "design", "engineering", "quality")),
    # iOS / Android alone also name web quirks (Safari on iOS), so they count only when no web word is there
    _r("native mobile app", r"^(?!.*\b(pwa|css|web|browser|safari|chrome|responsive|html)\b).*\b(ios|android)\b",
       ("native_engineer",), ("design", "engineering", "quality")),
    # --- motion & interaction: written into pages, not the design tokens or copy ---
    _r("how motion is built and kept smooth", r"\b(animation-performance|gestures?|gsap|framer|scroll|review-animations)\b",
       ("ui_engineer",), ("design", "frontend", "quality")),
    _r("what moves and why", r"\b(animate|animation|animations|motion|interaction-design)\b", ("ui_director", "ui_engineer"),
       ("design", "frontend", "quality")),
    # --- accessibility ---
    _r("accessibility", r"\b(accessibility|wcag|aria|screen-reader|a11y)\b", ("accessibility", "ui_engineer", "kit_engineer"),
       ("frontend", "design", "quality")),
    # --- design system / tokens / components ---
    _r("which components to use", r"\b(shadcn|web-component-design|pick-ui-library)\b", ("kit_engineer", "ui_engineer"),
       ("design", "frontend")),
    _r("design system and tokens", r"\b(design-system|design-system-patterns|tokens|theme|theming|theme-factory|tailwind|"
       r"visual-design-foundations)\b", ("accessibility", "kit_engineer", "ui_director"), ("design", "frontend")),
    _r("a brand-led landing page", r"\b(brand-landingpage)\b", ("ui_director", "page_design"), ("design", "marketing")),
    # --- performance of the page (what the page code does) ---
    _r("how fast the pages load", r"\b(web-performance-optimization|performance|core-web-vitals)\b", ("ui_engineer",),
       ("quality", "frontend")),
    # --- payments, billing and pricing rules ---
    _r("card payments and their compliance", r"\b(pci)\b", ("integration", "workflow", "business_rules", "security"),
       ("integrations", "security", "engineering")),
    _r("payments and billing", r"\b(stripe|billing|invoicing|subscriptions?)\b", ("integration", "workflow",
       "business_rules"), ("integrations", "engineering")),
    _r("what a plan or paywall allows", r"\b(paywalls?|monetization|monetisation|pricing)\b",
       ("business_rules", "page_design", "product_analysis"), ("product", "marketing")),
    # --- search appearance of a page ---
    _r("the markup a page sends to search engines", r"\b(schema|seo-images|seo-hreflang|seo-technical)\b",
       ("page_design", "ui_engineer"), ("seo",)),
    _r("page hierarchy and navigation", r"\b(site-architecture|information-architecture)\b",
       ("solution_architecture", "page_design"), ("seo", "marketing", "design")),
    _r("off-page search work", r"\b(link-building|competitors)\b", (), ("seo",)),
    # --- marketing that shapes a page or a flow vs marketing run outside the app ---
    _r("conversion of a page or a flow", r"\b(cro|landing-page-conversion-audit|popups?|signup|onboarding|"
       r"value-proposition|marketing-psychology|lead-magnets)\b",
       ("page_design", "solution_architecture"), ("marketing", "design")),
    _r("positioning and audience", r"\b(gtm-positioning-strategy|ideal-customer-profile|product-marketing|"
       r"gtm-product-led-growth|business-name-fit)\b", ("product_analysis",), ("marketing",)),
    _r("marketing run outside the app", r"\b(ads?|ad-creative|attribution|social|aso|launch|referrals|churn-prevention|"
       r"marketing-ideas|emails|conversion-tracking|server-side-conversion-tracking)\b", (), ("marketing",)),
    # --- analytics ---
    _r("dashboards and charts", r"\b(kpi-dashboard-design|metrics-dashboard|data-storytelling|claude-d3js-skill|seaborn)\b",
       ("analytics",), ("data",)),
    _r("which metrics matter", r"\b(north-star-metric|cohort-analysis|startup-metrics-framework)\b",
       ("analytics", "product_analysis"), ("data", "product")),
    _r("tracking set up in the app", r"\b(analytics|google-analytics-data-api-basics)\b", ("analytics", "integration"), ("data",)),
    _r("statistics and experiments", r"\b(ab-testing|ab-test-analysis|statistical-analysis|statistical-power|statsmodels|"
       r"exploratory-data-analysis)\b", ("analytics",), ("data",)),
    _r("querying data", r"\b(sql-queries)\b", ("data_model", "analytics"), ("data",)),
    # --- data model ---
    _r("database design", r"\b(postgresql-table-design|database-migration|sql-optimization-patterns|"
       r"supabase-postgres-best-practices)\b", ("data_model",), ("engineering",)),
    # --- workflow / rules / errors ---
    _r("workflows and retries", r"\b(error-handling-patterns)\b", ("workflow",), ("engineering",)),
    _r("outgoing email", r"\b(email-template-builder)\b", ("integration", "workflow"), ("engineering",)),
    # --- requirements and planning ---
    _r("requirements and stories", r"\b(create-prd|prd|user-stories|spec-driven-development|test-scenarios)\b",
       ("requirement",), ("product", "quality")),
    _r("planning the work", r"\b(planning-and-task-breakdown|writing-plans|prioritization-frameworks|roadmap-communicator|"
       r"pre-mortem|opportunity-solution-tree|idea-refine)\b", (), ("product",)),
    _r("market and strategy", r"\b(competitive-landscape|market-sizing-analysis|product-strategy)\b",
       ("product_analysis", "domain_intelligence"), ("product",)),
    # --- research ---
    _r("domain and market research", r"\b(competitor-profiling|market-research-reports|literature-review)\b",
       ("domain_intelligence",), ("research",)),
    _r("who the users are", r"\b(user-personas|customer-research|customer-journey-map)\b",
       ("product_analysis", "requirement", "solution_architecture"), ("research",)),
    _r("research method", r"\b(interview-script|survey-design|scientific-critical-thinking)\b", (), ("research",)),
    # --- security specifics ---
    _r("sign-in, roles and privacy", r"\b(auth-implementation-patterns|gdpr-compliant|gdpr-data-handling|"
       r"security-requirement-extraction|stride-analysis-patterns|threat-mitigation-mapping|security-and-hardening)\b",
       ("security", "requirement"), ("security",)),
    _r("a form's bot protection", r"\b(turnstile-spin)\b", ("security", "ui_engineer"), ("security",)),
    _r("integration plumbing", r"\b(api-design-principles|openapi-spec-generation|mcp-builder)\b", ("integration",),
       ("integrations",)),
    # --- generic refinements for skills that are new: what they are about, by common words ---
    _r("colour, type and brand", r"\b(typograph\w*|colou?rs?|palettes?|fonts?|brand\w*)\b", ("ui_director", "accessibility"),
       ("design",)),
    _r("layout and responsiveness", r"\b(responsive|layouts?|grids?|breakpoints?|spacing)\b",
       ("ui_director", "ui_engineer", "kit_engineer"), ("design",)),
    _r("database work", r"\b(postgres\w*|sql|database|databases|orm|drizzle|prisma|indexes|indexing)\b",
       ("data_model",), ("engineering", "data")),
    _r("background work and events", r"\b(webhooks?|queues?|cron|retry|retries|workflows?)\b",
       ("workflow",), ("engineering", "integrations")),
    # --- plain writing ---
    _r("what the pages say", r"\b(copywriting|copy-editing|avoid-ai-writing|content-strategy)\b", ("page_design",),
       ("content",)),
    _r("writing that is not page copy", r"\b(release-notes|internal-comms|markdown-mermaid-writing)\b", (), ("content",)),
)


class RouteError(ValueError):
    """A skill whose declared agents the platform cannot honour."""


@dataclass(frozen=True)
class Route:
    agents: tuple[str, ...]          # always ends with "smith"
    why: str

    @property
    def build_agents(self) -> tuple[str, ...]:
        return tuple(a for a in self.agents if a != "smith")


def check_agents(names: Any, *, who: str = "skill") -> tuple[str, ...]:
    """The declared `agents` of a skill, validated. Raises `RouteError` naming the fault."""
    if names is None:
        return ()
    if not isinstance(names, (list, tuple)) or not all(isinstance(n, str) for n in names):
        raise RouteError(f"{who}: agents must be a list of agent names")
    bad = [n for n in names if n not in AGENTS]
    if bad:
        hint = " (that one runs no model, so it cannot read a skill)" if set(bad) & GENERATORS else ""
        raise RouteError(f"{who}: unknown agents {sorted(bad)}{hint}; known: {sorted(AGENTS)}")
    return tuple(dict.fromkeys(names))


def _signal(slug: str, name: str, tags: Iterable[str]) -> str:
    return " ".join([slug, name, *tags]).lower().replace("_", "-")


def route(*, slug: str, name: str = "", category: str = "", tags: Iterable[str] = (),
          declared: Any = None, who: str = "") -> Route:
    """The agents that read this skill (see the module's order of decision)."""
    who = who or slug
    if declared is not None:
        # `[]` is an answer too: "no build agent reads this", so only Smith applies it.
        chosen = check_agents(declared, who=who)
        return Route(_with_smith(*chosen), "named on the skill" if chosen else "named on the skill: no build agent")
    signal = _signal(slug, name, tags)
    for rule in RULES:
        if rule.categories and category not in rule.categories:
            continue
        if rule.pattern.search(signal):
            return Route(_with_smith(*rule.agents), rule.why)
    default = CATEGORY_DEFAULT.get(category)
    if default:
        return Route(_with_smith(*default), f"its category ({category})")
    return Route(SMITH, "no build agent is a fit: Smith applies it when asked")


def reads(skill_agents: Iterable[str], agent: str) -> bool:
    return agent in set(skill_agents)


def agent_label(agent: str) -> str:
    return AGENTS.get(agent, agent)


# --------------------------------------------------------------------------- #
# Suggesting a category for a skill a person writes
# --------------------------------------------------------------------------- #

#: Words that say what a skill is about, per category. Deterministic and cheap, so the form can
#: suggest a category while a person types (a model is never needed, and none is asked).
CATEGORY_HINTS: dict[str, re.Pattern[str]] = {k: re.compile(v, re.I) for k, v in {
    "design": r"\b(design|visual|typograph\w*|colou?rs?|palette|fonts?|brand\w*|aesthetic|motion|animation|spacing|"
              r"theme|ui|ux|layout)\b",
    "frontend": r"\b(react|next\.?js|css|tailwind|typescript|javascript|component|components|html|dom|hooks?|frontend|"
                r"front-end|vue|state management)\b",
    "content": r"\b(copy|copywriting|tone|voice|headlines?|writing|wording|editing|microcopy|style guide)\b",
    "marketing": r"\b(marketing|campaign|ads?|funnel|conversion|growth|acquisition|retention|newsletter|launch|"
                 r"positioning|audience)\b",
    "seo": r"\b(seo|search engines?|keywords?|backlinks?|meta tags?|sitemap|ranking|serp|schema\.org)\b",
    "data": r"\b(analytics|metrics?|dashboard|charts?|kpi|statistics|sql|dataset|cohort|a/b test\w*)\b",
    "product": r"\b(product|requirements?|user stories|prd|roadmap|prioriti[sz]\w*|backlog|stakeholders?|spec)\b",
    "research": r"\b(research|interview\w*|survey\w*|personas?|competitors?|market|literature|customer discovery)\b",
    "security": r"\b(security|auth\w*|permissions?|encrypt\w*|vulnerabilit\w*|gdpr|privacy|compliance|secrets?|"
                r"threats?|owasp)\b",
    "quality": r"\b(tests?|testing|bugs?|debug\w*|code review|qa|regression|flaky|coverage)\b",
    "integrations": r"\b(api|apis|webhooks?|stripe|oauth|integration\w*|payments?|third-party|sdk|rest|graphql)\b",
    "engineering": r"\b(database|migrations?|deploy\w*|docker|architecture|backend|performance|logging|"
                   r"infrastructure|refactor\w*|ci/cd)\b",
    "documents": r"\b(documentation|docs|templates?|reports?|pdf|diagrams?|mermaid|changelog|runbook|minutes)\b",
}.items()}


def suggest_category(name: str = "", description: str = "", body: str = "") -> tuple[str | None, str]:
    """`(category, why)` for what a person wrote, or `(None, why)` when it is not clear.

    The name counts three times, the description twice, the first part of the text once, and one
    word counts once however often it repeats. A category is suggested only when it clearly leads:
    a wrong suggestion is worse than none, because the person is asked to choose."""
    chunks = ((name or "", 3.0), (description or "", 2.0), ((body or "")[:3000], 1.0))
    scores: dict[str, float] = {}
    for cat, pat in CATEGORY_HINTS.items():
        total = 0.0
        for text, weight in chunks:
            found = {m.group(0).lower() for m in pat.finditer(text)}
            total += weight * min(len(found), 4)
        if total:
            scores[cat] = total
    if not scores:
        return None, "Nothing in it points to one kind of work."
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    best, top = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    if top < 4.0 or top < 1.5 * second:
        return None, "It could be about more than one kind of work."
    return best, f"What you wrote is mostly about {best} work."


__all__ = ["AGENTS", "CATEGORY_DEFAULT", "GENERATORS", "READS_NONE", "RULES", "Route", "RouteError", "SMITH",
           "CATEGORY_HINTS", "agent_label", "check_agents", "reads", "route", "suggest_category"]
