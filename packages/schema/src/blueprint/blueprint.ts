/**
 * The Living Application Blueprint.
 *
 * PRD §9–25, §33, §37–38, §90–94. This is the canonical representation of what
 * an application *is* — not generated documentation (§9). Per §115 the source of
 * truth runs:
 *
 *     Approved User Intent  →  Living Blueprint  →  Generated Implementation
 *
 * and per §120 anything that mutates application behaviour without passing
 * through this document is architecturally incorrect. That is the rule this
 * schema exists to make enforceable.
 */
import { z } from "zod";
import {
  ApiId,
  AnyArtifactId,
  ComponentId,
  Confidence,
  DecisionId,
  DeploymentId,
  EntityId,
  Evidence,
  IntegrationId,
  ModuleId,
  PageId,
  PermissionId,
  RequirementId,
  RoleId,
  RuleId,
  TestId,
  WidgetId,
  WorkflowId,
  JourneyId,
  artifactBase,
  ArtifactStatus,
} from "./ids";

// ===========================================================================
// §11 · application — identity
// ===========================================================================

/**
 * Who designs the screens: Forge's own composer (A2UI against the component
 * catalog), UX Pilot generating each page from its brief, or the person's own
 * design in Figma (each page that has a frame is written from it; a page with
 * none is Forge's).
 *
 * A closed set rather than a free string so the page-layouts node can
 * dispatch on it without interpretation, and so a value nobody produces
 * cannot be written. `forge` is what every application built before the
 * choice existed was, and is what an unset value means.
 */
export const UiDesigner = z.enum(["forge", "uxpilot", "figma"]);

/**
 * Where this application's design language comes from: the company's own,
 * discovered once from their website during onboarding and held by the
 * organisation, or one designed for this application alone.
 *
 * A closed pair for the same reason `UiDesigner` is one — the
 * `brand_design_system` node dispatches on it without interpretation, and an
 * organisation that never finished discovery has nothing to project, so the
 * value a build reads must be a fact rather than a guess. Absent means the
 * question has not been put to the user yet; `custom` is what an application
 * built before the company profile existed was, and what an organisation
 * with no profile can only be.
 */
export const DesignLanguageSource = z.enum(["company", "custom"]);

export const ApplicationMeta = z.object({
  id: z.string(),
  name: z.string(),
  domain: z.string().describe("CRM | HRMS | ATS | Banking | … (§96)"),
  description: z.string().default(""),
  /**
   * The application-wide answer to "who designs the screens", recorded when
   * the user picks at the approval gate. Lives here rather than in a
   * `decisions` row because it is read by code, not cited by people: the
   * page-layouts node dispatches on it per page, and a decision's free text
   * would have to be parsed to do that. The decision row is still written,
   * so the choice is citable; this is the fact it decided.
   *
   * On `application` because nothing in the agent registry may write this
   * section — the value a person chose cannot be overwritten by a model that
   * merges its own proposal over the singleton. Absent means `forge`.
   */
  uiDesigner: UiDesigner.optional(),
  /**
   * The application-wide answer to "whose design language is this", recorded
   * when the user answers Smith at the approval gate.
   *
   * On `application` for the reason `uiDesigner` is: no agent in the registry
   * may write this section, so a model merging its own proposal over the
   * singleton cannot overwrite what a person chose. `company` makes the
   * organisation's discovered tokens outrank the design agent's own palette
   * (the `brand_design_system` node projects them after it); `custom` leaves
   * the agent's design standing. Absent means unasked — which is also what an
   * organisation with no finished discovery stays, since there would be
   * nothing to offer.
   */
  designLanguage: DesignLanguageSource.optional(),
});

// ===========================================================================
// §11 · product — purpose, personas, language
// ===========================================================================

export const Persona = z.object({
  name: z.string(),
  description: z.string().default(""),
  goals: z.array(z.string()).default([]),
});

export const Capability = z.object({
  name: z.string(),
  description: z.string().default(""),
  ...artifactBase,
});

// ===========================================================================
// §11b · domainReference — what a practitioner expects of such a product
// ===========================================================================

/**
 * One screen a product in this sub-domain is expected to have, independent
 * of what was asked for. The model answers it with a page whose `reference`
 * names it, or declines it with a reason.
 */
export const ReferenceScreen = z.object({
  name: z.string(),
  purpose: z.string().default(""),
  forRoles: z.array(z.string()).default([]),
  /**
   * `sign_in` and `sign_up` are the application's own ways in: the platform
   * builds those pages, so they answer such an item by kind, not by a
   * `reference` an author writes on a page it does not own.
   */
  kind: z.enum(["dashboard", "list", "record", "form", "workspace", "public", "tool", "sign_in", "sign_up"]).optional(),
});

export const ReferenceRecord = z.object({
  name: z.string(),
  purpose: z.string().default(""),
  /** The fields that make the record usable to a practitioner. */
  fields: z.array(z.string()).default([]),
  statuses: z.array(z.string()).default([]),
});

export const ReferenceProcess = z.object({
  name: z.string(),
  purpose: z.string().default(""),
  steps: z.array(z.string()).default([]),
  roles: z.array(z.string()).default([]),
  /** The records the process writes. */
  writes: z.array(z.string()).default([]),
});

export const ReferenceRule = z.object({
  name: z.string(),
  statement: z.string(),
  /** One concrete input a correct product refuses. */
  refusedCase: z.string().default(""),
});

/** A reference item this product does not need, and why; `by` is the agent
 *  or "owner" that declined it. A decline without a reason is a finding. */
export const ReferenceDecline = z.object({
  kind: z.enum(["screen", "record", "process", "rule", "integration"]),
  name: z.string(),
  reason: z.string().min(1),
  by: z.string().default("owner"),
});

/**
 * The domain reference the build writes first (`domain_reference` node,
 * owned by `domain_intelligence`): the domain and sub-domain this product
 * belongs to and what a practitioner expects of a product there — screens,
 * records, processes, rules with their refused cases, integrations,
 * conventions and benchmark products. The model nodes are held to it (every
 * item answered by an artifact whose `reference` names it, or declined with a
 * reason) and the finished application is scored against it
 * (`runtime.scorecard.domain`). `sources` holds what a researcher read when
 * one did; empty means the model's own knowledge.
 */
export const DomainReference = z.object({
  domain: z.string().default(""),
  subdomain: z.string().default(""),
  summary: z.string().default(""),
  personas: z.array(Persona).default([]),
  screens: z.array(ReferenceScreen).default([]),
  records: z.array(ReferenceRecord).default([]),
  processes: z.array(ReferenceProcess).default([]),
  rules: z.array(ReferenceRule).default([]),
  integrations: z
    .array(z.object({ name: z.string(), purpose: z.string().default(""), providers: z.array(z.string()).default([]) }))
    .default([]),
  /** Units, statuses, vocabulary, regulatory habits of the field. */
  conventions: z.array(z.string()).default([]),
  /** Well-known products people would hold this one against, and what to take from each. */
  benchmarks: z.array(z.object({ product: z.string(), takeaway: z.string().default("") })).default([]),
  sources: z.array(z.string()).default([]),
  declined: z.array(ReferenceDecline).default([]),
});

export const Product = z.object({
  objectives: z.array(z.string()).default([]),
  personas: z.array(Persona).default([]),
  /** Domain vocabulary. Drives generated copy so labels match the business. */
  terminology: z.record(z.string(), z.string()).default({}),
  capabilities: z.array(Capability).default([]),
  /**
   * The language this application is written in, as a BCP-47 tag.
   *
   * §11 has always listed language beside purpose and personas and nothing
   * carried it: `<html lang="en">` is hardcoded in the scaffold, the composer
   * is called with `locale=en`, and every generated label is English. A brief
   * asking for an Arabic-first platform produced an English one and said
   * nothing about it.
   *
   * Defaults to "en" because that is what every existing application is, and
   * a default of "unknown" would make each of them look like a question.
   */
  /**
   * The currency money is kept and shown in — ISO 4217 (`AED`, `GBP`). Money
   * fields hold MAJOR units (12.50, never 1250); a payment adapter converts
   * to minor units at the gateway. Absent, derived from `locale`.
   */
  currency: z.string().optional(),
  locale: z
    .string()
    .describe(
      "BCP-47 tag for the language the INTERFACE is written in — 'ar', " +
      "'ar-PS', 'fr'. Set it when the request says what language the UI " +
      "should be in; every string a reader sees is then authored in it and " +
      "the document is laid out right-to-left where the script requires. A " +
      "country, currency or market is not a language. Defaults to 'en'.",
    )
    .default("en"),
  /**
   * The other languages a person can switch the interface to, beside
   * `locale` — BCP-47 tags. Test2 (2026-09-28) was asked for English and
   * Hindi; with nowhere to say so, every page rolled its own EN/हिं toggle,
   * none agreed with the next, and nothing loaded a Devanagari font. Declared
   * here, the app has one switch in its frame and every page reads it.
   */
  languages: z
    .array(z.string())
    .describe(
      "BCP-47 tags of the OTHER languages people can switch the interface to, " +
      "beside `locale` — ['hi'] for an English app that must also be shown in " +
      "Hindi. Only when the request asks for the interface in more than one " +
      "language. Empty for a single-language app.",
    )
    .default([]),
  /**
   * The words a drawn design shows, in each of `languages`. A page written
   * as code says every string in every language (`t({ en, ar })`); a screen
   * converted from a drawing says its words as drawn, so the DITANS sidebar,
   * headings and labels stayed English when the person chose Arabic
   * (wzml1sa6, 2026-10-31). Keyed by language, then by the text exactly as
   * the screen shows it (spaces squeezed); projected to
   * `public/words/<tag>.json`, which the frame's `DrawnWords` reads.
   */
  words: z
    .record(z.string(), z.record(z.string(), z.string()))
    .describe(
      "{language tag: {text as the drawn screens show it: the same text in that language}} — " +
      "the drawn design's words in each of `languages`.",
    )
    .optional(),
});

// ===========================================================================
// §11 · roles + permissions
// ===========================================================================

export const Role = z.object({
  id: RoleId,
  name: z.string(),
  description: z.string().default(""),
  permissions: z.array(PermissionId).default([]),
  /**
   * What this role was called before it was renamed.
   *
   * A person's account holds its role BY NAME — that is what the session
   * carries and what every gate compares — so renaming a role in the
   * Blueprint alone would leave everyone who already holds it with a name no
   * gate knows, refused everywhere. The application reads an account still
   * holding one of these names as holding this role.
   */
  formerNames: z.array(z.string().min(1)).optional(),
  ...artifactBase,
});

export const Permission = z.object({
  id: PermissionId,
  name: z.string(),
  /** What it guards: an entity, a page, an API, or a workflow. */
  subject: AnyArtifactId.optional(),
  /**
   * THE VERB IS THE APPLICATION'S, NOT A FIXED LIST. The six CRUD-and-run verbs
   * are the common ones, but a record kind is also approved, exported,
   * assigned and published, and a workflow step names the action it performs
   * (`WorkflowStep.action`) in the same words. A closed enum could only say
   * those by stretching `update` or `execute` over them, and then no button
   * could be told apart from another on the same record.
   */
  action: z
    .string()
    .min(1)
    .describe(
      "The verb this permission grants on its subject, lower case: usually " +
        "create, read, update, delete (a record kind), execute (a workflow) " +
        "or approve; any other action a workflow step or a button names — " +
        "export, assign, publish — in the same word the step uses.",
    ),
  /** Optional ownership/row-level condition, e.g. `record.ownerId == user.id`. */
  condition: z.string().optional(),
  /**
   * Whether this permission DECIDES who may do the action, or only records it.
   *
   * Permissions were authored for years and enforced nowhere: who may read or
   * write a record kind was derived from the pages each role reaches, and that
   * derivation is what every running app does today. Turning the written
   * permissions into refusals all at once would take controls away from
   * people the apps were built for — they were notes, often partial, with
   * prose conditions. So a permission says when it is the decision: then only
   * the roles holding it may do the action, in the app's buttons, its server
   * routes and its workflows, and the derived answer no longer applies to
   * that subject and action.
   */
  enforced: z
    .boolean()
    .optional()
    .describe(
      "True when the roles holding this permission are the complete list of " +
        "who may do its action on its subject; every other role is refused. " +
        "Absent or false: the permission is a note, and who may act is " +
        "derived from the pages each role reaches.",
    ),
  ...artifactBase,
});

// ===========================================================================
// §11 · modules
// ===========================================================================

export const Module = z.object({
  id: ModuleId,
  name: z.string(),
  description: z.string().default(""),
  pages: z.array(PageId).default([]),
  /** The domain reference item this answers, by its exact name (`domainReference`). */
  reference: z.string().optional(),
  /**
   * The person chose, at the product-model gate, not to build this module
   * yet. Its screens are declared but not written or served; its records and
   * processes are built with the rest, so building it later adds screens to a
   * working application rather than a second application beside it.
   */
  deferred: z.boolean().optional(),
  /**
   * The connected design's group this module is (`designSources[].frames[].group`),
   * by its exact name. Set when the design is drawn in groups; every frame of
   * the group becomes a page of this module.
   */
  designGroup: z.string().optional(),
  /**
   * Shown only to these roles; empty means everyone its screens are for.
   *
   * The same shape as a page section's `roles`, one level up. A back office
   * (billing, settings, the audit trail) is a group of screens one or two
   * roles work in; without this each of its pages has to be restricted on its
   * own and the menu still lists the group. A role outside the list does not
   * see the module in the menu and is refused at its pages.
   */
  roles: z.array(RoleId).default([]),
  ...artifactBase,
});

// ===========================================================================
// §33 · Page Contract — the page section of the Blueprint
// ===========================================================================

/** §39 — standardised page patterns. Constrains generation without preventing customisation. */
export const PagePattern = z.enum([
  "dashboard",
  "entity_list",
  "master_detail",
  "record_workspace",
  // A CREATE OR EDIT SCREEN, which this enum could not name. The note below on
  // per-page authoring already records the cost: `record_workspace` covered
  // nine pages that were really two jobs, five of them create/edit forms.
  // `page_planner.ENTITY_SLOTS` has always called the create slot `form`, so
  // the deterministic planner emitted a pattern the contract rejected, and the
  // authoring agent — which can only pick from this list — labelled every
  // create page `record_workspace` and was then handed the record job:
  // "This screen shows ONE record in detail", for a page that exists to
  // collect one. `wizard` is the multi-step case and is not the same thing.
  "form",
  "wizard",
  "approval_inbox",
  "kanban",
  "calendar",
  "scheduler",
  "timeline",
  "analytics",
  "search_results",
  "configuration",
  "settings",
  "data_explorer",
  "command_center",
  "split_view",
  "document_workspace",
  // A SCREEN THAT IS NOT ABOUT THE APPLICATION'S RECORDS. Every other value
  // here names a way of showing, entering or arranging records, so a
  // calculator, a converter or a scratch tool had no value it could honestly
  // take. Asked for "a simple arithmetic calculator", `page_contracts` chose
  // `dashboard` — the least-bad option for a single screen at "/" — and
  // everything downstream then behaved correctly on a false premise: the
  // dashboard floor demanded three KPI tiles, a chart and a recent-activity
  // surface, none of which a calculator has records for, so every composition
  // was refused and the page author bolted a chart bound to {{resultHistory}}
  // and a feed bound to {{keystrokeLog}} onto a keypad to get past it.
  //
  // Pairs with `clientState`: a tool's values live on the screen. The two
  // arrived together because neither is much use alone — a pattern that says
  // "not about records" and no way to say what it IS about leaves the same
  // hole.
  "tool",
  // SIGNING IN AND CREATING AN ACCOUNT. These screens were template files the
  // build never saw — no contract, no design, not in the editor — so every
  // app opened on the same sign-in page with the same "Welcome back". As
  // pages they are written like every other; `auth` says which.
  "audit_trail",
  "auth",
]);

/** §33 — every page has a structured contract *before* implementation. */
/**
 * WHAT A READER DECIDES ON, AND WHERE EACH FACT COMES FROM.
 *
 * A page contract listed the tasks a page is for and nothing about what it
 * says. Tool Share's tool page was "Review a tool's photos and description,
 * view the owner's profile, request to borrow" — and the Tool entity had two
 * columns, so the page showed an id. A borrower deciding whether to ask for a
 * drill weighs what it is and what comes with it, who owns it and whether
 * they are verified, how often it has been lent, and what happens at
 * handover; every one of those is a field, a related record, a count over a
 * relationship, or a rule — and the contract now says which.
 *
 * `kind`:
 * - `field` — `field` of the page's record (or of `entity`). A field the
 *   entity does not have yet is proposed in `newField` and added to the data
 *   model before workflows are written, so the form that creates the record
 *   asks for it.
 * - `related` — the record the page's record points at through its foreign
 *   key `via`, shown by `field` of that record (`entity`).
 * - `reverse` — the record that points AT the page's record: the row of
 *   `entity` whose foreign key `via` is the page's record, narrowed by
 *   `where`, the latest by `sort` (default `createdAt`), shown by `field` —
 *   or, through `then`, by a field of the record THAT row points at. A
 *   shopper's current plan: Subscription `via` shopperId, `where` status
 *   active, `then` {via planId, entity Plan, field name}. The link the
 *   reader cares about is often stored on the other side, and `related`
 *   alone could only follow a key the page's own record holds.
 * - `count` / `total` — rows of `entity` whose foreign key `via` points at the
 *   page's record (or, with `of`, at the record the page's record points at
 *   through `of`), narrowed by `where`; `total` applies `fn` to `field`.
 *   Without `via`, every row of `entity` that matches `where` — a staff
 *   overview's "Active subscriptions" belongs to no one record. A `where` key
 *   may be `fk.field`: a field of the record the counted row's foreign key
 *   `fk` points at (ProductIngredient `where` {"ingredientId.kind": "harmful"}).
 * - `process` — what a rule or a workflow means for the reader (`about`):
 *   reassurance beside an action, or what happens next.
 * - `distance` — how far the reader is from the record: its `location` field
 *   (`field`), or, through the foreign key `via`, the location of the record it
 *   points at (`entity`, `field`) — the owner's area for a tool.
 */
export const PageContentSource = z.object({
  kind: z.enum(["field", "related", "reverse", "count", "total", "process", "distance"]),
  entity: EntityId.optional(),
  field: z.string().optional(),
  via: z.string().optional(),
  of: z.string().optional(),
  where: z.record(z.string(), z.union([z.string(), z.number(), z.boolean()])).optional(),
  fn: z.enum(["sum", "avg", "min", "max"]).optional(),
  /** `reverse`: which of several rows is shown — the latest by this field. */
  sort: z.string().optional(),
  /** `reverse`: follow the found row's foreign key `via` to `entity`, show `field`. */
  then: z
    .object({ via: z.string(), entity: EntityId, field: z.string().optional() })
    .optional(),
  about: z.string().optional(),
  newField: z
    .object({
      type: z.string(),
      description: z.string().default(""),
      enumValues: z.array(z.string()).optional(),
      required: z.boolean().default(false),
    })
    .optional(),
});

export const PageContentItem = z.object({
  label: z.string().min(1),
  /** The reader's question this fact answers ("Is the owner trustworthy?"). */
  answers: z.string().default(""),
  /** `lead` lead the screen; `reassurance` sits beside the main action. */
  prominence: z.enum(["lead", "key", "supporting", "reassurance"]).default("key"),
  source: PageContentSource,
});

/**
 * One part of a screen: the records it holds and where they sit on it.
 *
 * A SCREEN IS A JOB, NOT A TABLE. Pages were planned one per list, record and
 * "new" form, so Mozato (forge-v3, 2026-10-06) came to 106 routes — 46 of them
 * the back office — while the pages are written in React, where a list with a
 * record opening beside it, tabs of related records and a dialog for adding
 * are one screen. A section says which records a screen holds and how: the
 * page stays the unit everything else works by (its contract, its code, who
 * may open it, the workflows launched from it), and a record opened inside it
 * keeps a link of its own through `param` (`/ops/support?ticket=<id>`).
 */
export const PageSection = z.object({
  /** Stable within the page: `tickets`, `ticket`, `refunds`. */
  key: z.string().min(1),
  /** What a person calls this part: "Open tickets", "Refunds". */
  label: z.string().min(1),
  /** The records this section shows. Omit for a summary of several. */
  entity: EntityId.optional(),
  /** How it shows them. */
  shows: z
    .enum(["list", "board", "calendar", "map", "record", "summary", "form"])
    .default("list"),
  /**
   * Where it sits: the screen's main area, a tab beside it, a panel that opens
   * over or beside the main area when a record is chosen, or a dialog a
   * control opens.
   */
  placement: z.enum(["main", "tab", "panel", "dialog"]).default("main"),
  /** For a panel: the section whose chosen record it opens. */
  opensFrom: z.string().optional(),
  /**
   * For a panel showing one record: the query parameter that opens it from a
   * link (`ticket` -> `?ticket=<id>`), so a notification or a shared link
   * lands on the record inside its screen.
   */
  param: z.string().optional(),
  /** Records of `entity` are added in this section, in a form on the screen. */
  addsHere: z.boolean().optional(),
  /**
   * Its records change while someone watches — orders arriving on a board, a
   * rider moving, a queue filling — so the screen reads them again by itself
   * (`useLive`) instead of only when the person does something.
   */
  live: z.boolean().optional(),
  /**
   * The menu entry this section answers, by its label path in
   * `navigation.tree` ("Admin Console > Offers & Campaigns"), when a tab of
   * the screen is its own menu destination.
   */
  menuEntry: z.string().optional(),
  /**
   * What a person does here, in their own words: "Accept order", "Mark
   * ready", "Approve refund". Each is something a workflow does; naming them
   * is how the screen asks for the workflows its job needs, not only the ones
   * that create a record.
   */
  actions: z.array(z.string()).default([]),
  /**
   * Shown only to these roles; empty means everyone the screen is for.
   *
   * ONE SCREEN, SEVERAL PEOPLE. A screen is a job, and some jobs are shared
   * with a part only one of the people needs: the support screen an agent
   * and a lead both work in, where only the lead approves refunds. Without
   * this the part is either shown to everyone or given a screen of its own,
   * which is the page-per-record plan this field set out to replace. Hiding
   * a section is what a person sees, not what they may read — the entity's
   * own rules still decide which records reach them.
   */
  roles: z.array(RoleId).default([]),
});

export const PageContract = z.object({
  id: PageId,
  name: z.string(),
  route: z.string().describe("URL path, e.g. /candidates or /candidates/[id]"),
  purpose: z.string().describe("Why this page exists, in business terms"),
  pattern: PagePattern.optional(),
  /** The domain reference item this answers, by its exact name (`domainReference`). */
  reference: z.string().optional(),
  /** On an `auth` page: which of the two it is. */
  auth: z.enum(["login", "signup"]).optional(),
  module: ModuleId.optional(),

  /** Roles for whom this page is meaningful. */
  /**
   * §100 — who may reach this page at all.
   *
   * Auth is a property of a page, not of an application. Some apps are
   * entirely gated (an internal tracker), some are entirely open (a marketing
   * site or a calculator), and the common case is neither: a storefront browses
   * publicly and gates checkout, a SaaS product markets publicly and gates the
   * product. The scaffold's middleware assumed "gate everything" with one
   * hardcoded matcher, which quietly makes the third case impossible.
   *
   * Defaults to `authenticated`, and the default matters: a page that is
   * accidentally public leaks data, while a page that is accidentally gated is
   * a visible annoyance someone reports. Being open has to be stated.
   */
  access: z
    .enum(["public", "authenticated", "role_restricted"])
    .default("authenticated"),

  /** Roles for whom this page is meaningful; required by `role_restricted`. */
  users: z.array(RoleId).default([]),

  /**
   * Whether this page is where its audience arrives.
   *
   * An application has as many front doors as it has audiences, and `access`
   * already says which audience a page serves — so the entry is per-access,
   * not one global landing page. A survey tool has two: the author signs in
   * and lands on a dashboard, while a respondent follows a link straight to
   * `/survey/[slug]` and must never meet a login screen or an app shell for a
   * product they cannot reach.
   *
   * Nothing recorded this, so every consumer guessed. `nav-flow.json` had no
   * entry at all; the error page's "back to the application" link took the
   * first route in the list and produced `/survey/[slug]` — a route PATTERN,
   * which Next refuses as an href and which threw at runtime. That was fixed
   * by refusing to link a pattern, which treated the symptom: the real fault
   * is that the gated entry was never stated, and a gated entry is by
   * definition a concrete URL.
   */
  entry: z
    .boolean()
    .default(false)
    .describe("This page is where its audience (see `access`) arrives"),

  /**
   * The pages this page leads to — the arrows, not the list.
   *
   * `nav-flow.json` has carried a `transitions` field since it was written and
   * the projection has always emitted `[]`, so navigation was an index of six
   * pages with no statement of how anyone moves between them. A list of pages
   * is not a flow: it cannot answer "where does Add Survey go", cannot render
   * a breadcrumb, and gives §113's Blueprint↔Preview linking nothing to link
   * along.
   *
   * Page ids rather than routes, so a route rename does not silently break
   * every arrow pointing at it.
   */
  navigatesTo: z
    .array(PageId)
    .default([])
    .describe("Pages reachable from this one, by id"),

  /**
   * What must already be true for this page to mean anything.
   *
   * An approval screen is not a page you can look at; it is a page you can
   * look at once something has been submitted. Against an empty or freshly
   * seeded application it renders its empty state, and every reviewer of it —
   * a person, a screenshot, a vision critique — sees a correct rendering of
   * nothing and has no way to tell that from the page being broken.
   *
   * The contract had no way to say this. `states` is the render states
   * (loading, empty, populated, error) and `dispatches` is the workflow this
   * page *launches*, not one it waits on. So a page could not declare its own
   * precondition, and anything wanting to satisfy one had to guess: run
   * workflows until something looked right, or infer a state from a field
   * being called `status`. Both are the guessing this architecture exists to
   * refuse, and neither is checkable.
   *
   * Said here, it is checkable. Verification can ask whether the state is one
   * the entity actually declares and whether `producedBy` is a workflow that
   * exists; the preview sweep can open the page against a record in that state
   * rather than whichever row came back first, and say precisely what is
   * missing when there is none.
   *
   * Only for a page that genuinely has one. Most pages do not: a list is a
   * list whether or not anything has happened yet, and declaring a
   * precondition it does not have makes it unreviewable for no reason.
   */
  requires: z
    .object({
      entity: EntityId.describe("The entity a record must exist of"),
      state: z
        .string()
        .describe(
          "The value that record must hold — one of the entity's own " +
            "enumValues, not a state invented here",
        ),
      producedBy: WorkflowId.optional().describe(
        "The workflow that puts a record into that state, when one does. " +
          "Without it the precondition can be checked and waited on but not " +
          "satisfied.",
      ),
    })
    .optional()
    .describe(
      "A precondition this page needs before it shows anything (§107). " +
        "Omit unless the page genuinely has one.",
    ),

  /**
   * How this page is shown when something opens it.
   *
   * A detail view is not always a route. "Click the row, see the record in a
   * side panel" and "click the row, go to a page" are different applications,
   * and the contract could only express the second — so every detail became a
   * route with its own schema, its own URL and a full navigation away from the
   * list the user was reading.
   *
   * `page` stays the default because a URL is shareable and a drawer is not;
   * being modal has to be chosen.
   */
  presentation: z
    .enum(["page", "drawer", "modal"])
    .default("page")
    .describe("page = its own route; drawer/modal = opened over the caller"),

  /**
   * Records of this page's primary entity are added HERE — a panel over the
   * list, or the workspace opening empty — not on a page of their own.
   *
   * The planner offered every entity a list, a detail and an "Add a {name}"
   * page, filled whole, so a brief that named everything got a `/new` route
   * for every record: Mozato (forge-v3, 2026-10-06) planned 106 pages, 21 of
   * them a create form beside a list of the same record, and 46 for the back
   * office alone. A create form is one task on the list it fills, not a page;
   * it earns a route only when adding is a job of its own (several steps, or
   * a form someone outside fills in to ask for something).
   *
   * Set by the page-set decision; the workflow that creates the record
   * launches from this page, the contract lists adding among its tasks, and
   * the page's code carries the form.
   */
  addsHere: z
    .boolean()
    .optional()
    .describe(
      "Records of this page's primary entity are added on this page (a panel " +
        "over the list, or this workspace opening empty) instead of on a page " +
        "of their own",
    ),

  /**
   * The parts of this screen — records as lists, panels, tabs and dialogs
   * (see `PageSection`). Empty for a page that shows one thing.
   */
  sections: z.array(PageSection).default([]),

  /**
   * The menu entry this screen answers, by its label path in
   * `navigation.tree` ("Restaurant Partner > Menu & Catalog").
   *
   * THE MENU IS DESIGNED BEFORE THE PAGES, and linked to them by page id —
   * which nothing wrote: Mozato's 56 menu entries (forge-v3, 2026-10-06)
   * pointed at no page, so its rail would have been labels going nowhere.
   * The planner names the entry each screen answers as it plans the screen,
   * and the entry is linked when the page lands.
   */
  menuEntry: z.string().optional(),

  /**
   * Saved views over this page's data — the same list, filtered differently.
   *
   * Without this a filtered variant has nowhere to live, so the only way to
   * express "recruiters need to see overdue jobs" is another page. A workshop
   * tracker came back with `/jobs`, `/jobs/mine`, `/jobs/unassigned`,
   * `/jobs/overdue`, `/jobs/ready-for-collection` and
   * `/jobs/awaiting-decision` — six routes, one list, six page authorings.
   * The component library could always do this: `FilterBar.savedViews` and
   * `SavedViewsPicker` exist and went unused because the contract had no way
   * to ask for them.
   *
   * A page earns its route when it has a different job, a different primary
   * entity, or a different audience. A different filter over the same list is
   * a view.
   */
  views: z
    .array(
      z.object({
        /** Stable within the page; becomes the saved view's id. */
        key: z.string(),
        /** What a user calls it: "Overdue", "Assigned to me". */
        label: z.string(),
        /**
         * Field -> value the list is narrowed by.
         *
         * String values, because that is what `FilterBar.savedViews[].filters`
         * accepts — a boolean here validates in the Blueprint and is rejected
         * at render, which is the split that has cost most of the debugging on
         * this path. Write "true", not true.
         */
        filter: z.record(z.string(), z.string()).default({}),
        /** The view shown when the page opens, if any. */
        isDefault: z.boolean().default(false),
      }),
    )
    .default([]),
  /**
   * The workflow this page starts, when it starts one.
   *
   * Not inferable from the workflow's steps. `Bike Drop-off Intake` begins by
   * searching for the owner and registering a Customer, so its first mutating
   * step names Customer while the page that starts it is `/jobs/new` — a rule
   * over step order binds the drop-off wizard to whichever flow happens to
   * touch Job first. The workflow knows its own entry point and says so in
   * prose ("started from the New Drop-off wizard (/jobs/new)"), which no later
   * stage can read.
   *
   * Declared here because the agent writing the page contract already knows
   * which process it opens. A form on this page dispatches it on submit; the
   * button that navigates here does not, since a twelve-step intake needs the
   * fields filled first.
   */
  dispatches: WorkflowId.optional(),

  /** The jobs a user comes here to do — drives composition, not decoration. */
  primaryTasks: z.array(z.string()).default([]),

  /** What the page says, fact by fact, and where each comes from (see PageContentSource). */
  content: z.array(PageContentItem).default([]),

  data: z
    .object({
      primaryEntity: EntityId.optional(),
      supportingEntities: z.array(EntityId).default([]),
    })
    .default({ supportingEntities: [] }),

  actions: z.array(z.string()).default([]),

  /**
   * §33 — the states a page must handle. Declaring them here is what stops
   * "empty state" and "permission denied" from being discovered later and
   * patched in by a post-generation pass.
   */
  states: z
    .array(
      z.enum(["loading", "empty", "populated", "error", "permission_denied"]),
    )
    .default(["loading", "empty", "populated", "error"]),

  /**
   * What each state shows, in a sentence — keyed by a state above, or by a
   * moment of a screen the list does not name ("noSelection": the list with
   * no record opened beside it).
   *
   * THE AUTHOR WANTED TO SAY IT, AND HAD NOWHERE TO. Asked for a screen's
   * states, the contract author wrote `{empty: "No orders yet — …"}` and
   * `"detail-empty: panel open with no customer selected"`, and both were
   * refused by the enum above: two of ToroCommerce's nine contracts were lost
   * to it (forge-v3, 2026-10-07). The names stay a closed set the build can
   * act on; what they look like is here, for the page writer.
   */
  stateNotes: z.record(z.string(), z.string()).optional(),

  /**
   * Which form factors this page is for.
   *
   * EACH KEY CARRIES ITS OWN DEFAULT, and that is load-bearing rather than
   * tidy. The object-level default below only applies when `responsive` is
   * absent entirely; an agent that wrote `{desktop: "primary"}` — a perfectly
   * sensible thing to say about a page — had the WHOLE NODE rejected for
   * `'tablet' is a required property`, and `page_details` re-ran from
   * scratch. Measured on a one-page calculator: 74s for the node, about half
   * of it re-doing work that was never wrong, for two keys whose values the
   * contract was already willing to assume.
   *
   * The defaults were always stated. They just did not apply where the
   * mistake actually happens, which is a partial object rather than a missing
   * one.
   */
  responsive: z
    .object({
      desktop: z
        .enum(["primary", "supported", "adaptive", "unsupported"])
        .default("primary"),
      tablet: z
        .enum(["primary", "supported", "adaptive", "unsupported"])
        .default("supported"),
      mobile: z
        .enum(["primary", "supported", "adaptive", "unsupported"])
        .default("adaptive"),
    })
    .default({ desktop: "primary", tablet: "supported", mobile: "adaptive" }),

  /** §45 — provenance when the page came from a connected design: a Figma
   *  frame's node id, or a UX Pilot design id. Resolved against
   *  `designSources[].frames[].nodeId`, whichever provider holds it. */
  figmaFrame: z.string().optional(),
  /**
   * THE PAGE IS ITS OWN WHOLE SCREEN: it draws its own header, so a public
   * page gets no public frame (the application's menu of public pages and its
   * page width) around it. An employer's careers site is the employer's, not
   * the platform's; framed, it showed a bar listing "Splash", "Candidate App
   * Home"… above the employer's own header, in a boxed column (DITANS CP-1,
   * 2026-11-17). A page with a `figmaFrame` already is one; this says so for a
   * page drawn where the design could not be connected. A signed-in page that
   * says so is shown without its portal's sidebar and top bar, as an
   * onboarding step drawn bare is (DITANS RT-01/RT-05, 2026-12-01).
   */
  wholeScreen: z.boolean().optional(),
  /**
   * THE OTHER DRAWN FRAMES THIS PAGE IS MADE OF. A design draws a screen
   * several times — with its dialog open, on its second tab, at step three of
   * its wizard, empty — and each drawing is a frame. One page per frame made
   * a job's "Pause" dialog a page of its own; here it is part of the job's
   * page, as what it is (`as`), with what a person calls it (`label`) and,
   * when it is one of the page's `sections`, that section's `key`.
   * `figmaFrame` stays the page's main frame.
   */
  frames: z
    .array(
      z.object({
        frame: z.string(),
        as: z.enum(["tab", "panel", "dialog", "drawer", "step", "state"]),
        label: z.string().default(""),
        section: z.string().optional(),
      }),
    )
    .optional(),
  /**
   * Per-page override of `application.uiDesigner`. Absent means "follow the
   * application". Set when the user asks for one page to be drawn by the
   * other designer — "redraw the dashboard with UX Pilot" — so the choice is
   * on the page it concerns and a rebuild honours it without re-asking.
   *
   * Intent, not provenance: `pageLayouts[].composedBy` records who actually
   * produced the tree. The two differ exactly when a designer was asked for
   * and could not deliver, and that difference is the visible fallback.
   */
  designedBy: UiDesigner.optional(),

  components: z.array(ComponentId).default([]),
  ...artifactBase,
  phone: z
    .object({
      experience: z.enum(["screens", "map_first"]).default("screens"),
      covers: z.array(z.string()).default([]),
    })
    .strict()
    .describe("How the PHONE app draws this page (the web is not affected). `experience: \"map_first\"`: the page is the whole map-first home of a person out and moving (a driver, a courier, a technician on the way): one screen whose map fills the glass and whose bottom sheet changes with where the job is. `covers` names the pages that are STATES of that job (an incoming offer, the current trip, the live position): they get no screen or tab of their own on the phone, and their data and controls become states of this screen's sheet.")
    .optional(),
});

// ===========================================================================
// §11 · navigation
// ===========================================================================

export type NavNodeT = {
  label: string;
  page?: string;
  icon?: string;
  view?: string;
  section?: string;
  tab?: boolean;
  roles?: string[];
  children?: NavNodeT[];
};

export const NavNode: z.ZodType<NavNodeT> = z.lazy(() =>
  z.object({
    label: z.string(),
    page: PageId.optional(),
    icon: z.string().optional(),
    /**
     * A saved view of the page (a key of its `views`), when the destination is
     * the page filtered — "My listings" is `/tools?view=mine`, not `/tools`
     * again. Two entries naming one route lit together and collided.
     */
    view: z.string().optional(),
    /**
     * A section of the page (a key of its `sections`), when the destination is
     * one tab of a screen — "Coupons" is `/ops/marketing?tab=coupons`.
     */
    section: z.string().optional(),
    /** One of the bottom tab bar's destinations, when `navigation.mobile` is `tabs`. */
    tab: z.boolean().optional(),
    /** Visible only to these roles; empty means all authenticated roles. */
    roles: z.array(RoleId).default([]).optional(),
    children: z.array(NavNode).default([]).optional(),
  }),
);

export const Navigation = z.object({
  style: z.enum(["sidebar", "topbar", "hybrid"]).default("sidebar"),
  tree: z.array(NavNode).default([]),
  /** Landing route per role — resolved deterministically, never guessed. */
  initialRoute: z.record(z.string(), z.string()).default({}),
  /**
   * How a phone navigates: `tabs` is a bottom tab bar of the destinations
   * the architect marks `tab: true` (a mobile-first product), `drawer` the menu
   * behind a hamburger. Unset, it follows the pages' own declarations: tabs
   * when most say a phone is their primary device.
   */
  mobile: z.enum(["tabs", "drawer"]).optional(),
});

// ===========================================================================
// §11 · components + §38 UI Registry
// ===========================================================================

export const ComponentDef = z.object({
  id: ComponentId,
  name: z.string(),
  /** Library component this maps onto (§38 registry key). */
  registryKey: z.string().optional(),
  purpose: z.string().default(""),
  /** §46 — Figma component this was derived from. */
  figmaComponent: z.string().optional(),
  ...artifactBase,
});

/** §38 — reusable UI elements available to A2UI. Reuse before invention. */
export const UiRegistry = z.object({
  components: z.array(z.string()).default([]),
  patterns: z.array(z.string()).default([]),
});


// ===========================================================================
// §34 · pattern templates — the structure A2UI authors, once per pattern
// ===========================================================================

/**
 * The closed set of holes a template may leave for the planner to fill.
 *
 * A PageContract states intent; a page schema is a node tree. Something has to
 * bridge them, and the choice is where to put the model. Composing every page
 * with an LLM is what the old platform did: cost scaled with page count, two
 * pages of the same kind came out structurally different, and the component
 * prop schemas had to be loosened to absorb the misses — `columns` arriving
 * null, `rows` being stripped, all recorded in the library's own comments.
 *
 * So the model authors *structure* (one template per pattern the app uses) and
 * a deterministic planner instantiates it per page. That only works if the
 * holes are a fixed vocabulary: an unrecognised `$whatever` is a hard failure,
 * because a placeholder the planner cannot resolve would otherwise reach the
 * renderer as a literal string.
 *
 * `{{…}}` bindings are *not* placeholders — those are the engine's own runtime
 * interpolation and pass through untouched.
 */
export const PLACEHOLDERS = [
  /** From the PageContract. */
  "$page.name",
  "$page.purpose",
  /** From the page's primary entity. */
  "$entity.name",
  "$entity.plural",
  /** Field selections the planner derives from the entity. */
  "$titleField",
  "$subtitleField",
  "$summaryFields",
  "$formFields",
  "$columns",
  /** Inside a `repeat`, the current element. */
  "$item.label",
  "$item.value",
  "$item.id",
] as const;

/** What a `repeat` may iterate. Each maps to a list the planner can build. */
export const RepeatSource = z.enum([
  /** Every action the page declares, in contract order. */
  "actions",
  /**
   * Only the actions that mutate something. A Page Contract's `actions` mixes
   * intents of different kinds — `create_role` needs a button, but
   * `filter_by_status` and `sort_by_created_at` are affordances the table
   * already provides. Repeating a toolbar over all of them yields six buttons
   * where the page wanted one.
   */
  "primaryActions",
  "widgets",
  "relatedCollections",
  "columns",
  "formFields",
  "states",
  /** The saved views this page declares — one control per view. */
  "views",
]);

/**
 * A node in a pattern template.
 *
 * Deliberately the same shape the engine renders (`type` / `props` /
 * `children`) plus `repeat`, so instantiating a template is substitution
 * rather than translation — and so a template can be validated against the
 * real component catalog before any page exists.
 */
export interface TemplateNodeShape {
  type: string;
  props?: Record<string, unknown>;
  children?: TemplateNodeShape[];
  repeat?: z.infer<typeof RepeatSource>;
  visibleIf?: string;
}

export const TemplateNode: z.ZodType<TemplateNodeShape> = z.lazy(() =>
  z.object({
    /** Must name a component in the emitted component catalog. */
    type: z.string(),
    props: z.record(z.string(), z.unknown()).default({}),
    /** Positional — the library composes with children, not named slots. */
    children: z.array(TemplateNode).default([]),
    /**
     * Emit this subtree once per element of the named list, with `$item.*`
     * bound to the element. Absent means emit exactly once.
     *
     * A bare name rather than `{ over: … }`. The wrapper carried exactly one
     * field and bought nothing, and the first author handed the contract
     * reached straight past it and wrote `repeat: "actions"` — which is the
     * shape a reader would expect. The schema was the thing that was wrong.
     */
    repeat: RepeatSource.optional(),
    /** Engine-native conditional; passed through unresolved. */
    visibleIf: z.string().optional(),
  }),
);

/**
 * One §39 page pattern, expressed against the component catalog.
 *
 * Per-app: A2UI authors a template for each distinct pattern the app's pages
 * actually use, so an ATS and a banking app can differ structurally. What they
 * cannot do is differ *within* an app — every `entity_list` page instantiates
 * the same template, which is where the consistency comes from.
 */
export const PatternTemplate = z.object({
  /** Natural key — the §39 pattern this template realises. */
  pattern: PagePattern,
  /** Why this structure, in terms of the jobs the pattern serves. */
  rationale: z.string().default(""),
  /**
   * What a page must supply for this template to instantiate. A page whose
   * contract cannot satisfy these is a planner error, not a silent empty pane.
   */
  requires: z
    .object({
      primaryEntity: z.boolean().default(false),
      widgets: z.boolean().default(false),
      relatedCollections: z.boolean().default(false),
    })
    .default({}),
  root: TemplateNode,
  ...artifactBase,
});

/**
 * A page authored in full, rather than instantiated from a pattern.
 *
 * The pattern route buys consistency and determinism: one template, every page
 * of that kind identical, a rebuild byte-for-byte the same. It pays for that
 * with fit. `record_workspace` ended up covering nine pages that were really
 * two jobs — five create/edit forms and four read-heavy workspaces — and the
 * single template it produced carried a `Form` that suited only half of them.
 *
 * So a page may instead carry its own authored tree. The trade is explicit:
 * per-page authoring costs a model call per page and gives up byte-identical
 * re-projection, and in exchange nothing is forced through a shape it does not
 * fit. What it does *not* give up is the gate — an authored tree is validated
 * against the same component catalog, the same child contracts and the same
 * prop schemas as a template. That gate is what makes this safe now and its
 * absence is what made per-page composition fail before.
 *
 * The placeholder vocabulary stays available. An author that writes
 * `$columns` gets the entity's real columns rather than its recollection of
 * them, so the mechanical parts stay correct by construction even here.
 */
/**
 * One fetch this page's tree binds to.
 *
 * Carried on the layout rather than re-derived at projection time. The
 * composer's binder rewrites each pointer into a `{{name}}` and emits the
 * source behind it in the same pass, so it is the only place the tree and its
 * fetches are known together. Re-deriving them from the tree meant matching
 * binding names against entity names, which kept `plants` and silently dropped
 * four aggregate counts and two further lists — and shipped the tree that read
 * all seven, so a real page rendered the literal text "{{overdue.value}}".
 */
export const PageDataSource = z.object({
  name: z.string(),
  entity: z.string(),
  /**
   * WHAT THE APPLICATION CAN ACTUALLY FETCH. This was list|get|aggregate, and
   * `series` — the grouped aggregate every chart binds to — was missing.
   *
   * Measured on a real 50-page application: 130 committed dataSources and not
   * one `series`. `schema_prompt.ts`'s CHART DATA block instructs the page
   * author to emit exactly {op:"series", groupBy, bucket, agg}, the runtime
   * has a full resolver for it (SeriesSource in data-engine.ts), eight modules
   * produce it, and `PageDataSource` right here refused it:
   *
   *   BlueprintInvalid: pageLayouts/36/dataSources/4:
   *     Additional properties are not allowed ('agg', 'groupBy' were unexpected)
   *
   * The pipeline asked for a shape and then refused it, and the page carrying
   * it was lost — four of fourteen 404ing routes on that application. It is
   * also why `dashboard_no_chart` could not be satisfied by composing better:
   * a dashboard cannot have a chart if a chart's source cannot be committed.
   *
   * `../page.ts` has described the full shape all along; this is the second
   * copy, and it fell behind. Kept narrower than that one on purpose — the
   * Blueprint requires name+entity+op and does not carry the mutation ops —
   * so the two are not merged, but the read ops must agree.
   */
  op: z.enum(["list", "get", "aggregate", "series", "similar"]),
  /**
   * op:"similar" — the embedding field to rank by. The query comes from the
   * page's URL: `image` (a stored file id, written by a FileUpload with
   * `search`) or `q` (text, written by an Input of type "search"). With no
   * query the source is empty.
   */
  field: z.string().optional(),
  filter: z.record(z.unknown()).optional(),
  metrics: z.record(z.unknown()).optional(),
  limit: z.number().int().optional(),
  orderBy: z.record(z.unknown()).optional(),
  /** op:"series" — the GROUP BY column. Ignored when agg.fn is running_sum. */
  groupBy: z.string().optional(),
  /** Set when groupBy is a date/timestamp column. */
  bucket: z.enum(["day", "week", "month"]).optional(),
  agg: z
    .object({
      fn: z.enum(["count", "sum", "avg", "min", "max", "running_sum"]),
      field: z.string().optional(),
    })
    .optional(),
  /** Order column for running_sum only; defaults to createdAt. */
  orderByCol: z.string().optional(),
  sort: z.enum(["label", "value"]).optional(),
});

/**
 * A value that lives on the SCREEN and nowhere else.
 *
 * Every action this platform could express was server-side and record-shaped:
 * a control runs a workflow, or it navigates. So an application whose
 * behaviour is arithmetic over what is on screen — a calculator, a converter,
 * a tip splitter — had no way to be described at all, and the pipeline did
 * the only thing the vocabulary allowed: it invented a `CalculatorSession`
 * TABLE to hold the display value and the pending operator, turned every
 * keypress into a server workflow against a row that was never created, and
 * produced twenty-eight minutes of application that could not work.
 *
 * `clientState` is the missing word. A declared value with a starting point,
 * changed by `ClientAction`s on the controls, read by bindings as
 * `{{state.<name>}}`. It is never persisted and never sent anywhere: when the
 * page closes, it is gone, which is exactly what "does not store anything"
 * means.
 *
 * ORTHOGONAL TO `dataSources`, deliberately. A page declaring only
 * `dataSources` is the server-backed screen this platform has always built. A
 * page declaring only `clientState` is a tool. A page declaring BOTH is the
 * hybrid — a form that computes a total as you type and then submits it to a
 * workflow — and needs no third mode to say so, because the two lists already
 * say it between them.
 */
export const ClientStateValue = z.object({
  /** Bound as `{{state.<name>}}`. Unique within the page. */
  name: z.string().min(1),
  /**
   * What kind of value it holds. The renderer starts it at a typed empty
   * (`""`, `0`, `false`) when `initial` is absent, so a declared value is
   * never `undefined` on the first paint — a display bound to `undefined`
   * renders as nothing and reads as a broken screen.
   */
  type: z.enum(["string", "number", "boolean"]),
  /** Where it starts. A calculator's display starts at `"0"`, not empty. */
  initial: z.union([z.string(), z.number(), z.boolean()]).optional(),
  /** What this value is for, in the words the requirement used. */
  description: z.string().default(""),
});

/**
 * What a control does to the screen's own state when it is pressed.
 *
 * `set` writes a literal — the Clear key putting the display back to "0".
 * `compute` evaluates a formula over the current state and writes the result
 * — the digit keys appending, the equals key doing the arithmetic. The
 * formula language is the one `evaluateComputed` already runs in the browser
 * for a form's computed fields; nothing new is interpreted, and there is no
 * arbitrary code here by construction.
 *
 * A control may carry a client action AND a workflow. They are not
 * alternatives: "work out the total, then submit it" is one press.
 */
export const ClientAction = z.discriminatedUnion("kind", [
  z.object({
    kind: z.literal("set"),
    /** The `clientState` name being written. */
    target: z.string().min(1),
    value: z.union([z.string(), z.number(), z.boolean()]),
  }),
  z.object({
    kind: z.literal("compute"),
    target: z.string().min(1),
    /**
     * Read over the page's client state by name — `display + digit`,
     * `number(display) * 2`. The same expressions a computed form field uses.
     */
    formula: z.string().min(1),
  }),
]);

/**
 * What a control does when it is pressed: one change, or several at once.
 *
 * A LIST IS A SIMULTANEOUS ASSIGNMENT, NOT A SCRIPT. Every action in it reads
 * the state as it was WHEN THE CONTROL WAS PRESSED, so the order carries no
 * meaning and no action can depend on another's result. That is the property
 * that keeps this declarative: a reader never has to simulate a sequence to
 * know what a button does. Allowing each step to see the previous one's writes
 * would turn a page into a small imperative program, which is the thing this
 * contract exists to avoid.
 *
 * A single action was the first shape, and a live composition refused on it:
 * a calculator's Clear key sets `display` to "0", `error` to false and
 * `errorMessage` to "" — one press, three of the screen's own values, and no
 * honest way to say it. The composer wrote the list anyway, which is the right
 * instinct and was not expressible.
 *
 * Two actions writing the SAME value in one press are ambiguous under these
 * semantics and are reported as a finding rather than silently resolved by
 * position.
 */
export const ClientActions = z.union([ClientAction, z.array(ClientAction).min(1)]);

export const PageLayout = z.object({
  /** Natural key — the page this tree renders. */
  page: PageId,
  /** Why this structure, for this page, in terms of what the user asked for. */
  rationale: z.string().default(""),
  root: TemplateNode,
  /** The fetches `root` binds to, as the composer's binder resolved them. */
  dataSources: z.array(PageDataSource).default([]),
  /**
   * Values that live on this screen and nowhere else — see
   * :data:`ClientStateValue`. Empty for every server-backed page, which is
   * every page this platform could describe before it existed.
   */
  clientState: z.array(ClientStateValue).default([]),
  /**
   * Which composer produced this tree.
   *
   * Two can: A2UI, and the LLM page author that runs when A2UI declines or
   * fails. They emit the same shape, so a page nobody could compose properly
   * and a page composed well were indistinguishable in the Blueprint —
   * answerable only from run logs, which age out. §76 asks for divergence to
   * be legible, and "who designed this screen" is exactly that question.
   *
   * The same argument removed the deterministic pattern stub: a stubbed page
   * and a designed one looking alike was judged unacceptable. This closes the
   * remaining half of it.
   *
   * Empty on layouts written before this was recorded, which is honest — it
   * means unknown, not "the fallback".
   *
   * `deterministic` names a composer that NO LONGER EXISTS.
   * `blueprint/landing_page` assembled the entry point from the navigation
   * tree when nothing else composed it. It was deleted: it ran once against a
   * real Blueprint, emitted props no component has, and turned one dead route
   * into an application that would not compile — and a second composer is a
   * second answer to "what does this screen look like", which is the argument
   * that removed the deterministic pattern stub already.
   *
   * THE WORD STAYS. Documents written while it existed carry it, and every
   * commit validates the whole document — so dropping the value would refuse
   * every later write to those projects, on a section nobody is touching.
   * That failure has already cost this codebase two separate investigations
   * (`runtime.placeholders`, and this very field before it knew the word).
   *
   * An enum here is a vocabulary for what WAS written, not only for what can
   * be written now.
   */
  // `figma` / `uxpilot` — built from the frame or design it was designed
  // as, rather than composed from the catalog. A page carrying `figmaFrame`
  // takes this route and every other page takes A2UI, so the two are
  // genuinely different provenance and the distinction is worth keeping: a
  // screen that came from a drawing and a screen a model invented are not
  // the same claim.
  composedBy: z
    .enum(["a2ui", "agent", "deterministic", "figma", "uxpilot", ""])
    .default(""),
  /**
   * The Figma frame's own size, for a layout composed from one. `FigmaCanvas`
   * scales the page by (available width / frame width) and reads it off the
   * projected schema; the executor carries it here from the composer. Absent
   * for every A2UI page and for a frame with no recorded size — and, until it
   * was declared, present-but-forbidden: fifteen of fifteen layout rows were
   * refused as "'canvas' was unexpected" on the first run that wrote it.
   */
  canvas: z
    .object({
      width: z.number().positive(),
      height: z.number().positive(),
      // How the frame meets a viewport narrower than itself. `fluid`: the
      // page reflows — a drawn box is a maximum, not a size — which is what
      // an auto-layout frame supports. `scale`: the frame is a positioned
      // picture and shrinks as one. Absent means `scale`, the older behaviour.
      fit: z.enum(["scale", "fluid"]).optional(),
    })
    .optional(),
  ...artifactBase,
});

/**
 * §34 — a page written as React by the UI engineer, against the component
 * library and the app's typed SDK (`src/sdk`, projected from this document).
 *
 * Two modules, because a Next.js page that loads data on the server cannot
 * also hold the hooks its interactions need. `load` is `load.ts`: a server
 * function that reads through `@/sdk/server` and returns the view's props
 * (or null for a 404). `view` is `view.tsx`, a client module: the screen
 * itself, composed from the app's UI kit and `@tentoroforge/library`, running
 * workflows through `@/sdk/client`. The route's `page.tsx` joining them is
 * projected, not authored, so every coded page gets the same frame.
 *
 * The SDK is typed from the Blueprint — entities, workflow inputs, page
 * routes — so what this code may say about the application is checked by
 * the TypeScript compiler before it is accepted: a field the entity lacks,
 * a workflow input a form does not collect, a route that does not exist.
 *
 * A page with no row here renders its `pageLayouts` tree, which every page
 * has; the code is the designed page, the layout is its floor.
 */
/**
 * A file of the application's FRAME the application owns — its own version of
 * the signed-in layout, the public header, the phone's tab bar. The frame is
 * the platform's until someone asks for something only that app should have
 * ("centre the menu", "a search box in the top bar"); from then on that file
 * is this row's, re-projected from here and never replaced by the platform's.
 */
export const FrameCode = z.object({
  /** Natural key — the frame file's path in the app, e.g. `src/app/(dashboard)/layout.tsx`. */
  file: z.string(),
  /** What was asked of it, in the person's words. */
  rationale: z.string().default(""),
  /** The whole file. */
  code: z.string(),
});

/**
 * ONE PART OF THIS APPLICATION'S OWN COMPONENT KIT — its page head, its stat
 * card, its list row, its status pill, written once for this product and
 * composed by every page.
 *
 * Every page used to be designed alone by a writer optimising for correctness,
 * so consistency could only happen by luck and each page re-decided what a
 * panel looks like. Measured against a hand-designed application (Criterion
 * CARES, 2026-11-04): its kit is 34 exports imported by 14 of its 22 pages, and
 * the one move that turned it from plain to designed. The pipeline had no stage
 * that did this and no generated application had a single shared component.
 */
export const KitPart = z.object({
  /** Natural key — the file's name under `src/components/app/`, e.g. `Panel.tsx`. */
  file: z.string(),
  /** What this part is for, in one line. */
  purpose: z.string().default(""),
  /** The names it exports, so a page writer can be handed the kit's vocabulary. */
  exports: z.array(z.string()).default([]),
  /** The whole file. */
  code: z.string(),
});

/**
 * The kit itself: the application's own parts, and the colours they are drawn
 * in.
 *
 * `palette` is the one place those colours live. A page is held to the semantic
 * token classes and may never name a colour; the kit MAY, because a kit is one
 * file set that can be read, contrast-checked and rethemed at once — but only
 * through here. The projector writes each entry as `--kit-<name>` beside the
 * design tokens and as a `C` constant for inline styles, so a part says
 * `bg-[var(--kit-wash)]`, never a hex of its own. This is the same bargain the
 * drawn-page path already makes: your own values, enumerated in advance.
 */
export const ComponentKit = z.object({
  /** Why the kit is shaped this way — the register and rhythm it serves. */
  rationale: z.string().default(""),
  /** Name → `#rrggbb`. Tints, washes and inks this product needs beyond the roles. */
  palette: z.record(z.string(), z.string()).default({}),
  parts: z.array(KitPart).default([]),
});

export const PageCode = z.object({
  /** Natural key — the page this code renders. */
  page: PageId,
  /** Why the page is built this way, in terms of what the user asked for. */
  rationale: z.string().default(""),
  /** `load.ts` — the server half: `export async function load(ctx)`. */
  load: z.string().min(1),
  /** `view.tsx` — a client component, the screen itself. */
  view: z.string().min(1),
  /**
   * A large screen's parts, by section key: `parts/<key>.tsx`, each a client
   * component the frame (`view`) renders as `<Part data={props} />`.
   *
   * ONE REPLY HAS A CEILING. A screen holding five tables with their dialogs
   * is five of yesterday's pages in one file, near the writer's output limit,
   * and every repair resent all of it. Split along the planner's own sections
   * (`PageSection`), each part is written, compiled and changed on its own.
   * Empty for a page that is one file.
   */
  parts: z.record(z.string(), z.string()).default({}),
  /**
   * WHERE THIS PAGE DEPARTED FROM THE DIRECTION, AND WHY.
   *
   * `ui_direction` and `page_details` decide a whole app's anatomy and the
   * writer was told to implement it, so the one agent that can see the page
   * as a page had no way to say "not here". A direction is a default now: a
   * departure is allowed and recorded, so it can be read back, argued with
   * and — when a product keeps departing the same way — folded into the
   * direction itself.
   */
  departures: z
    .array(z.object({ from: z.string(), why: z.string() }))
    .describe(
      "Each place this page did not follow the direction or the planned sections, with the "
      + "reason in terms of this page's job. Empty when it followed them.",
    )
    .default([]),
  /**
   * WHAT THIS PAGE LEFT OUT, AND WHY.
   *
   * Taking something away is the commonest way to improve a crowded screen
   * and the writer was forbidden it: `_dropped_controls` let a control vanish
   * only when the user's ask named it, so removal was something to be
   * requested and never something a designer could propose. Declared here it
   * is a move the page may make, and action integrity still checks that
   * everything the contract promises can be reached.
   */
  removed: z
    .array(z.object({ what: z.string(), why: z.string() }))
    .describe(
      "Controls, fields or sections this page deliberately does not show, each with why it "
      + "earns nothing here. Never something the page's contract requires.",
    )
    .default([]),
  /**
   * COLOURS THIS PAGE NEEDED THAT THE PALETTE DID NOT HAVE.
   *
   * A page may not name a hex — that is why a palette applies at all — and
   * the kit is written before any page, so a writer that needed one more
   * tint had nowhere to put it. Declared here it is projected as
   * `--kit-<name>` beside the kit's own, and the page still names no colour:
   * it asks for one by job and reaches it by token.
   */
  needsColours: z
    .array(z.object({ name: z.string(), value: z.string(), why: z.string() }))
    .describe(
      "Colours this page needs that no role or kit entry gives it: `name` in camelCase, "
      + "`value` a #rrggbb, `why` the job it does. Reached as `bg-[var(--kit-<name>)]`.",
    )
    .default([]),
  ...artifactBase,
});

/**
 * DRAWN VIEWS — A DESIGN CONVERTED TO REACT, BEFORE ANYTHING IS INFERRED FROM IT.
 *
 * A design connected as the specification is the page's markup, not a brief
 * for a writer: one pilot's page writer, shown the frames and held to them,
 * still re-authored every screen and drifted (D3, 2026-10-28). So each drawn
 * frame is converted to a React view that only displays — its example
 * content turned into typed props, its buttons into handlers — and never
 * rewritten. What the view needs is its CONTRACT: the records it shows, the
 * forms it collects and the actions it offers. The data model and the
 * processes are generated to back that contract, and the page is attached to
 * them by a binder that writes `load.ts` and wiring around the view
 * (`services/drawn`).
 */
export const DrawnField = z.object({
  /** The prop's key, camelCase: `seatsUsed`. */
  name: z.string().min(1),
  /** What the screen calls it: "Seats". */
  label: z.string().default(""),
  type: z.enum(["string", "text", "number", "money", "percent", "date", "datetime", "boolean",
                "enum", "email", "phone", "url", "image", "id"]).default("string"),
  /** For `enum`: the values the drawing shows (the pills, the chips). */
  options: z.array(z.string()).optional(),
  /** Several of the options at once — a list ("pick up to 3"). Chips drawn as
   *  one value let a second country unselect the first (DITANS QA D-09). */
  many: z.boolean().optional(),
  /** A field the form must be given. */
  required: z.boolean().optional(),
});

export const DrawnSlot = z.object({
  /** The prop's key: `tenants`, `selectedTenant`, `promoForm`. */
  name: z.string().min(1),
  /** `list`: rows of records; `record`: one record; `form`: what a person
   *  enters; `value`: one figure or line the screen shows. */
  kind: z.enum(["list", "record", "form", "value"]),
  /** What the screen calls it: "Tenants", "Entitlements". */
  label: z.string().default(""),
  /** What one row, the record or the form holds. Empty for a `value`. */
  fields: z.array(DrawnField).default([]),
  /** For a `value`: its type. */
  type: DrawnField.shape.type.optional(),
});

export const DrawnAction = z.object({
  /** The handler prop: `onNewTenant`, `onAddOverride`. */
  name: z.string().regex(/^on[A-Z]\w*$/),
  /** The words on what is pressed: "New tenant". */
  label: z.string().default(""),
  /** `navigate`: to another screen; `open`: a dialog, drawer or tab of this
   *  one; `submit`: sends a form; `run`: does something to a record. */
  kind: z.enum(["navigate", "open", "submit", "run"]),
  /** For `navigate` / `open`: the frame it leads to, when the prototype says. */
  target: z.string().optional(),
  /** For `navigate`: the screen of this app it opens (`/plans`), bound by hand
   *  when the prototype links nowhere — a shell's "Help" or "New job" did
   *  nothing because only menu rows were ever bound (DITANS QA D-68, 2026-11-02). */
  href: z.string().optional(),
  /** The slot it acts on: the list whose row it is on, the form it submits. */
  on: z.string().optional(),
});

export const DrawnContract = z.object({
  data: z.array(DrawnSlot).default([]),
  actions: z.array(DrawnAction).default([]),
});

export const DrawnView = z.object({
  /** A frame's reference (`1:2`, `FIGMA-002/1:2`), `shell`, or `component:<Name>`. */
  key: z.string().min(1),
  kind: z.enum(["screen", "shell", "component"]),
  /** For a screen: drawn inside its portal's sidebar and top bar. A screen
   *  drawn without them (onboarding, a public page) is shown as drawn, with
   *  no shell around it (DITANS D2, 2026-11-03). */
  framed: z.boolean().optional(),
  /** The React component's name: `TenantsEntitlementsView`. */
  name: z.string().min(1),
  /** The frame it was converted from (a screen's own; a shell's or a
   *  component's first). */
  frame: z.string().optional(),
  /** The component file, as written — the markup is the drawing's. */
  code: z.string().min(1),
  contract: DrawnContract.default({ data: [], actions: [] }),
  /** The drawing's own example content, in the contract's shape: what the
   *  view renders with before there is data, and the app's first sample rows. */
  sample: z.record(z.string(), z.unknown()).default({}),
  /** A shell's own read, written like a page's `load.ts`: `export async
   *  function load(ctx: PageContext)` returning the shell's records and values
   *  for the signed-in person (`{ user: {...}, organization: {...} }`). A slot
   *  it returns shows that; a slot it leaves out shows the drawing's sample.
   *  Without one, every visitor saw the design's sample person and
   *  organisation in the sidebar (wzml1sa6, 2026-10-30). */
  load: z.string().optional(),
  /** A hash of the deterministic conversion the view was made from, so a
   *  frame changed in Figma is seen as changed. */
  source: z.string().optional(),
  /** The product it frames (a shell) or is drawn in (a screen): the frame's
   *  `portal`. A design of several products has a shell for each. */
  portal: z.string().optional(),
  /** A shared component's file format (`drawn.components.FORMAT`): a build
   *  writes the files again when it changes. */
  format: z.number().int().optional(),
  ...artifactBase,
});

/**
 * ONE SCREEN DRAWN TWICE: for a phone and for a desktop. A design that draws a
 * product's app and its web version draws the same screens at both sizes —
 * the job search at 393 pixels and at 1440 — and they are one page, showing
 * the phone drawing on a phone and the desktop one elsewhere, on the same
 * records and processes. Which drawings are the same screen is decided once,
 * from what each shows, and kept here.
 */
export const DrawnPair = z.object({
  /** Natural key — the phone drawing's frame reference. */
  phone: z.string().min(1),
  /** The desktop drawing of the same screen. */
  wide: z.string().min(1),
  /** What makes them the same screen, in a sentence. */
  because: z.string().default(""),
  ...artifactBase,
});

/**
 * Zones on a map and what happens at them: written from what the brief says (`services/blueprint/geofence_plan.py`),
 * present only when the app reacts to something entering, leaving or coming near a place.
 *
 * A zone has coordinates only when the brief gave them; the rest are `needsDrawing` (the owner draws them on the zones
 * screen; nothing guesses where a restaurant is). A rule is bound to a zone by NAME and never finishes a job, takes payment
 * or marks someone present from a crossing alone: those wait for a confirmation that is not GPS.
 */
export const Geofencing = z.object({
  enabled: z.boolean().default(true),
  /** delivery | ride | fleet | attendance | retail | restricted */
  scenario: z.string().default(""),
  /** The phrases in the brief that said so. */
  evidence: z.array(z.string()).default([]),
  zones: z
    .array(
      z.object({
        name: z.string().min(1),
        radiusM: z.number().positive(),
        purpose: z.string().default(""),
        lat: z.number().min(-90).max(90).nullable().default(null),
        lng: z.number().min(-180).max(180).nullable().default(null),
        needsDrawing: z.boolean().default(true),
        rules: z
          .record(z.string(), z.number())
          .describe("How the zone behaves: approachM (metres out at which 'approaching' is raised), dwellSec (stay time), hysteresisM, minFixes, maxAccuracyM, staleMs, maxGapMs.")
          .default({}),
      }),
    )
    .default([]),
  rules: z
    .array(
      z.object({
        /** The zone's name; the rule is created only when that zone exists. */
        zone: z.string().nullable().default(null),
        onEvent: z.enum(["geofence.entered", "geofence.exited", "geofence.dwell", "geofence.approaching"]),
        action: z.record(z.string(), z.unknown()),
        note: z.string().default(""),
      }),
    )
    .default([]),
  notes: z.array(z.string()).default([]),
}).describe("Zones on a map and what happens at them, written from what the brief says; present only when the app reacts to something entering, leaving or coming near a place. A zone has coordinates only when the brief gave them (the rest are drawn by the owner). A rule never finishes a job, takes payment or marks someone present from a crossing alone.");

/**
 * A page as the phone shows it: one native screen per page, written as React
 * Native against the app's native SDK and kit (`templates/native`), beside the
 * web page's `PageCode`. One-to-one by design — the same Blueprint page, so the
 * same entities, workflows and rules, reached over the same HTTP API; the
 * parity check refuses a page that has a web screen and no native one.
 *
 * Present only when `mobile.native.enabled`.
 */
export const NativeCode = z.object({
  /** Natural key — the page this screen renders. */
  page: PageId,
  /** Why the screen is built this way, in terms of what the user asked for. */
  rationale: z.string().default(""),
  /** `src/screens/<page>.tsx` — a React Native component, the screen itself. */
  screen: z.string().min(1),
  /**
   * A large screen's parts, by section key: `src/screens/<page>/<key>.tsx`,
   * each a component the screen renders. Empty for a screen that is one file.
   */
  parts: z.record(z.string(), z.string()).default({}),
  ...artifactBase,
});

// ===========================================================================
// §34 · app-level composition — the one call that sees every page at once
// ===========================================================================

/**
 * One section of a page, as the whole-app composer sketches it.
 *
 * Names and intent only. `components` lists catalog component *names* the
 * section is expected to use — no props, no bindings — so the sketch stays
 * small enough to author for every page in one call and can still be checked
 * against the catalog before anything is composed from it.
 */
export const SectionSketch = z.object({
  name: z.string().describe("e.g. Pipeline summary"),
  purpose: z.string().describe("What the user does in this section"),
  /** Catalog component names this section is expected to use. */
  components: z.array(z.string()).default([]),
  emphasis: z.enum(["primary", "secondary"]).default("secondary"),
  region: z.enum(["main", "aside", "full"]).default("main"),
});

/** The skeleton of one page: its layout and its sections, in order. */
export const PageSketch = z.object({
  /** Natural key — the page this sketch is for. */
  page: PageId,
  layout: z.enum(["single_column", "main_aside", "two_pane", "full_bleed"]),
  sections: z.array(SectionSketch).min(1),
  rationale: z.string().default(""),
});

/**
 * The application composed once, as a whole.
 *
 * `patternTemplates` gives every page of one kind the same structure and
 * `pageLayouts` lets a page be authored on its own; neither ever sees the app
 * entire. A page authored bespoke can drift from the page next to it — a
 * different header rhythm, filters in a different place — and nothing checks,
 * because nothing has looked at both. Authoring the whole app in one reply is
 * the old platform's answer and it does not scale: tens of thousands of
 * tokens a call, one bad prop rejecting the whole surface, output truncating
 * at eighteen trees.
 *
 * So the whole-app call produces a *skeleton* rather than a rendering: per
 * page a layout and an ordered list of sections, plus the conventions every
 * page inherits. It is cheap because it carries no props. Per-page authoring
 * then realises each sketch against the catalog, with validation and retries
 * still per page. The sketch is the instruction a page author is given, not a
 * gate a page is rejected against — coherence is judged, not measured.
 */
export const Composition = z.object({
  /** One paragraph: what the whole application should feel like to use. */
  vision: z.string().default(""),
  /**
   * App-wide rules every page inherits — header rhythm, where filters sit,
   * how empty states read, where the primary action lives.
   */
  conventions: z
    .array(z.object({ topic: z.string(), rule: z.string() }))
    .default([]),
  /**
   * The page rhythm: five anatomy decisions made once per application, so
   * its pages agree with each other and differ from another product's. The
   * page author used to be handed one anatomy for every application (eyebrow
   * and title, a dark leading card, KPI tiles, tables in cards), which is why
   * two apps with different palettes still read as one product recoloured.
   */
  rhythm: z
    .object({
      header: z.enum(["eyebrow-title", "title-only", "band", "compact"]),
      lead: z.enum(["dark-card", "gradient-band", "outlined-panel", "type-only"]),
      lists: z.enum(["table", "cards", "rows"]),
      figures: z.enum(["tiles", "strip", "inline"]),
      sections: z.enum(["cards", "open", "dense"]),
    })
    .optional(),
  pages: z.array(PageSketch).default([]),
});

// ===========================================================================
// §35 · widgets — the data contract behind a displayed number
// ===========================================================================

/**
 * How a widget gets its data.
 *
 * A discriminated union on ``op`` rather than a bag of optional fields, so the
 * shapes that used to need repairing cannot be written down: an ``aggregate``
 * without an aggregation, or a ``series`` without a grouping, simply fails to
 * parse. Those were `aggregate_metrics_guard` and `chart_data_source_guard`.
 */
export const Aggregation = z.enum(["count", "sum", "avg", "min", "max", "ratio"]);

/** Aggregations producing a magnitude. A magnitude shown as a percent is a
 *  fabricated number — the 1,000%-utilisation bug. */
export const MAGNITUDE_AGGREGATIONS = ["count", "sum", "min", "max"] as const;

export const ListSource = z.object({
  op: z.literal("list"),
  entity: EntityId,
  fields: z.array(z.string()).default([]),
  filter: z.record(z.string(), z.unknown()).default({}),
  sort: z.string().optional(),
  limit: z.number().int().positive().optional(),
});

export const SingleSource = z.object({
  op: z.literal("single"),
  entity: EntityId,
  filter: z.record(z.string(), z.unknown()).default({}),
});

export const AggregateSource = z.object({
  op: z.literal("aggregate"),
  entity: EntityId,
  aggregation: Aggregation,
  /** Column the aggregation runs over. Required for everything but `count`. */
  field: z.string().optional(),
  filter: z.record(z.string(), z.unknown()).default({}),
});

export const SeriesSource = z.object({
  op: z.literal("series"),
  entity: EntityId,
  aggregation: Aggregation,
  field: z.string().optional(),
  /** A series without a grouping is a single number pretending to be a chart. */
  groupBy: z.string(),
  filter: z.record(z.string(), z.unknown()).default({}),
});

/** What a query measure computes. `count_distinct` counts the distinct values
 *  of `field` (customers who ordered, not orders). `ratio` is not here: a ratio
 *  is two measures, and the page divides them where it can say what over what. */
export const QueryAggregation = z.enum(["count", "count_distinct", "sum", "avg", "min", "max", "median"]);

export const QueryMeasure = z.object({
  /** The column this number arrives under in each row — `count`, `revenue`. */
  key: z.string().regex(/^[A-Za-z_][A-Za-z0-9_]*$/),
  /** How a reader names it: the axis title, the legend, the tooltip. */
  label: z.string().optional(),
  aggregation: QueryAggregation,
  /** The column aggregated. Required for everything but `count`. */
  field: z.string().optional(),
});

/** Date truncation for a date dimension. */
export const DateBucket = z.enum(["day", "week", "month", "quarter", "year"]);

/** One band of a numeric dimension: `from` ≤ value < `to`; an open end is
 *  left out. The label is what the axis says ("18–30"). */
export const QueryRange = z.object({
  label: z.string().optional(),
  from: z.number().optional(),
  to: z.number().optional(),
});

export const QueryDimension = z.object({
  field: z.string(),
  /** Set when `field` is a date: rows are grouped by this period. */
  bucket: DateBucket.optional(),
  /**
   * Set when `field` is a number: rows are grouped into these bands, in this
   * order ("age group" over `age`), and a value in none of them is left out.
   * Without it a number groups by its every distinct value — an age × gender
   * heatmap had no way to say 18–30 (h7gmi93x).
   */
  ranges: z.array(QueryRange).min(1).max(24).optional(),
});

/**
 * One condition a query's rows must meet — the words Data Studio's reports use,
 * so a Studio report becomes an app chart unchanged (2026-12-22). `in` takes a
 * list, `between` a pair, `empty`/`not_empty` nothing; text compares without
 * regard to capitals, as in Studio.
 */
export const QueryCondition = z.object({
  field: z.string(),
  op: z.enum(["is", "is_not", "in", "gt", "gte", "lt", "lte", "between", "contains", "empty", "not_empty"]),
  value: z.unknown().optional(),
});

/** The periods a query counts back over. The first six are the app's own;
 *  the rest are Data Studio's names (weeks start on Monday). */
export const QueryWindow = z.enum([
  "today", "week", "month", "last_7_days", "last_30_days", "year",
  "yesterday", "this_week", "last_week", "this_month", "last_month", "last_90_days",
  "this_quarter", "this_year", "last_year",
]);

/**
 * Measures by dimensions — the query every analytic reads.
 *
 * One row per combination of dimension values, one column per measure: a
 * status breakdown is one dimension and one measure, revenue by month split by
 * region is two dimensions, a scatter is one dimension and two measures, a KPI
 * is no dimension at all. The Data Engine resolves it as one GROUP BY, scoped
 * to the reader's rows like every other read.
 */
export const QuerySource = z.object({
  op: z.literal("query"),
  entity: EntityId,
  measures: z.array(QueryMeasure).min(1),
  /** At most two: the axis, and the split (series, stack or heatmap row). */
  dimensions: z.array(QueryDimension).max(2).default([]),
  filter: z.record(z.string(), z.unknown()).default({}),
  /** Conditions beyond equality, all of which a row must meet (with `filter`). */
  where: z.array(QueryCondition).max(20).optional(),
  /** The date column a dashboard's date range narrows. Defaults to the
   *  bucketed dimension when there is one. */
  timeField: z.string().optional(),
  /**
   * The period this widget always reads on `timeField`, counted back from
   * now: a tile that says "today" is `window: "today"`. Without it a query
   * covers every record there is, narrowed only by a page's date range —
   * AquaTrack's "Entries Logged Today" counted every drink ever logged, and
   * Today's Log showed 7 entries above a list of none (m1dck85j, 2026-10-12).
   */
  window: QueryWindow.optional(),
  /** A measure key or a dimension field; the default is chronological for a
   *  bucketed axis and the first measure, largest first, otherwise. */
  sort: z.object({
    by: z.string(),
    order: z.enum(["asc", "desc"]).default("desc"),
  }).optional(),
  /** Top-N. */
  limit: z.number().int().positive().max(1000).optional(),
});

export const DataSource = z.discriminatedUnion("op", [
  ListSource,
  SingleSource,
  AggregateSource,
  SeriesSource,
  QuerySource,
]);

/** How a chart widget draws its query. The encoding is the query's own shape:
 *  the first dimension is the axis (or the slice, the node, the heatmap
 *  column, the map's country, where a graph's link starts), the second the
 *  split (or the heatmap row, where a graph's link ends), the measures the
 *  values. */
export const ChartMark = z.enum([
  "bar", "line", "area", "pie", "donut", "funnel", "radar",
  "scatter", "heatmap", "treemap", "sunburst", "graph", "map",
]);

export const ChartSpec = z.object({
  mark: ChartMark,
  /** Bar/area with a split dimension or several measures: stack them. */
  stacked: z.boolean().optional(),
  /** Bars run left to right — a ranking with long category names. */
  horizontal: z.boolean().optional(),
});

export const WidgetKind = z.enum([
  "metric", "chart", "list", "table", "feed", "gauge", "text",
]);

/** How a value is displayed. `percent` is only honest over a ratio-producing
 *  aggregation — enforced by the Widget↔DataSource verification edge, since
 *  JSON Schema cannot express the cross-field rule. */
export const DisplayUnit = z.enum([
  "number", "currency", "percent", "duration", "date", "text",
]);

export const Widget = z.object({
  id: WidgetId,
  page: PageId,
  kind: WidgetKind,
  label: z.string(),
  /**
   * The handle a page reads it by: `widgets.<key>` in the generated SDK,
   * `runWidget(widgets.<key>)` in `load.ts`. Derived from the label once,
   * when the widget is created, and kept from then on. It used to be
   * recomputed at every projection, numbering label collisions in document
   * order — so adding, retiring or reordering one widget renumbered its
   * neighbours (`vaccinationHistory3` became `vaccinationHistory2`) and
   * every page written against the old handle stopped type-checking
   * (nlwtcyz5, 22 errors across six pages). A valid identifier, unique
   * among the application's live widgets. Optional only because rows
   * written before it existed have none; those read as the old derivation
   * until a write stamps them.
   */
  key: z.string().regex(/^[A-Za-z_$][A-Za-z0-9_$]*$/).optional(),
  /**
   * Required, deliberately. `widget_data_source_guard` existed to rebind
   * hardcoded stat and list widgets to real sources; a widget that cannot be
   * written without a source has nothing to rebind.
   */
  dataSource: DataSource,
  unit: DisplayUnit.default("number"),
  /** What the reader learns from it, in a sentence — the card's subtitle. */
  description: z.string().optional(),
  /** Required on a `chart` widget: how its data is drawn. */
  chart: ChartSpec.optional(),
  /** How much of the page's width it takes. */
  size: z.enum(["sm", "md", "lg", "full"]).optional(),
  /** Its position among the page's widgets, lowest first. */
  order: z.number().int().optional(),
  /**
   * Written from Data Studio: the Studio report it was made from, and the
   * agreed Terms in it with the version written in (their conditions are in
   * `dataSource`, since the app runs without Studio). A Term changed since
   * shows as "uses an older …" until someone updates the chart.
   */
  studio: z.object({
    query: z.record(z.string(), z.unknown()),
    terms: z.array(z.object({ name: z.string(), version: z.number().int() })).default([]),
  }).optional(),
  ...artifactBase,
});

// ===========================================================================
// §11 · data — entities, relationships, constraints
// ===========================================================================

/**
 * A field that holds the embedding of another field on the same record, so
 * records can be found by what they look like or mean rather than by the
 * words they contain.
 *
 * `of` names the source: an `image` field (a stored file id) or a text field.
 * The platform fills the vector whenever the source is written, through
 * whichever path wrote it (a form, a workflow, an import), and an
 * `op: "similar"` page source ranks records by distance to a query image or
 * query text.
 *
 * There are no dimensions here on purpose. How long the vector is depends on
 * the embedding model the platform runs, not on the application, so a
 * Blueprint cannot be asked for a number it has no way to know.
 */
export const FieldEmbedding = z.object({
  of: z.string().min(1),
});

export const Field = z.object({
  name: z.string(),
  type: z.string(),
  required: z.boolean().default(false),
  primaryKey: z.boolean().default(false),
  unique: z.boolean().default(false),
  enumValues: z.array(z.string()).optional(),
  /** Marks PII / financial data so security rules can act on it structurally. */
  sensitive: z.boolean().default(false),
  /** How a sensitive value is shown to a role not among its `readers`:
   *  the last four, the email's shape, the phone's last four, or nothing. */
  mask: z.enum(["last4", "email", "phone", "full"]).optional(),
  /** The roles that may see a sensitive value unmasked; looking is on the
   *  record when the audit level is `regulated`. */
  readers: z.array(z.string()).optional(),
  /**
   * The roles that see the value unmasked on their OWN rows only, and masked
   * everywhere else: the rows the entity's scope rule gives the role to
   * change (an organisation's own members for a "member" rule, the owner for
   * an "owner" rule). A role is either a reader of every row or of its own.
   *
   * Readers were roles alone, so a value an organisation's admin must see on
   * its own record was readable by every admin of every organisation: on
   * DITANS anyone who signed up as an employer or agency read the other
   * organisations' signatory names, emails, phones and licence files
   * (2026-12-22).
   */
  ownReaders: z.array(z.string()).optional(),
  /**
   * Masked ONLY on the rows whose columns hold one of these values, and read
   * by anyone on every other row; `readers` (and `ownReaders`, on their own
   * rows) read it on every row. Use it for a value that is public on most rows
   * and must be kept on a few, e.g. `{"alwaysConfidential": true}` on an
   * employer's name.
   *
   * Readers were per column, so a confidential employer's name was either
   * masked for every employer on the job board or shown for the confidential
   * ones too (DITANS, 2026-12-24).
   */
  maskWhere: z
    .record(z.string(), z.union([z.string(), z.number(), z.boolean(), z.array(z.union([z.string(), z.number(), z.boolean()]))]))
    .optional(),
  /**
   * The entity this field points at, when it is a foreign key.
   *
   * Relations were real but unwritten: PartUsage carried `jobId: uuid` with
   * "Job the part was consumed on." in its description and nothing structural,
   * so every consumer re-derived them from the `Id` suffix or from English.
   * The page planner could not tell PartUsage — a row only ever written while
   * looking at a job — from Customer, and gave both a full list/detail/create
   * feature. Six of thirty-two pages on one run existed for records nobody
   * navigates to.
   *
   * Declaring it makes "reachable only through another entity" a fact rather
   * than an inference, which the seed order, cascade rules and the Data Engine
   * all currently guess at too.
   */
  references: EntityId.optional(),
  /**
   * The range a number is bounded to, when the request or the domain fixes
   * one — a rating 1–5, a percentage 0–100. A rating written as a bare
   * integer was seeded 3…24 and a page showed "average rating 13.5 / 5".
   */
  min: z.number().optional(),
  max: z.number().optional(),
  /**
   * Six to eight realistic values of a field people read — a book's title, a
   * clinic's name — so sample and demo data speak the application's language.
   * A reading list was reviewed full of books called "Quarterly review 1".
   */
  examples: z.array(z.string()).max(8).optional(),
  /** Declared on a `type: "vector"` field; see FieldEmbedding. */
  embedding: FieldEmbedding.optional(),
  description: z.string().default(""),
});

export const Entity = z.object({
  id: EntityId,
  name: z.string(),
  table: z.string(),
  description: z.string().default(""),
  /** The domain reference item this answers, by its exact name (`domainReference`). */
  reference: z.string().optional(),
  fields: z.array(Field).default([]),
  /** Field used as the human label in pickers, FK columns and breadcrumbs. */
  labelField: z.string().optional(),
  /**
   * THE PERSON BEHIND A LOGIN. Each row of this entity IS a signed-in
   * person: its `id` is their account's id, so `$user.id` names their row in
   * every workflow and every foreign key, and signup creates the row with
   * the account. Without it a Tool Share member signed up with a login and
   * no Member, filled a separate public "Create Profile" form that belonged
   * to nobody, and their KYC could not be found. At most one entity.
   */
  /**
   * ROWS ARE WRITTEN ONCE. A ledger, a log, a consent: inserted, never
   * changed or removed — refused by the data engine and the data API, and
   * said so to the person. The audit trail itself is append-only by the
   * database, not by this flag.
   */
  /**
   * THE THING PEOPLE BUY. On the one entity whose rows are put in a cart
   * and paid for; the runtime ships its cart and checkout with it.
   */
  /**
   * THE ORGANISATION PEOPLE BELONG TO. On the one entity that is the tenant
   * (a Clinic, a Company, a Practice): every entity with a field that
   * `references` it belongs to an organisation, and its rows are scoped to
   * the person's active one. Memberships live in a runtime table.
   */
  tenant: z.boolean().default(false),
  commerce: z.boolean().default(false),
  appendOnly: z.boolean().default(false),
  account: z.boolean().optional(),
  ...artifactBase,
});

export const Relationship = z.object({
  from: EntityId,
  to: EntityId,
  kind: z.enum(["one_to_one", "one_to_many", "many_to_many"]),
  fromField: z.string().optional(),
  toField: z.string().optional(),
  onDelete: z.enum(["cascade", "restrict", "set_null"]).default("restrict"),
});

export const Constraint = z.object({
  entity: EntityId,
  kind: z.enum(["check", "unique", "index", "foreign_key"]),
  expression: z.string(),
  description: z.string().default(""),
});

/** One column of a spreadsheet, bound to one declared field of the entity. */
export const ImportedColumn = z.object({
  /** The column heading as the owner's file spells it. */
  column: z.string(),
  /** The declared field it was loaded into. Never a field that does not exist. */
  field: z.string(),
});

/**
 * A spreadsheet the owner loaded into their own application.
 *
 * THE ROWS ARE NOT HERE. They are the business's records; they live in the
 * generated app's database, written by its own seeder from
 * `src/db/imports/<id>.json`. What the Blueprint keeps is that the import
 * HAPPENED, and under which mapping — because three producers need that fact
 * and none of them need the data: the seed stops fabricating demo rows for an
 * entity that now holds real ones, Smith can say what has been loaded and
 * refuse the same file twice, and a change that leaves no trace in the
 * Blueprint is invisible to everything else that reads it.
 *
 * `id` is the content hash of the file, so the same spreadsheet attached
 * twice is the same import rather than a second copy of every row.
 */
export const DataImport = z.object({
  id: z.string(),
  entity: EntityId,
  /** The table the rows were inserted into — what the payload file names. */
  table: z.string(),
  /** The file's own name, as the owner sees it in the conversation. */
  source: z.string(),
  /** Rows that satisfied every declared field they touch. */
  rowCount: z.number().int().nonnegative().default(0),
  /** Rows the import left out, and why is in the conversation, not here. */
  rejectedCount: z.number().int().nonnegative().default(0),
  columns: z.array(ImportedColumn).default([]),
  /**
   * Columns deliberately left out, by name. A column with no field is a
   * REFUSAL, not a silent drop — this records only the ones the owner then
   * said to import without.
   */
  ignoredColumns: z.array(z.string()).default([]),
  importedAt: z.string().default(""),
});

export const DataModel = z.object({
  entities: z.array(Entity).default([]),
  relationships: z.array(Relationship).default([]),
  constraints: z.array(Constraint).default([]),
  /** Spreadsheets loaded into the application's own database (§11). */
  imports: z.array(DataImport).default([]),
});

// ===========================================================================
// §11 · workflows + business rules
// ===========================================================================

/**
 * A step IS a workflow node — one of the components the editor's palette
 * offers and the runtime executes. The vocabulary is the workflow node catalog
 * (`packages/catalog/workflow-nodes.json`); a step's `config` carries what
 * that node declares it needs (`actionType` for an action, `expression` for a
 * condition, `assignType`/`assignTarget` for a human task, …) alongside any
 * Blueprint references. The workflow's own `trigger` is the start; an `end`
 * step is the terminal.
 */
export const WORKFLOW_NODE_TYPES = [
    "trigger",
    "action",
    "condition",
    "exclusive_gateway",
    "parallel_gateway",
    "fork",
    "join",
    "decision",
    "wait",
    "end",
    "end_event",
    "user_task",
    "assignment",
    "approval",
    "task_pool",
    "escalation",
    "ai_classify",
    "ai_extract",
    "ai_decide",
    "ai_generate",
] as const;

export const WorkflowStep = z.object({
  key: z.string(),
  name: z.string(),
  type: z.enum(WORKFLOW_NODE_TYPES),
  /** Entity mutation performed, if any. */
  entity: EntityId.optional(),
  /**
   * The action this step performs, in the permission matrix's words —
   * `approve`, `publish`, `assign`. A step that names one is checked when it
   * runs: the person it runs for (the one who started the process, or who
   * completes its task) must hold the permission for that action on the
   * step's `entity`, or on this workflow when the step has none.
   */
  action: z
    .string()
    .min(1)
    .optional()
    .describe(
      "The permission action this step performs on its entity (approve, " +
        "publish, assign…), in the same word a permission's `action` uses. " +
        "Omit for a step that is only part of the process.",
    ),
  /** Keys this step hands to. On a branching node the first is the then-branch, the second the else-branch. */
  next: z.array(z.string()).default([]),
  /**
   * Free-form per-step settings, EXCEPT `sets`, which has a consumer.
   *
   * `projection.project_workflows` reads `config.sets` as column-to-value pairs
   * — it is where a workflow states what a person never types, `status: "Open"`
   * — and called `.items()` on it. Nothing typed it, so one run emitted all 56
   * as lists of prose (`["status = in_triage", "lastActionAt = now"]`), which
   * validated against `z.unknown()`, raised AttributeError, and killed the
   * `integration` node along with thirty workflow definitions and `testing`
   * downstream.
   *
   * Scalars, because a column holds one value; the constraint that matters is
   * that this is a MAP and not a list. Typing the values as strings instead
   * rejected 33 existing Blueprints on `closedAt: null` and `isCurrent: true`,
   * which is what those columns actually hold.
   */
  config: z
    .object({
      sets: z
        .record(
          z.string(),
          z.union([z.string(), z.number(), z.boolean(), z.null()]),
        )
        .optional(),
      /**
       * On an `end`: the run stopped WITHOUT doing what it was asked — a
       * validation branch. Reported to the caller as a failure carrying
       * `message`. Both ends of a validate-then-save workflow used to complete
       * alike, so an empty form was told "Record added successfully."
       * (h7gmi93x). Not `outcome`: agents already write that as a free label
       * (`not_found`, `created`, an approval's `rejected`), which is theirs.
       */
      refused: z.boolean().optional(),
      /** On a refused `end`: the sentence the person is shown. Also a
       *  notification's text on `send_notification`. */
      message: z.string().optional(),
      /**
       * On a `wait`: how long the run pauses — an ISO-8601 duration (`P2D`,
       * `PT90M`) or words (`2 days`, `90 minutes`). The run is put down and
       * picked up by the clock; nothing sleeps.
       */
      for: z.string().optional(),
      /** On a `wait`: a moment to wait until, as a template to a date
       *  (`{{booking.startsAt}}`). */
      until: z.string().optional(),
      /** On a `wait_for_event`: how long to wait before giving up, as `for`. */
      timeout: z.string().optional(),
      /**
       * On an `http_call`: how the call is signed, naming the secret by its
       * NAME (`secretRef`, declared on an integration's `secretRefs`); the
       * runtime reads the value from its environment and never writes it
       * into a variable or a log. `in`: as a bearer token (default), a
       * header called `name`, a query parameter called `name`, or HTTP basic
       * (the secret holds `user:password`).
       *
       * Or, for a system the runtime signs for itself (Mews), the PROVIDER
       * (`{provider: "mews"}`): the runtime adds the host and the credentials.
       * `property` picks which of the application's Mews properties the call
       * is for — a template to its id, Mews enterprise id or name
       * (`{{booking.propertyId}}`); the runtime reads that property's token
       * itself, so it never reaches the step.
       */
      auth: z
        .union([
          z.object({
            secretRef: z.string(),
            in: z.enum(["bearer", "header", "query", "basic"]).default("bearer"),
            name: z.string().optional(),
          }),
          z.object({
            provider: z.string(),
            property: z.string().optional(),
          }),
        ])
        .optional(),
      /**
       * On an `http_call` signed with a `secretRef`: what the person is told
       * when this environment does not hold that secret — the service is not
       * connected. With it, the call is skipped instead of failing the run:
       * its output says `skipped: true` (so a later step can record what did
       * not happen), and this sentence reaches the person who ran it as a
       * notice. Without it, a missing secret fails the run, as before. For a
       * call the process can do without (an e-signature request, a courtesy
       * sync), never for one it cannot.
       */
      ifNotConnected: z.string().optional(),
      /** On a human step: minutes until it is overdue. */
      dueIn: z.number().int().positive().optional(),
      /** On a human step: the role an overdue task is handed to. */
      escalateTo: RoleId.optional(),
      /**
       * On an `end`: the few named values the page that ran this workflow may
       * read, each a template over what the run holds (`{{checkout.url}}`).
       * The run's reply is a receipt, never the run — its variables are
       * stripped on the way out (a 20 MB reply once broke the page that
       * started it) — so what a page needs back is DECLARED here, by name.
       */
      reply: z.record(z.string(), z.unknown()).optional(),
      /**
       * On an `end`: where the person is sent when the run completes — a
       * route of this application (`/orders/{{insert_order.id}}`) or an
       * outside address a step produced (`{{checkout.url}}`). The page follows
       * it instead of refreshing. Only on an `end` that is not refused.
       */
      redirect: z.string().optional(),
      /**
       * On a `send_notification`: where it reaches the person. `in_app` is the
       * bell every signed-in person has; `push` reaches the devices they have
       * subscribed, and needs `mobile.push` on — a push channel in an
       * application without push is refused; `email` mails the person (or
       * every login in the role) through the application's mail service.
       */
      channels: z.array(z.enum(["in_app", "push", "email"])).optional(),
      nearest: z
        .object({
          entity: z.string(),
          from: z.string(),
          limit: z.number().int().min(1).max(50).optional(),
          maxKm: z.number().positive().optional(),
          maxAgeSeconds: z.number().positive().optional(),
        })
        .strict()
        .describe("A send_notification step alerts the people of one kind who are on duty and nearest to a place (a ride's pickup), instead of one named recipient.")
        .optional(),
      ttlSeconds: z.number().int().positive().optional(),
    })
    .catchall(z.unknown())
    .default({}),
});

export const Workflow = z.object({
  id: WorkflowId,
  name: z.string(),
  purpose: z.string().default(""),
  /** The domain reference item this answers, by its exact name (`domainReference`). */
  reference: z.string().optional(),
  trigger: z.object({
    /** A trigger variant from the workflow node catalog. */
    kind: z.enum(["manual", "webhook", "schedule", "api_event", "db_change"]),
    /** The sentence: when and why this runs. The fields below are what the
     *  engine reads; `detail` is for the person. */
    detail: z.string().default(""),
    /** `schedule`: a 5-field cron (`0 9 * * 1`), read in `timezone`. */
    cron: z.string().optional(),
    /** `schedule`: an IANA zone (`Asia/Dubai`); the application's locale
     *  decides the default. */
    timezone: z.string().optional(),
    /** `schedule`: paused when false — Smith's "stop the nightly reminder". */
    enabled: z.boolean().default(true),
    /** `db_change`: the record type whose change starts this. */
    entity: EntityId.optional(),
    /** `db_change`: which change. */
    on: z.enum(["created", "updated", "deleted"]).optional(),
    /** `api_event` | `webhook`: the event's name as the bus carries it
     *  (`order.paid`; for a webhook, as the integration's `inbound.events`
     *  list it). */
    event: z.string().optional(),
    /** `webhook`: the integration whose call starts this. */
    integration: IntegrationId.optional(),
  }),
  steps: z.array(WorkflowStep).default([]),
  /** Pages that can launch this workflow — the wiring, declared not inferred. */
  launchedFrom: z.array(PageId).default([]),
  /**
   * What the workflow needs to start. A control that runs it must supply
   * every required input from what its page has in scope — the record a
   * detail page shows, the fields a form collects — and the composer refuses
   * a control that cannot. Undeclared, nothing could be checked: a button on
   * a case page sent `{}` and the first step failed to find the case.
   */
  inputs: z.array(z.object({
    name: z.string().min(1),
    kind: z.enum(["record", "field"]),
    /** For a record input: the entity whose record is needed. */
    entity: EntityId.optional(),
    /** For a field input: string, number, boolean, date, enum, text, … */
    type: z.string().optional(),
    /**
     * An enum input's own values — a decision's choices. Undeclared, they
     * were dropped on save and the SDK took the values of a column of the same
     * name: DITANS's merge decision offered "linked" where its steps checked
     * "link", and a sanctions decision offered the match's status values.
     */
    options: z.array(z.string()).optional(),
    required: z.boolean().default(true),
    description: z.string().default(""),
  })).default([]),
  ...artifactBase,
});

/**
 * What a rule does when its condition holds. The same actions the rules
 * panel authors and the runtime applies: a form effect (show or hide,
 * require, lock, narrow the options of a field), a value (set, default,
 * clear), a refusal (show_error), or a side effect.
 */
export const RuleAction = z.object({
  type: z.enum([
    "set_field", "set_default", "clear_field", "show_error",
    "set_visibility", "set_required", "set_readonly", "set_options",
    "recommendation", "trigger_workflow", "send_notification",
  ]),
  field: z.string().optional(),
  valueMode: z.enum(["literal", "field", "formula"]).optional(),
  value: z.string().optional(),
  message: z.string().optional(),
  visible: z.boolean().optional(),
  required: z.boolean().optional(),
  readonly: z.boolean().optional(),
  /** set_options: the options the field offers while the condition holds. */
  options: z.array(z.object({ value: z.string(), label: z.string() })).optional(),
  workflow: WorkflowId.optional(),
});

/**
 * What satisfies a prerequisite: a row of `entity` belonging to the acting
 * account (`account` names its field that holds the account's id), matching
 * every `where` value — "a KycVerification of this member with status
 * approved" — and/or the signed-in person holding one of `roles`.
 *
 * `roles` is for a gate that is about who the person IS, not what they have
 * done: staff only, administrators only. Data Collector 4's "submission data
 * is admin-only" could only be written as a record to look up, so it demanded
 * an AdminUser whose id was the sign-in account's id — a record no account
 * ever had — and every staff process refused every member of staff
 * (60v142ju, 2026-10-12). Both given: both must hold.
 */
export const PrerequisiteRequirement = z.object({
  entity: EntityId.optional(),
  account: z.string().optional(),
  where: z.record(z.string(), z.union([z.string(), z.number(), z.boolean()])).default({}),
  roles: z.array(RoleId).optional(),
});

/**
 * A DMN-style decision table: each row's input cells test the record's fields
 * (`> 1000`, `"gold"`, `-` = any), and the first matching row sets the output
 * fields. The shape the Business Rules tab edits and the runtime evaluates.
 */
export const DecisionTableColumn = z.object({
  id: z.string().optional(),
  /** The record field this column reads (inputs) or writes (outputs). */
  name: z.string(),
  label: z.string().optional(),
  type: z.enum(["string", "number", "boolean", "date", "any"]).default("any"),
  variableBinding: z.string().optional(),
  /** The values the column takes, in priority order: Priority picks the
   * matching row whose output comes first here, and a cell naming a value
   * not listed is refused as a typo. Filled from an enum field's values. */
  values: z.array(z.string()).optional(),
});

export const DecisionTableRow = z.object({
  id: z.string().optional(),
  inputEntries: z.array(z.string()).default([]),
  outputEntries: z.array(z.string()).default([]),
  annotation: z.string().optional(),
});

export const DecisionTable = z.object({
  hitPolicy: z.enum(["U", "F", "A", "P", "C", "R"]).default("F"),
  /** Collect only: one value per output instead of a list. */
  aggregation: z.enum(["SUM", "COUNT", "MIN", "MAX"]).optional(),
  inputs: z.array(DecisionTableColumn).default([]),
  outputs: z.array(DecisionTableColumn).default([]),
  rules: z.array(DecisionTableRow).default([]),
});

export const BusinessRule = z.object({
  id: RuleId,
  name: z.string(),
  /** Human statement of the rule, e.g. "Expenses above ₹50,000 need approval". */
  statement: z.string(),
  /** The domain reference item this answers, by its exact name (`domainReference`). */
  reference: z.string().optional(),
  /** Machine-evaluable form. */
  expression: z.string().optional(),
  appliesTo: z.array(AnyArtifactId).default([]),
  /**
   * A rule with effects. `kind: "condition_action"` names the entity whose
   * form it governs, a FEEL condition over that entity's fields, and what
   * happens when it holds (and, optionally, when it does not). Projected
   * into the runtime's rules directory beside the panel's own rules, so a
   * rule the agent authored fires on the form exactly as one a person
   * authored. A rule with only a statement is prose; it constrains people,
   * not forms.
   *
   * `kind: "prerequisite"`: a person must have done something before they may
   * run `gates` — verified their identity, been approved, paid. Tool Share's
   * "KYC approval required for listing and borrowing" was a statement, prose
   * nothing enforced, and anyone could list and borrow. A prerequisite is
   * enforced: every gated workflow starts by checking `requires` and refuses
   * with `message` when it is not met.
   */
  kind: z.enum(["statement", "condition_action", "prerequisite", "decision_table"]).default("statement"),
  /**
   * Where the rule came from — what the person is told, and what Smith reads:
   * `brief` (the person asked for it while describing the app), `smith`
   * (asked for in chat), `editor` (made in the Business Rules tab),
   * `generated` (Forge inferred it from the domain).
   */
  origin: z.enum(["brief", "smith", "editor", "generated"]).optional(),
  /** A rule switched off is kept, shown and editable, but never run. */
  enabled: z.boolean().default(true),
  /** On a decision table: the table, read against `entity`'s fields. */
  table: DecisionTable.optional(),
  /** On a prerequisite: the workflows it gates. */
  gates: z.array(WorkflowId).default([]),
  /** On a prerequisite: the record that satisfies it. */
  requires: PrerequisiteRequirement.optional(),
  /** On a prerequisite: what the person is told when it is not met. */
  message: z.string().optional(),
  /** On a prerequisite: the page where it is done — where a new account is sent first. */
  page: PageId.optional(),
  entity: EntityId.optional(),
  when: z.string().optional(),
  then: z.array(RuleAction).default([]),
  otherwise: z.array(RuleAction).default([]),
  scope: z.enum(["entity", "form", "server"]).default("entity"),
  salience: z.number().int().default(0),
  /** When the rule fires: a record being created, updated, or both (absent).
   * A rule about a change ("a closed expense cannot be reopened") fires on update. */
  on: z.array(z.enum(["create", "update"])).optional(),
  ...artifactBase,
});

// ===========================================================================
// §11 · apis + integrations
// ===========================================================================

export const ApiEndpoint = z.object({
  id: ApiId,
  method: z.enum(["GET", "POST", "PUT", "PATCH", "DELETE"]),
  path: z.string(),
  purpose: z.string().default(""),
  entity: EntityId.optional(),
  /** Permission required to call it — the §75 API↔Permission edge. */
  permission: PermissionId.optional(),
  ...artifactBase,
});

export const Integration = z.object({
  id: IntegrationId,
  name: z.string(),
  kind: z.enum(["email", "storage", "payment", "auth", "webhook", "mcp", "other"]),
  provider: z.string().default(""),
  /** The domain reference item this answers, by its exact name (`domainReference`). */
  reference: z.string().optional(),
  /** Names only. §42/§99 — raw credentials never live in the Blueprint. */
  secretRefs: z.array(z.string()).default([]),
  /**
   * The workflow action type this integration SERVES — `send_email` for
   * outbound mail — or "" when it serves none.
   *
   * WHY A DECLARATION AND NOT AN INFERENCE. A row with `kind: "email"` used to
   * be the whole record, and nothing downstream could tell a service the
   * runtime can actually talk to from a note left for a developer: both read
   * as "email", and an owner who asked for a confirmation email got a
   * declaration and an app that silently sent nothing. `serves` names the
   * runtime capability, so the projection can write the binding into the app
   * (`src/lib/integrations/connected.ts`) and the step that sends can say
   * which service it is sending through — or that none is connected.
   */
  serves: z.string().default(""),
  /**
   * When the outside system CALLS THE APPLICATION. The app answers at
   * `/api/webhooks/<integration>` and believes a call only once its
   * signature checks out against the secret `signingSecretRef` names (one
   * of `secretRefs`; the value lives on the platform). `events` are the
   * names the system sends, as a `webhook` trigger's `event` names them.
   * `verify`: `hmac_sha256` (an `X-Signature: t=<unix>,v1=<hex>` over
   * `<t>.<body>`), `bearer` (the secret as a bearer token), or `provider`
   * (the provider's own scheme, from its adapter).
   */
  inbound: z
    .object({
      events: z.array(z.string()).default([]),
      verify: z.enum(["hmac_sha256", "bearer", "provider"]).default("hmac_sha256"),
      signingSecretRef: z.string(),
    })
    .optional(),
  ...artifactBase,
});

// ===========================================================================
// §11 · payments — whether the application takes money, how, and through which gateways
// ===========================================================================

/**
 * A subscription plan the application sells. `prices` are MAJOR units per
 * ISO 4217 currency (`{"INR": 499, "USD": 9}`): a payer pays in one of them,
 * and the gateway for that currency takes it. The plan is created at each
 * gateway once, the first time someone subscribes, and reused.
 */
export const PaymentPlan = z.object({
  id: z.string().regex(/^[a-z0-9][a-z0-9_-]{0,39}$/).describe("Stable slug: 'pro', 'team-yearly'."),
  name: z.string().min(1).max(60),
  description: z.string().max(300).default(""),
  interval: z.enum(["day", "week", "month", "year"]),
  intervalCount: z.number().int().min(1).max(12).default(1),
  prices: z.record(z.string().regex(/^[A-Z]{3}$/), z.number().positive().max(10_000_000)),
  trialDays: z.number().int().min(0).max(365).default(0),
  features: z.array(z.string().max(120)).max(20).default([]),
  highlighted: z.boolean().default(false),
});

/**
 * A gateway the owner chose for this application — one of the organisation's
 * (Settings → Payments), by its id there. Never a key: those stay on the
 * platform and reach the app's environment by NAME.
 */
export const PaymentGatewayChoice = z.object({
  gateway: z.string().min(1),
  provider: z.enum(["stripe", "razorpay", "paypal", "tamara"]),
  label: z.string().default(""),
  coverage: z.enum(["domestic", "international", "both"]).default("both"),
  homeCountry: z.string().nullable().optional(),
  currencies: z.array(z.string().regex(/^[A-Z]{3}$/)).default([]),
});

/**
 * WHETHER THE APPLICATION TAKES MONEY, decided once and written down.
 *
 * Forge decides `needed` and `models` from the request and the definition
 * (`services.payments.need`) and says why in `reason`; the person confirms or
 * changes it when they press Build, choosing the `gateways` from their
 * organisation's. `decidedBy` keeps who decided, so Forge never overrides a
 * person's own choice. `access: "app"` means an active subscription is needed
 * to use the application beyond its pricing, billing and sign-in pages;
 * `"none"` means plans are offered and nothing is locked. `basis` is a digest
 * of what the decision was read from: a definition that changes is decided
 * again (unless a person decided).
 */
export const Payments = z.object({
  needed: z.boolean().optional(),
  models: z.array(z.enum(["one_time", "subscription"])).default([]),
  reason: z.string().max(400).default(""),
  decidedBy: z.enum(["forge", "person", "smith"]).optional(),
  gateways: z.array(PaymentGatewayChoice).default([]),
  plans: z.array(PaymentPlan).max(8).default([]),
  access: z.enum(["app", "none"]).default("none"),
  basis: z.string().optional(),
});

// ===========================================================================
// §11 · security  (§100)
// ===========================================================================

/**
 * An enforceable rule about one column and the acting user. Projected into
 * `src/lib/ownership-rules.ts`, which the data engine reads — so this object,
 * not the prose beside it, is what actually takes effect.
 *
 * Both kinds set the column server-side on create. Only `scope` filters:
 * an `attribution` column records who acted and is never an access filter,
 * which is what an application with agency-wide visibility needs.
 */
export const RecordScopeRule = z.object({
  /** Entity name or table, as spelled in `data.entities`. */
  entity: z.string().describe(
    "Entity name or table this governs, as spelled in data.entities.",
  ),
  /** Column holding the actor's value (`ownerId`, `createdByUserId`, …). */
  column: z.string().describe(
    "Column on that entity holding the actor's value, e.g. ownerId, workspaceId or createdByUserId — " +
    "or, with `through`, the reference to the record that does (childId). It must be a field the entity has.",
  ),
  /**
   * `scope` — the column decides who may reach the row: set on create and
   * added as a WHERE predicate to every read and write.
   * `attribution` — the column only records who acted: set on create, a body
   * value ignored, never used to filter.
   */
  kind: z
    .enum(["scope", "attribution"])
    .describe(
      '"scope": the column decides who may reach the row — it is set from the ' +
      "session on create AND becomes a WHERE predicate on every read and write. " +
      '"attribution": the column only records who acted — it is set from the ' +
      "session on create and a value in the request body is ignored, but it is " +
      "NEVER used as an access filter. Choose attribution wherever every holder " +
      "of a role is meant to see every row; scoping on an audit column silently " +
      "narrows an application that was designed to be shared.",
    )
    .default("scope"),
  /** The actor's own id, or the workspace/tenant id their session carries. */
  scope: z
    .enum(["user", "workspace", "member"])
    .describe(
      "What `column` is compared to: the acting user's own id, the " +
      "workspace/tenant id their session carries, or (\"member\") the " +
      "organisations the actor is a member of, read from the membership " +
      "record named in `members`.",
    )
    .default("user"),
  /** Roles exempt from the rule — they read unscoped, and may write the column. */
  unscopedRoles: z
    .array(z.string())
    .describe(
      "Role names that read and write this entity unscoped. Name a role only " +
      "where the product genuinely grants it every row.",
    )
    .default([]),
  roles: z.array(z.string()).describe("Apply this rule only to people holding one of these roles. One entity is often reached differently by different roles (an order is a customer's by customerId, a restaurant's by restaurantId, the driver's by driverId): write one rule per role, each naming its `roles`. A person in none of the named roles, and not named in `unscopedRoles`, reaches no row. Omit it for a rule that applies to everyone.").optional(),
  readsUnclaimed: z.boolean().describe("For work that is OFFERED before anyone holds it (a ride request offered to drivers, a job offered to technicians): signed-in people read the rows that are theirs AND the rows nobody holds yet (the column is empty). Once a row is held, only its holder reads it. Writes stay limited to the holder's own rows. Use it instead of leaving the entity unscoped, which lets every holder read every other holder's rows.").default(false),
  unclaimedWhere: z
    .record(z.string(), z.union([z.string(), z.array(z.string())]))
    .describe("With `readsUnclaimed`: only the rows nobody holds yet whose column has one of these values are readable, e.g. {\"status\": \"ready_for_pickup\"}: a driver sees an order only once it is ready, not while it is being placed or cooked.")
    .optional(),
  /**
   * A VISITOR READS WHAT IS PUBLISHED. A rule whose `reads` lets signed-out
   * visitors in let them read every row: DITANS's job board is "visitors", and
   * a signed-out read of a job by id returned drafts, internal jobs and their
   * agency fees (2026-12-24).
   */
  visitorsWhere: z
    .record(z.string(), z.union([z.string(), z.array(z.string())]))
    .describe("With `reads` \"everyone\" or \"visitors\": a signed-out visitor reads only the rows whose column has one of these values, e.g. {\"status\": \"live\"}. Signed-in people are unaffected.")
    .optional(),
  /**
   * A ROLE THE RULE EXEMPTS MAY STILL READ ONLY SOME ROWS. DITANS's candidates
   * were exempt from the organisation scope on jobs so they could browse the
   * board, and so read every job: drafts, confidential ones, agency fees
   * (2026-12-17). Per exempt role: the rows in these states, and the rows a
   * record of theirs points at. Writes keep the exemption.
   */
  readsFor: z
    .record(
      z.string(),
      z.object({
        where: z
          .record(z.string(), z.union([z.string(), z.array(z.string())]))
          .describe("Rows whose column has one of these values, e.g. {\"status\": \"live\"}.")
          .optional(),
        referencedBy: z
          .array(z.object({
            entity: z.string().describe("A record that is this person's under its own scope rule."),
            column: z.string().describe("Its column holding this entity's id."),
          }))
          .describe("Rows one of this person's own records points at, e.g. the jobs their applications are for.")
          .optional(),
      }),
    )
    .describe(
      "For a role named in `unscopedRoles` that should still read only some rows: per role, the rows in the " +
      "states `where` names, plus the rows one of their own records (`referencedBy`) points at. Writes, and the " +
      "reads of a process acting for them, keep the exemption. Use it where a role browses what is published (open listings) but must not read drafts or " +
      "internal records, and still needs the ones it is involved in after they close.",
    )
    .optional(),
  /**
   * WHERE THE ACTOR'S VALUE COMES FROM. A `scope: "workspace"` rule compares
   * the row's column to "the workspace id the session carries", and nothing
   * said which users column that is. On a hotel group whose GMs are scoped
   * to a home property the rule was written, the session carried no
   * workspace id, and every property-scoped read returned nothing. The
   * column on the users table names it; the session carries it; the engine
   * compares to it.
   */
  actorColumn: z
    .string()
    .describe(
      "For scope \"workspace\": the column on the users table whose value is " +
      "the actor's workspace — homePropertyId, organisationId, tenantId. The " +
      "session carries that column and the engine compares `column` to it. " +
      "Omit for scope \"user\", where the actor's id is the value.",
    )
    .optional(),
  /**
   * MEMBERSHIP IS A RECORD OF THE APPLICATION. DITANS keeps who belongs to
   * which employer or agency in OrganisationMember (organisationId, email);
   * the users row carries no organisation, so no rule could say "my
   * organisation's rows". Its rules were all per person, and a brand-new
   * employer's Home, Approvals and Messages listed every organisation's jobs,
   * offers and threads (QA D-59/60/65/67/70/71, 2026-11-02). With
   * `scope: "member"` the row's `column` must be one of the `memberColumn`
   * values of the `members` rows that are the actor's — matched on
   * `memberEmailColumn` (their sign-in email) or `memberUserColumn` (their id).
   */
  members: z
    .string()
    .describe(
      "For scope \"member\": the entity recording who belongs to which " +
      "organisation (OrganisationMember, TeamMember). The actor reaches a row " +
      "when `column` is an organisation they have a row in.",
    )
    .optional(),
  memberColumn: z
    .string()
    .describe(
      "For scope \"member\": the column of the `members` entity holding the " +
      "organisation a member belongs to (organisationId).",
    )
    .optional(),
  memberEmailColumn: z
    .string()
    .describe(
      "For scope \"member\": the column of the `members` entity holding the " +
      "member's sign-in email. Give this or memberUserColumn.",
    )
    .optional(),
  memberUserColumn: z
    .string()
    .describe(
      "For scope \"member\": the column of the `members` entity holding the " +
      "member's user id. Give this or memberEmailColumn.",
    )
    .optional(),
  /**
   * OWNED THROUGH ANOTHER RECORD. An appointment is a parent's because its
   * child is; the appointment carries `childId`, not `parentId`. The security
   * agent wrote a rule on an Appointment `parentId` the table never had, the
   * data engine refused it, and every parent saw no appointments (Kids
   * Vaccination Tracker, forge-v3, 2026-09-26). With `through`, `column` is
   * the reference (`childId`) and the row is reachable when the record it
   * points to is reachable under that entity's own rule.
   */
  through: z
    .string()
    .describe(
      "When the row belongs to the actor through another record: the entity " +
      "`column` references (an Appointment's childId -> \"Child\"). The row " +
      "is reachable when that record is reachable under its own scope rule, " +
      "which it must have. Omit when `column` holds the actor's value itself.",
    )
    .optional(),
  /**
   * RECORDS A VISITOR MAKES BEFORE SIGNING IN. A guest's cart has no
   * customer; scoped by `customerId` alone it was unreadable to the guest who
   * made it, and TCommerce's bag was empty after every "Added to bag"
   * (2026-10-06). The column holding the visitor's guest token: a signed-out
   * visitor reaches the rows carrying theirs, the platform fills it when they
   * create one, and once they sign in they still reach them.
   */
  /** Who may READ the rows: the same people who may write them, or everyone. */
  reads: z
    .enum(["scoped", "everyone", "visitors"])
    .describe(
      'Who may read the rows. "scoped": the same people who may write them (the default). ' +
      '"everyone": anyone, signed in or not, reads every row — a catalogue, a listing, a ' +
      "public profile — while `column` still decides who may change or remove it. Say " +
      '"everyone" wherever visitors browse what owners manage; without it a signed-out ' +
      "visitor, who holds no role, reaches no row at all. " +
      '"visitors": people who are not signed in read every row (a public job board), while ' +
      "each signed-in person still reads only what the rule gives them — an employer's " +
      "workspace lists its own jobs, not every employer's.",
    )
    .default("scoped"),
  guestColumn: z
    .string()
    .describe(
      "For records a visitor may make before signing in (a guest's cart): the " +
      "column of this entity holding the visitor's guest token. A signed-out " +
      "visitor reaches the rows carrying their own token, the platform fills " +
      "it on create, and the same person keeps reaching them after signing in. " +
      "Omit for records only signed-in people make.",
    )
    .optional(),
  note: z.string().describe("Why this rule exists, in one sentence.").default(""),
}).describe(
  "An enforceable rule about one column and the acting user. A `scope` rule " +
  "limits which rows the actor reaches; an `attribution` rule only records who " +
  "acted. Both set the column server-side on create.",
);

/**
 * WHAT A PASSWORD MUST BE, ON THE SERVER — the app-wide `signIn.passwordRules`
 * and a role's own in `signIn.roleRules[].passwordRules` alike.
 */
export const PasswordRules = z.object({
  minLength: z.number().int().min(6).max(128).default(8),
  maxLength: z.number().int().min(8).max(1024).default(128),
  upper: z.boolean().describe("At least one uppercase letter.").default(false),
  lower: z.boolean().describe("At least one lowercase letter.").default(false),
  number: z.boolean().describe("At least one digit.").default(false),
  symbol: z.boolean().describe("At least one character that is neither a letter nor a digit.").default(false),
  /**
   * NOT A PASSWORD ALREADY LEAKED. Checked against the public breach corpus by
   * its k-anonymity range lookup: only the first five characters of the
   * password's SHA-1 leave the server. Unreachable, the password is let
   * through and the miss is logged — a breach index being down never stops a
   * person from setting one.
   */
  leakCheck: z
    .boolean()
    .describe("Refuse a password found in a known breach (k-anonymity range lookup; let through, with a log, when the lookup cannot be reached).")
    .optional(),
  notPersonal: z
    .boolean()
    .describe("Refuse a password that contains the person's own name or the part of their email before the @.")
    .optional(),
});

/** One role group's sign-in (`signIn.roleRules[]`). */
export const SignInRoleRule = z.object({
  roles: z.array(RoleId).min(1).describe("The roles this entry holds for."),
  authenticator: z
    .enum(["off", "optional", "required"])
    .describe(
      "An authenticator app (TOTP) after the password or the sign-in link. " +
      '"required": a person who has not set one up does so at their next sign-in and has no ' +
      'session until they have. "optional": they may turn it on or off in their account. ' +
      "Never asked after a company identity provider (SSO).",
    )
    .default("off"),
  backupCodes: z
    .number()
    .int()
    .min(0)
    .max(20)
    .describe("One-time backup codes given when the authenticator is set up (shown once; only their digests kept).")
    .default(10),
  passwordRules: PasswordRules
    .describe("This role's own password rules, in place of the app-wide ones, wherever a password is set.")
    .optional(),
  sessionMaxHours: z
    .number()
    .positive()
    .max(24 * 90)
    .describe("A session ends this many hours after sign-in, however active.")
    .optional(),
  idleMinutes: z
    .number()
    .positive()
    .max(24 * 60)
    .describe("Signed out after this many minutes without activity (held by the server and the browser).")
    .optional(),
  newDeviceAlert: z
    .boolean()
    .describe("Email the person when they sign in from a browser or a country not seen before.")
    .optional(),
  pauseAlertRoles: z
    .array(RoleId)
    .describe("Roles told (a notification, and an email where one can be sent) when this person's sign-in pauses after wrong passwords.")
    .optional(),
  /**
   * A COMPANY IDENTITY PROVIDER IS NOT A WAY ROUND THE AUTHENTICATOR. A person
   * whose rule requires one (or who turned theirs on) is refused through SSO
   * and told to use their password and app — unless the application's
   * providers enforce a second factor of their own, which this says.
   */
  ssoSatisfiesAuthenticator: z
    .boolean()
    .describe("The application's identity providers (SSO) enforce their own second factor, so signing in through one stands in for the authenticator. Default false: such a person is refused through SSO.")
    .optional(),
});

export const Security = z.object({
  authentication: z
    .enum(["none", "email_password", "sso", "oauth", "magic_link"])
    .default("email_password"),
  rbac: z.boolean().default(true),
  /**
   * The role a person who creates their own account gets. Signup used to
   * give none, so a self-registered person held the platform's fallback
   * "user", which no page or workflow of the application names — and every
   * workflow gated by role refused them. When absent and the application
   * has exactly one role, that role.
   */
  signupRole: RoleId.optional(),
  /**
   * EVERY ROLE A PERSON MAY GIVE THEMSELVES when they create their own
   * account, for an application with several ways in (DITANS: a professional,
   * an employer, an agency). The signup page names one of them; any other
   * role named at signup is refused and the person gets `signupRole`. Back
   * office roles are never here: a role not listed can only be given.
   */
  signupRoles: z.array(RoleId).optional(),
  /**
   * WHO KEEPS PEOPLE'S ACCOUNTS. The roles that make and remove other people's
   * accounts and set what decides what those people may do — their role,
   * account type, whether they are active, the workspace they act in, the
   * address they sign in with — through the application's data addresses.
   * Being allowed to write the account entity is not enough. Nobody sets these
   * on their own account there, a keeper included. A role a person may give
   * themselves at signup is never a keeper. Absent: the roles an ownership
   * rule on the account entity exempts (`unscopedRoles`); none, nobody.
   */
  accountKeepers: z.array(RoleId).optional().describe(
    "Roles that create, remove and set the access fields (role, account type, active, workspace, sign-in email) of " +
    "OTHER people's accounts through the data address. Name only roles the requirements give that duty; never a " +
    "role a person can take at signup. Leave it out when nobody should do this outside the sign-in and invite flows."),
  /**
   * WHOSE LOGIN IS A ROW OF THE ACCOUNT ENTITY. The roles whose people are
   * the entity marked `account` (a Candidate, a Member): their row is made
   * with their login, at signup, on first sign-in and in the seed. Every
   * other role signs in with a login alone. Absent, every role has one.
   * DITANS's account entity is the Candidate, and every employer, recruiter
   * and member of staff was also given a Candidate record (2026-11-24).
   */
  accountRoles: z.array(RoleId).optional(),
  /**
   * HOW PEOPLE SIGN IN. `password`: email and password (the default).
   * `magicLink`: a one-time link sent to the address, good for fifteen
   * minutes, used once. `sso`: the identity providers an organisation signs
   * in through — each an `auth` integration row holding the NAMES of its
   * issuer, client id and client secret (`SSO_<ID>_ISSUER`,
   * `SSO_<ID>_CLIENT_ID`, `SSO_<ID>_CLIENT_SECRET`; values live on the
   * platform). `kind: oidc` speaks OpenID Connect to the provider itself
   * (Entra, Google, Okta, or any issuer with discovery); `kind: saml` speaks
   * OIDC to the platform's SAML bridge, which speaks SAML to the enterprise.
   * `domains` limits who may sign in through it; `roleFrom` reads the role
   * off a claim (a group name → a role id), else `default`; `provisioning`
   * says whether a person unknown to the application is made on first
   * sign-in (`just_in_time`) or must have been invited (`invite_only`).
   * Password off with nothing else on is refused: nobody could sign in.
   */
  signIn: z
    .object({
      password: z.boolean().default(true),
      magicLink: z.boolean().default(false),
      /**
       * A NEW ACCOUNT PROVES ITS ADDRESS. DITANS made and signed in every
       * account at once, with no code sent, and testers found an unverified
       * example.com address let straight in (QA DIT-005/016, 2026-11-05).
       * On: a six-digit code goes to the address at sign-up and the account
       * reaches nothing but the code step until it is entered.
       */
      verifyEmail: z
        .boolean()
        .describe("A new account confirms its email with a six-digit code before it can use the application.")
        .default(false),
      verifyPath: z
        .string()
        .describe("The page that asks for the code, when the application draws its own (\"/signup?step=verify\"); else the platform's /verify-email.")
        .optional(),
      /**
       * WHAT A PASSWORD MUST BE, ON THE SERVER. DITANS's sign-up page asked for
       * eight characters with an uppercase letter, a number and a symbol, while
       * the sign-up route took any six (2026-12-01): the rule a page shows is
       * only a hint until every route that sets a password enforces it. Sign-up,
       * an invited person's set-password and the password reset all read this.
       * Absent: at least 8 characters, at most 128.
       */
      passwordRules: PasswordRules
        .describe("What every route that sets a password requires of it.")
        .optional(),
      /**
       * SIGN-IN RULES PER ROLE. A back office signs in more strictly than the
       * people it serves: DITANS's staff needed an authenticator app, longer
       * passwords, a short idle sign-out and an alert from a new device, while
       * professionals signing up kept today's sign-in (A-SI1, 2026-12-08).
       * Each entry names the roles it holds for; a person is held by every
       * entry naming one of their roles (the row's, and the one their
       * organisation gives them), the strictest of each winning. Absent:
       * every role signs in as before.
       */
      roleRules: z
        .array(SignInRoleRule)
        .describe(
          "Stricter sign-in for some roles: an authenticator app, their own password rules, a " +
          "session limit, an idle sign-out, alerts. A person is held by every entry naming one of " +
          "their roles, the strictest of each winning; a role in no entry signs in as everyone else does.",
        )
        .optional(),
      sso: z
        .array(
          z.object({
            id: z.string().regex(/^[a-z][a-z0-9_]{0,23}$/, "a short lower_snake id: entra, google, okta_saml"),
            name: z.string(),
            kind: z.enum(["oidc", "saml"]).default("oidc"),
            /**
             * WHO THE PROVIDER IS. `microsoft` and `entra` are the same
             * Microsoft sign-in (`entra` kept for the apps that said it first);
             * `google`, `microsoft` and `linkedin` have issuers of their own,
             * so an owner sets only the client; `okta` and `oidc` take the
             * issuer's address; `saml` goes through the platform's bridge.
             */
            provider: z.enum(["entra", "microsoft", "google", "linkedin", "okta", "oidc", "saml"]).default("oidc"),
            integration: IntegrationId.optional(),
            domains: z.array(z.string()).default([]),
            roleFrom: z
              .object({
                claim: z.string().default("groups"),
                map: z.record(z.string(), RoleId).default({}),
                default: RoleId.optional(),
              })
              .optional(),
            provisioning: z.enum(["invite_only", "just_in_time"]).default("just_in_time"),
            /**
             * THE ROLE A NEW PERSON IS MADE WITH when the provider makes their
             * account (`just_in_time`) and no group of theirs names one. Unlike
             * `roleFrom.default` it is given once, when the account is made: a
             * person whose role was changed later keeps it on every sign-in.
             */
            signUpRole: RoleId
              .describe("The role a person made on first sign-in through this provider starts with, when no group names one.")
              .optional(),
          }),
        )
        .default([]),
    })
    .default({}),
  /**
   * A string states policy and enforces nothing; a {@link RecordScopeRule}
   * is enforced. An entity with no rule is readable by every authenticated
   * user — correct when authorisation is by role rather than by record, and
   * a leak otherwise.
   */
  ownershipRules: z
    .array(
      z.union([
        z.string().describe(
          "Prose statement of an access rule. Documents policy; enforces nothing.",
        ),
        RecordScopeRule,
      ]),
    )
    .describe(
      "Who may reach which rows. A plain string is a prose statement of policy — " +
      "it documents the rule but nothing enforces it. An object is an enforceable " +
      "record-scoping rule: it is projected into src/lib/ownership-rules.ts and the " +
      "data engine adds it as a WHERE predicate to every read and write of that " +
      "entity, so declaring one here is what actually scopes the rows. An entity " +
      "with no object rule is readable by every authenticated user, which is " +
      "correct for an application whose authorisation is by role rather than by " +
      "record — say so in a string rule so the absence is a decision rather than " +
      "an omission.",
    )
    .default([]),
  protectedRoutes: z.array(z.string()).default([]),
  /**
   * SEVERAL ORGANISATIONS, SIDE BY SIDE. `organisation`: the tenant entity's
   * rows are organisations; people join them by signup or invite and hold a
   * role PER organisation (`memberRoles`); `platformRoles` are held
   * platform-wide and see every organisation. `organisationAdminRole` is the
   * member role that invites, removes and re-roles members. `signup` says
   * whether a new person creates an organisation, joins by invite, or either.
   */
  tenancy: z
    .object({
      kind: z.enum(["none", "organisation"]).default("none"),
      signup: z.enum(["creates_organisation", "joins_by_invite", "both"]).default("both"),
      memberRoles: z.array(z.string()).default([]),
      platformRoles: z.array(z.string()).default([]),
      organisationAdminRole: z.string().optional(),
      nameField: z.string().optional(),
      /** When each organisation answers at its own address: one sign-in
       *  across them all (`shared`), or a separate one at each. */
      addressSignIn: z.enum(["shared", "per_organisation"]).default("shared"),
    })
    .default({}),
  /** Superseded by `audit`; read by nothing. Kept so older documents load. */
  auditLogging: z.boolean().default(false),
  /**
   * THE TRAIL. `writes`: every create, update and delete of a record, with
   * who, when, before and after, kept in `forge_audit` — tamper-evident
   * (a hash chain) and immutable (the database refuses to change or erase a
   * row). `regulated`: writes plus sensitive reads (an unmasked value),
   * exports, sign-ins and sign-in failures, and a reason required on the
   * records named in `reasonRequired`. `reviewers` are the roles that open
   * the audit screen, export it and verify the chain; a level with none is
   * refused — a trail nobody may read is write-only. `retentionDays`
   * absent keeps everything.
   */
  audit: z
    .object({
      level: z.enum(["none", "writes", "regulated"]).default("none"),
      reviewers: z.array(z.string()).default([]),
      retentionDays: z.number().int().positive().optional(),
      reasonRequired: z.array(EntityId).default([]),
    })
    .default({}),
});

// ===========================================================================
// §37 · design system
// ===========================================================================

/**
 * §41–§45 — a design the user connected, recorded so citations into it resolve.
 *
 * The design itself is not here. A Figma extraction carries generated TSX per
 * screen and a rendered PNG per frame; §91 snapshots the whole Blueprint on
 * every accepted change, so putting it in the document would copy megabytes
 * into every version and pollute every `blueprintDiff` (§92). It lives beside
 * the Blueprint, and this is the record that says which file it was.
 *
 * What this *does* carry is what the rest of the document needs to make sense:
 * §14 evidence cites `source: "FIGMA-001"`, and `PageContract.figmaFrame`
 * names a node id. Neither means anything without knowing which file the id
 * belongs to. That is this record's job.
 */
export const DesignSourceFrame = z.object({
  nodeId: z.string(),
  name: z.string(),
  /** False for covers, icon sheets and styleguide boards — recorded rather
   *  than filtered, because the naming convention is the file author's, not
   *  ours, and a wrong guess silently deletes evidence (§49). */
  looksLikeScreen: z.boolean().default(true),
  /**
   * What the frame shows, read off its own heading with the shared chrome
   * removed. Fifteen frames of one real file all carried the same name, so
   * the planner routed them by position: the Ticket Queue became `/login`,
   * Front Desk became `/cases`, Policy Manager `/users/new` — 14 of 15 wrong.
   * A frame's heading is its identity; this is the evidence the planner
   * routes by (§48, §49).
   */
  shows: z.string().optional(),
  /**
   * THE DESIGNER'S OWN GROUPING: the Figma section the frame sits in, else
   * the Figma page it is on. A file of five hundred screens is organised by
   * whoever drew it — Billing on one page, Onboarding in a section — and that
   * is an enumeration made on purpose, not a guess. `ux_architecture` makes
   * one module per group (`modules[].designGroup`), and the frame's page is
   * put in that module, so a large design builds module by module.
   */
  group: z.string().optional(),
  /**
   * THE PRODUCT IT IS DRAWN IN: the top-level Figma section that holds it.
   * One file may draw several products side by side — a candidate app, a
   * recruiter portal, an admin back office — each with its own frame, menu
   * and people. Absent for a frame placed straight on its page.
   */
  portal: z.string().optional(),
  /** The frame's drawn width, in pixels: a phone screen or a desktop one. */
  width: z.number().optional(),
  /**
   * WHERE THE PROTOTYPE GOES FROM HERE: each link the designer wired from this
   * frame to another of the design's frames, how it opens (`overlay` — over
   * this screen, a dialog or drawer; `swap` — replaces the overlay that is
   * open; `navigate` — another screen; `state` — a variant of this one;
   * `scroll` — within it) and the words on what is pressed (`via`). The page
   * set reads them to group frames into pages: a frame opened as an overlay
   * is part of the page it opens over.
   */
  links: z
    .array(
      z.object({
        to: z.string(),
        kind: z.enum(["navigate", "overlay", "swap", "state", "scroll"]),
        via: z.string().optional(),
      }),
    )
    .optional(),
});

export const DesignSource = z.object({
  /** `FIGMA-001` or `UXPILOT-001`. Its own sequence per provider — a design
   *  source is evidence, not a Blueprint artifact, so it is deliberately
   *  outside ID_PREFIXES. */
  id: z.string().regex(/^(FIGMA|UXPILOT)-\d{3,}$/),
  /** Which tool the design lives in. Every seam below is named for Figma,
   *  which came first; a UX Pilot source fills the same fields with its own
   *  identifiers (`fileKey` is the page id, a frame's `nodeId` is a design id). */
  type: z.enum(["figma", "uxpilot"]).default("figma"),
  /** Figma file key · UX Pilot page id. */
  fileKey: z.string(),
  /** Set when the user linked one frame rather than the whole file (§41). */
  nodeId: z.string().optional(),
  url: z.string().default(""),
  name: z.string().default(""),
  extractedAt: z.string().default(""),
  frames: z.array(DesignSourceFrame).default([]),
  /**
   * WHETHER THIS DESIGN IS EVIDENCE OR THE SPECIFICATION.
   *
   * §48 is right that a design is normally evidence: a screen proves a
   * capability is reachable and says nothing about who may use it or what
   * happens when it is refused. That is `evidence`, and it stays the default —
   * one connected dashboard legitimately implies a sign-in, the lists behind
   * its numbers, and the forms that create them.
   *
   * `specification` is the other thing a person means: build these screens and
   * no others. `page_planner.page_slots` then asks its question frame by frame
   * instead of entity by entity, so the answer space is the design rather than
   * the cross-product of the data model.
   *
   * Its own docstring is why this is a source property and not a heuristic:
   * pruning was considered and rejected because "the obvious signals do not
   * discriminate" — every entity carries requirements, and matching names
   * against the description is "string-matching a heuristic into a rule". A
   * frame list is neither. It is an enumeration the user connected on purpose.
   *
   * Per source, because a project may connect a specification and a reference
   * and mean different things by them.
   */
  treatAs: z.enum(["evidence", "specification"]).default("evidence"),
  /** §102 — what the design could not answer, so a thin reference looks thin
   *  instead of passing for a complete one. Each is a clarification owed to
   *  the user before the DAG builds against it (§48, §50). */
  gaps: z.array(z.string()).default([]),
  /**
   * What every screen of this design shares — its chrome — read as evidence
   * (§48). The rail is the same subtree on every frame; `services/figma/chrome`
   * finds it by that definition and records what it says here, in the order
   * the designer drew it. `ux_architecture`, the one author of
   * `navigation.tree`, reads this and reproduces it; before it existed every
   * Figma application got the generic sidebar with the drawn one rendered
   * inside each page.
   *
   * Absent for a design with one frame, or frames that share nothing.
   */
  chrome: z
    .object({
      sidebar: z.object({
        /**
         * The rail AS DRAWN, entry by entry in document order, for the
         * architect to read: an entry is a block of the rail's lists — its
         * labels together, the size of its icon if it has one, whether it is
         * filled, and any action the transform bound. What is brand, status,
         * heading or destination is the architect's decision, made from this;
         * the sorted `brand`/`groups` below are the older, bound-only reading.
         */
        drawn: z
          .array(
            z.object({
              labels: z.array(z.string()).default([]),
              /** Icon size in px, when the entry carries an image. */
              icon: z.number().nonnegative().optional(),
              filled: z.boolean().default(false),
              navigate: z.string().optional(),
              workflow: z.string().optional(),
              /** A nested list inside the entry, read the same way. */
              children: z.array(z.any()).default([]),
            }),
          )
          .default([]),
        brand: z.array(z.string()).default([]),
        groups: z
          .array(
            z.object({
              label: z.string().default(""),
              items: z
                .array(
                  z.object({
                    label: z.string(),
                    navigate: z.string().optional(),
                    workflow: z.string().optional(),
                  }),
                )
                .default([]),
            }),
          )
          .default([]),
      }),
      /** How many screens the rail was found on. */
      sharedBy: z.number().int().nonnegative(),
    })
    .optional(),
});

/**
 * §47 — the owner's own mark, as a file the generated application carries.
 *
 * A logo already reached the platform and was already read: `/api/brand/extract/logo`
 * derives the palette from one and then drops the image. So "put our brand colours,
 * the green from our logo" worked and "put our logo in the corner" had nowhere to
 * land — there was no field to write, and the owner's phrasebook closed on
 * "colours and type can change; no image can be supplied".
 *
 * `file` is a path RELATIVE TO THE PROJECT'S OUTPUT DIRECTORY — beside the
 * Blueprint itself, not an attachment id and not an absolute path. An attachment is
 * a chat artifact and may be swept; the mark is part of what the application IS, and
 * has to survive a rebuild that reads nothing but this document. The projection
 * copies it into the generated tree's `public/`, and the shell renders it where the
 * application's name is.
 */
export const BrandLogo = z.object({
  file: z.string().min(1),
  /** What is read aloud in place of the image. Defaults to the application's name. */
  alt: z.string().default(""),
  mediaType: z.string().default("image/png"),
  /**
   * Intrinsic pixel size, when the image could be measured. The shell scales the
   * mark to the height it has, and uses the ratio to keep a wide wordmark from
   * being squared off; absent, it falls back to a square box.
   */
  width: z.number().int().positive().optional(),
  height: z.number().int().positive().optional(),
});

export const DesignSystem = z.object({
  visualPersonality: z.string().default(""),
  /**
   * The products this application should look and feel as good as — chosen
   * for ITS domain and audience, each with what to take from it. Every page
   * was written to "the best modern SaaS products — Linear, Stripe, Notion,
   * Vercel" and judged against them, so a street-food menu and a fashion app
   * came out as developer dashboards (2026-10-02). The page writer and the
   * page reviewer hold each page to these instead.
   */
  references: z
    .array(z.object({ product: z.string(), takeaway: z.string() }))
    .describe(
      "Two to four real, well-known products in THIS application's own field and for its "
      + "audience whose experience it should match, each with the one thing to take from it "
      + "(a layout idea, a way of presenting the main record, a tone). Not developer tools "
      + "unless this is one.",
    )
    .default([]),
  colors: z.record(z.string(), z.string()).default({}),
  typography: z.record(z.string(), z.string()).default({}),
  spacing: z.record(z.string(), z.string()).default({}),
  radius: z.record(z.string(), z.string()).default({}),
  borders: z.record(z.string(), z.string()).default({}),
  elevation: z.record(z.string(), z.string()).default({}),
  /**
   * How motion is used, as a free record the projector reads into the app's
   * motion tokens: `level` (`none` | `subtle` | `expressive` — how much the UI
   * moves at all), and optionally `durationFast`/`durationNormal`/`easing`.
   * Every generated app shared one fixed, library-default motion regardless of
   * personality; a playful consumer app and a restrained finance tool moved
   * identically. Chosen by the design system agent from the register and the
   * personality, projected to `--motion-*` and the `data-motion-level` the kit
   * reads.
   */
  motion: z.record(z.string(), z.string()).default({}),
  /**
   * The design LANGUAGE this application is built in — a coherent register
   * that bundles how it reads, not a colour. One of the director's known
   * registers (e.g. `editorial`, `utility`, `warm`, `luxe`, `playful`,
   * `minimal`) or a short phrase when none fits. It is chosen for the domain
   * and audience and then expressed through the palette, type pairing,
   * elevation, motion and density — so a fashion shop and an admin tool reach
   * for different languages instead of the one dashboard look. Kept here so
   * the page writer and reviewer hold the app to the register it declared.
   */
  register: z.string().default(""),
  navigationApproach: z.string().default(""),
  /**
   * The photographs the application uses, by the job each does: the sign-in
   * page's brand panel (`auth`), the band that leads a dashboard (`hero`), an
   * illustrated empty state (`empty`). The design agent writes the `query` and
   * `alt`; the `imagery` service node fills `url`, `thumbUrl` and `credit` from
   * Unsplash when the platform has a key, and pages fall back to the brand
   * gradient when it has not. `credit` is shown beside the picture — the
   * licence asks for it.
   */
  imagery: z
    .array(
      z.object({
        role: z.enum(["auth", "hero", "empty"]),
        query: z.string().min(1),
        alt: z.string().default(""),
        url: z.string().default(""),
        thumbUrl: z.string().default(""),
        credit: z.object({ name: z.string(), link: z.string() }).optional(),
      }),
    )
    .default([]),
  /**
   * The application's frame, decided with the rest of the look: how the
   * navigation is built (`chrome`) and how the sign-in screen is composed
   * (`auth`). Every generated app shipped the same hover-expand rail and the
   * same split sign-in because nothing carried this decision to the shell,
   * which has six of each. Derived from `navigationApproach` and the
   * personality when the design does not state it.
   */
  shell: z
    .object({
      chrome: z.enum(["standard-rail", "wide-rail", "icon-rail", "floating-rail", "right-rail", "topbar", "dock"]),
      auth: z.enum(["split-editorial", "split-reversed", "side-panel", "centered-minimal", "brand-wash", "top-anchored"]),
      /**
       * What the navigation is painted with: `dark` (the design's inverse
       * surface), `brand` (the primary colour), `light` (a card beside the
       * page), `tinted` (the ground washed with the primary). Every rail was
       * the inverse surface — the one navy rail on a warm pediatric app and a
       * stark tool alike. Derived from the personality when not stated.
       */
      tone: z.enum(["dark", "brand", "light", "tinted"]).optional(),
      /*
       * WHAT MAKES ONE FRAME THIS PRODUCT'S AND NOT ANOTHER'S. The three
       * choices above only move the menu and paint it; the mark, the way a
       * destination is drawn and lit, the group headings and the frame's edge
       * stayed one lockup in every application, so two apps with different
       * frames still read as one product with its menu moved (2026-12-31).
       */
      /** How the product is signed in the frame when it has no logo:
       *  `monogram` (its initial on a filled tile), `outlined` (the initial in
       *  a ring of the primary), `wordmark` (the name alone, set in the
       *  heading face), `glyph` (a symbol for what it does, `markGlyph`,
       *  beside the name). */
      mark: z.enum(["monogram", "outlined", "wordmark", "glyph"]).optional(),
      /** The lucide icon name `glyph` draws — chosen for the domain (`truck`,
       *  `stethoscope`, `utensils`), never a sparkle. */
      markGlyph: z.string().optional(),
      /** How a destination is drawn and lit: `pill` (a soft rounded fill),
       *  `bar` (square rows, the lit one marked by a line at its edge),
       *  `block` (a filled control in the primary), `ink` (no fill — the lit
       *  one only changes colour and weight). */
      item: z.enum(["pill", "bar", "block", "ink"]).optional(),
      /** How the menu's groups are headed: `caps` (small spaced capitals),
       *  `quiet` (sentence case in a muted ink), `rules` (no words — a hairline
       *  between groups). */
      groups: z.enum(["caps", "quiet", "rules"]).optional(),
      /** Where the frame meets the page: `hairline` (a one-pixel line),
       *  `shadow` (a soft lift, no line), `seamless` (neither — told apart by
       *  its paint alone). */
      edge: z.enum(["hairline", "shadow", "seamless"]).optional(),
      /** Why this frame, in a sentence: what about the product and its use
       *  chose it. A frame nobody can give a reason for is the default. */
      why: z.string().optional(),
    })
    .optional(),
  informationDensity: z.enum(["compact", "comfortable", "spacious"]).default("comfortable"),
  responsiveRules: z.array(z.string()).default([]),
  accessibilityRules: z.array(z.string()).default([]),
  interactionConventions: z.array(z.string()).default([]),
  /** §47 — set when the design system was extracted from a Figma file. */
  derivedFromFigma: z.boolean().default(false),
  /**
   * Why each frame-derived token was chosen: the number of times the frames
   * use it. Present only when the file published no variables and the
   * scheme was counted off the frames instead (§49 — an inference carries
   * its evidence). `background: 74` beside `#f7f3eb` lets a reader see the
   * ground was the ground and not a guess.
   */
  paletteEvidence: z.record(z.string(), z.number()).optional(),
  /**
   * The owner's logo, when they supplied one. Absent is the normal case: an
   * application built from a description has no mark, and the shell shows the
   * application's initial rather than an empty box.
   */
  logo: BrandLogo.optional(),
  /**
   * What the sign-in screen says, in this product's own voice.
   *
   * The sign-in page is the first screen anyone sees and it was the last one
   * anybody wrote: every generated app greeted its users with "Welcome to
   * {app}" beside "Welcome back / Sign in to {app}", because the only words
   * the page could reach were built from the application's name. A table of
   * per-archetype greetings was written to end that (`services.design_dna`)
   * and the Blueprint path never wrote it, so the greeting stayed. It is the
   * fastest same-generator tell there is, and the cheapest to lose.
   *
   * Four strings, because the page has two halves: `headline` and `subhead`
   * carry the brand panel — what this product IS, to someone who has not
   * signed in yet — and `title` and `sub` sit over the form. `{app}` in any
   * of them is replaced with the application's name. Left empty, the old
   * built-from-the-name wording stands, so nothing regresses.
   */
  authCopy: z
    .object({
      headline: z.string().default(""),
      subhead: z.string().default(""),
      title: z.string().default(""),
      sub: z.string().default(""),
    })
    .partial()
    .optional(),
});

// ===========================================================================
// §14–15 · requirements
// ===========================================================================

export const Requirement = z.object({
  ...artifactBase,
  id: RequirementId,
  description: z.string(),
  /** §14 — where this requirement came from. Never empty for an approved req. */
  evidence: z.array(Evidence).default([]),
  /** Overrides the optional base confidence: a requirement always has one (§15). */
  confidence: Confidence.default(0.5),
  acceptanceCriteria: z.array(z.string()).default([]),
  /** Recorded when confidence sat in the 0.70–0.90 band (§17). */
  assumption: z.string().optional(),
  /**
   * The capability area this requirement belongs to, in the product's own
   * words ("Booking", "Clinic admin"). The requirements review groups by it,
   * so a person reads fourteen requirements as six things the app does.
   */
  area: z.string().optional(),
  /**
   * The Blueprint section that SATISFIES this requirement — a `SECTION_OWNER`
   * key (`designSystem`, `security`, `pageLayouts`, `workflows`, …). A global
   * requirement (an app-wide colour palette, a security posture) is satisfied
   * by the one section that implements it, not by every page that merely runs
   * under it. The observer grades each requirement against the node that owns
   * it: a `designSystem`-owned palette requirement is judged against the
   * design tokens, never demanded inside a page's component tree — which never
   * carries colour and so could never satisfy it. Omitted means page-scoped
   * (the historical default): judged by whichever artifact cites it.
   */
  owner: z.string().optional(),
});

/** §15 — per-area completeness, 0..1. Drives which questions Smith asks. */
export const Completeness = z.object({
  applicationPurpose: Confidence.default(0),
  domain: Confidence.default(0),
  roles: Confidence.default(0),
  capabilities: Confidence.default(0),
  data: Confidence.default(0),
  pages: Confidence.default(0),
  workflows: Confidence.default(0),
  businessRules: Confidence.default(0),
  integrations: Confidence.default(0),
  security: Confidence.default(0),
  reporting: Confidence.default(0),
});

// ===========================================================================
// §20 · decision memory
// ===========================================================================

export const Decision = z.object({
  id: DecisionId,
  decision: z.string(),
  reason: z.string().default(""),
  source: z.enum(["user", "smith_recommendation", "domain_default", "figma", "uxpilot"]),
  approvedBy: z.enum(["user", "smith"]).default("smith"),
  version: z.number().default(1),
  supersedes: DecisionId.optional(),
  /** §20 — future agents must respect this unless deliberately changed. */
  binding: z.boolean().default(true),
  /**
   * §22 — a decision has a lifecycle like any other artifact; `supersedes`
   * above only makes sense if it does. Every ID-bearing section carries a
   * status and the allocator stamps one on write, so omitting it here made
   * decisions the one artifact the Blueprint could not actually store.
   */
  status: ArtifactStatus.default("PROPOSED"),
});

/**
 * §25 + §95 — a user approval at one of the four gates.
 *
 * Deliberately not a `Decision`. §20 decisions are constraints on the
 * application that future agents must respect ("use left navigation, because
 * there are multiple modules"); an approval is a fact about the process ("the
 * user saw the definition at version 3 and accepted it"). Filing approvals in
 * `decisions` would make every gate crossing a binding design constraint, and
 * artifacts cite decisions by id — a page would end up citing a consent event
 * as its rationale.
 *
 * `digest` is what makes the record mean anything. Without it "approved" is
 * unfalsifiable: the Blueprint moves on and the approval still reads as
 * current. With it, an approval whose digest no longer matches what the
 * Blueprint now says is *stale*, and §76's rule that the document must not
 * silently diverge from what was agreed applies to consent too.
 */
export const ApprovalGate = z.enum([
  "understanding", // §95 Gate 1 — is this what you want to build?
  "blueprint",     // §95 Gate 2 — are the modules, users and behaviour right?
  "plan",          // §95 Gate 3 — should Smith proceed with this build?
  "deployment",    // §95 Gate 4 — the checks passed; deploy?
]);

export const Approval = z.object({
  gate: ApprovalGate,
  /** §25's three answers: accept, modify, discuss. */
  outcome: z.enum(["accepted", "changes_requested", "discussed"]),
  /** Blueprint version this answer was given against (§91). */
  version: z.number().int().min(1),
  at: z.string().describe("ISO-8601 timestamp"),
  /** Stable hash of exactly what was shown. See the note above. */
  digest: z.string().default(""),
  /** The message the user answered with, in the transcript (§14). */
  message: z.string().default(""),
  /** What they asked to change, when the outcome was `changes_requested`. */
  note: z.string().default(""),
});

// ===========================================================================
// §11 · tests  (§77)
// ===========================================================================

export const Test = z.object({
  id: TestId,
  name: z.string(),
  kind: z.enum([
    "unit",
    "api",
    "database",
    "integration",
    "business_rule",
    "workflow",
    "permission",
    "component",
    "smoke",
    "build",
  ]),
  /** §75 Requirement↔Test edge. */
  verifies: z.array(AnyArtifactId).default([]),
  file: z.string().optional(),
  ...artifactBase,
});

// ===========================================================================
// §11 · runtime, database, deployment  (§63, §57, §90)
// ===========================================================================

export const Runtime = z.object({
  framework: z.literal("nextjs").default("nextjs"),
  language: z.literal("typescript").default("typescript"),
  packageManager: z.string().default("npm"),
  nodeVersion: z.string().default(">=20.19"),
  /**
   * What happened the last time the application was assembled — the install
   * and build exit codes and a verdict (§70).
   *
   * The `preview` projection has written this since it was built and the
   * contract did not declare it, so `additionalProperties: false` rejected
   * every Blueprint the engine produced. The document was written by the
   * engine and refused by the engine: the next `save()` raised, which made a
   * generated application permanently unmodifiable — Smith's move died before
   * it started, on every project.
   */
  build: z
    .object({
      install: z.number().optional(),
      build: z.number().optional(),
      status: z.string().optional(),
    })
    .optional(),
  /**
   * Substitution markers still in the assembled tree, `[]` when none.
   *
   * THE SAME OMISSION AS `build`, one field along. `_project_preview` has
   * written this since it was added and the contract never declared it, so
   * every Blueprint carrying it failed validation on the next `save()` —
   * five generated applications in `output/` are unmodifiable for this reason
   * alone, and the error names `placeholders` rather than the projection that
   * wrote it.
   */
  placeholders: z.array(z.string()).optional(),
  /**
   * What the build proved wrong and could not repair (`build_repair`): a
   * control that would refuse its first click, a table or demo row the
   * database refused. The app ships with these said, rather than the run
   * ending with nothing.
   */
  issues: z.array(z.record(z.string(), z.unknown())).optional(),
  /** The throwaway-database check at the build (`data_gate`): ok, skipped, rebuilt, push, seed. */
  database: z.record(z.string(), z.unknown()).optional(),
  /**
   * Planned pages against pages the application actually serves (§72).
   *
   * A run that plans N pages and ships fewer reports success: composition
   * fails per subject, every projection downstream faithfully projects what
   * survived, `next build` compiles it, and the missing routes are found by a
   * person clicking on them. Two real builds went 53 -> 27 and 38 -> 23 that
   * way. Recorded on every run, `complete` included — a missing key would mean
   * the check did not run, which is a different fact from no shortfall.
   */
  pages: z
    .object({
      planned: z.number(),
      served: z.number(),
      missing: z.array(z.string()).default([]),
      status: z.enum(["complete", "short"]),
    })
    .optional(),
  /**
   * Whether the assembled application actually started, and what it served.
   *
   * THE THIRD TIME THIS OMISSION HAS SHIPPED. `build` and `placeholders` above
   * both record the same failure: the assemble node wrote a field this
   * contract did not declare, `additionalProperties: false` refused it, and
   * every generated application became unmodifiable on its next `save()`.
   * The boot check wrote `boot` on 2026-09-17 without declaring it first, and
   * it reached UAT that way — caught by the regression suite scanning a fresh
   * build's Blueprint, after the cutover, not before it.
   *
   * `status` is the entry route's HTTP status. A boot that fails raises and is
   * never recorded here, so a present `boot` always means the app served.
   */
  boot: z
    .object({
      entry: z.string(),
      port: z.number().optional(),
      status: z.number(),
      seconds: z.number().optional(),
    })
    .optional(),
  /**
   * What the page reviewer found, per page id: its score each time it was
   * looked at, whether it passed, and whether it was rewritten. Written by the
   * `page_review` node (declared before its producer, so the first review
   * never meets `additionalProperties: false`).
   */
  pageReview: z
    .record(
      z.object({
        scores: z.array(z.number().nullable()).default([]),
        passed: z.boolean().nullable().optional(),
        rewritten: z.boolean().nullable().optional(),
      }),
    )
    .optional(),
  /**
   * The whole application used before the build is done: every page opened
   * as every role it is for, its controls pressed, what it shows read
   * (`services/blueprint/app_check`). `working` of `pages` work for everyone
   * they are for; `fixed` were repaired during the check; `failing` still do
   * not, and are named in the completion message. Declared before its
   * producer writes it.
   */
  check: z
    .object({
      pages: z.number(),
      working: z.number(),
      fixed: z.array(z.string()).default([]),
      failing: z.array(z.string()).default([]),
      /** Pages the check could not open — its own failure, never the app's; said, never repaired. */
      untried: z.array(z.string()).default([]),
      /** The Blueprint version the check reflects; a later version is a
       *  change nobody has used the app after. */
      version: z.number().optional(),
    })
    .optional(),
  /**
   * The application scored against the definition of success, written by the
   * checks that run after hand-over (`services/blueprint/scorecard`): pages
   * built and working, routes answering as declared for every role, access
   * (each role sees only its rows), logic (processes run through, rules
   * refuse their refused case), domain (the reference answered) and smith
   * (what the fix loop closed). `untried` is what a check could not try —
   * its own failure, never the application's — and is never repaired.
   */
  scorecard: z
    .object({
      version: z.number().optional(),
      at: z.string().optional(),
      status: z.enum(["checking", "fixing", "done", "stopped"]).default("checking"),
      criteria: z
        .record(
          z.object({
            total: z.number().default(0),
            green: z.number().default(0),
            red: z.array(z.record(z.string(), z.unknown())).default([]),
            untried: z.array(z.record(z.string(), z.unknown())).default([]),
            /**
             * What no check can judge here — a rule that gates no process, a
             * trail nobody declared — with its reason, counted nowhere. Written
             * since 0537a239 and never declared, so a card holding one refused
             * every save of the document during the checks (pah7lhfz,
             * 2026-10-21).
             */
            skipped: z.array(z.record(z.string(), z.unknown())).optional(),
          }),
        )
        .default({}),
      fix: z
        .object({
          turns: z.number().default(0),
          yield: z.array(z.number()).default([]),
          stopped: z.string().nullable().optional(),
        })
        .optional(),
    })
    .optional(),
});

export const Database = z.object({
  engine: z.literal("postgres").default("postgres"),
  /** §89 — provider abstraction so hosting can change without a rewrite. */
  provider: z.string().default("neon"),
  migrationsApplied: z.array(z.string()).default([]),
  seeded: z.boolean().default(false),
});

/**
 * An address the published application answers at besides its own
 * `<project>.vercel.app`: the owner's domain (`acme.com`) or subdomain
 * (`app.acme.com`), or the address Tentoro gives every app. Forge attaches it
 * to the app's Vercel project, tells the owner the DNS records to add, and
 * watches until it answers; `status` changes only when that changes, so the
 * definition is not rewritten on every check (the checks themselves are kept
 * in the project's `.forge/domains.json`).
 */
export const DomainEntry = z.object({
  name: z.string().min(3),
  /** `apex` is a bare domain (acme.com), `subdomain` one under it, `tentoro`
   *  the address the platform gives the app, `organisations` a wildcard
   *  (`*.clinicapp.com`) under which each organisation answers at its own
   *  address (`acme.clinicapp.com`). */
  kind: z.enum(["subdomain", "apex", "tentoro", "organisations"]).default("subdomain"),
  /** The address sign-in, email links and the phone app use. At most one. */
  main: z.boolean().default(false),
  /** `waiting`: added, its records or its first publish not there yet;
   *  `live`: it answers with a valid certificate; `failed`: it stopped, or
   *  never started, answering — `reason` says why. */
  status: z.enum(["waiting", "live", "failed"]).default("waiting"),
  reason: z.string().optional(),
  /** Requests for this address go to that one (a permanent redirect): the
   *  `www.` companion Forge adds beside a bare domain. Never main. */
  redirectTo: z.string().optional(),
  addedAt: z.string().optional(),
  liveAt: z.string().optional(),
});

export const Deployment = z.object({
  provider: z.enum(["vercel"]).default("vercel"),
  /** The addresses the published application answers at (`DomainEntry`). */
  domains: z.array(DomainEntry).default([]),
  /** What opening `<project>.vercel.app` does once another address is the
   *  main one: send people there, or keep answering as before. */
  oldAddress: z.enum(["redirect", "keep"]).default("redirect"),
  preview: z
    .object({
      status: z.enum(["stopped", "starting", "running", "failed"]).default("stopped"),
      url: z.string().optional(),
    })
    .default({ status: "stopped" }),
  production: z
    .object({
      status: z.enum(["none", "deploying", "deployed", "failed"]).default("none"),
      deploymentId: DeploymentId.optional(),
      url: z.string().optional(),
    })
    .default({ status: "none" }),
});

// ===========================================================================
// §21 · code mapping
// ===========================================================================

/**
 * Where a Blueprint concept lives in the generated source.
 *
 * This is Smith's Layer-4 memory (§8) and the substrate for impact analysis
 * (§71): given a changed requirement, the set of files to regenerate is a
 * lookup rather than a search.
 */
export const CodeMapEntry = z.object({
  artifact: AnyArtifactId,
  frontend: z.array(z.string()).default([]),
  api: z.array(z.string()).default([]),
  service: z.array(z.string()).default([]),
  test: z.array(z.string()).default([]),
  entity: EntityId.optional(),
});

// ===========================================================================
// §92 · change history
// ===========================================================================

export const ChangeRecord = z.object({
  version: z.number(),
  at: z.string().describe("ISO-8601 timestamp"),
  userRequest: z.string(),
  smithInterpretation: z.string().default(""),
  /** JSON-Patch style diff against the previous Blueprint version. */
  blueprintDiff: z.array(z.record(z.string(), z.unknown())).default([]),
  affectedArtifacts: z.array(AnyArtifactId).default([]),
  migrations: z.array(z.string()).default([]),
  tests: z.array(TestId).default([]),
  verification: z.enum(["passed", "failed", "skipped"]).default("skipped"),
  deploymentStatus: z.string().optional(),
});

// ===========================================================================
// §94 · application state machine
// ===========================================================================

export const ApplicationState = z.enum([
  "DISCOVERY",
  "CLARIFICATION",
  "DEFINITION",
  "BLUEPRINT_REVIEW",
  "PLANNING",
  "PLAN_REVIEW",
  "IMPLEMENTATION",
  "DATABASE_PROVISIONING",
  "BUILD",
  "VERIFICATION",
  "PREVIEW",
  "ITERATION",
  "READY",
  "EXPORT_DEPLOY",
  "MAINTENANCE",
]);

// ===========================================================================
// The Blueprint
// ===========================================================================

export const BLUEPRINT_SCHEMA_VERSION = "1" as const;

// ===========================================================================
// App flows — the paths people take through the application
// ===========================================================================

/**
 * One step of a flow: where the person is, what they do there, and how they
 * get to the next step.
 */
export const FlowStep = z.object({
  /** The screen they are on. */
  page: PageId,
  /** The part of it — a tab, the panel a record opens in — by its section key. */
  section: z.string().optional(),
  /**
   * What they do here, in their words: "Choose a size", "Add to cart",
   * "Place order". Empty on the step a flow ends on.
   */
  does: z.string().default(""),
  /** The process that does it, when one does. */
  workflow: WorkflowId.optional(),
  /**
   * How they reach the next step: `go` — they are taken there when this step
   * is done (placing an order opens the order); `offer` — they stay, and are
   * shown the way (a "View cart" after adding); `menu` — they go there
   * themselves, by the menu or a tab.
   */
  then: z.enum(["go", "offer", "menu"]).default("go"),
  /**
   * The record the next step opens with — the one this step chose or made
   * ("Place order" carries the Order: the next step opens that order).
   */
  carries: EntityId.optional(),
});

/**
 * A path a person takes through the application to reach one of their
 * goals: Home → a product → the cart → checkout → their order.
 *
 * THE APPLICATION KNEW WHERE THINGS WERE, NOT HOW ANYONE MOVED. ToroCommerce
 * (forge-v3, 2026-10-07) had its screens, sections and processes, and two
 * links between eleven screens: placing an order left the customer on an
 * empty cart, a featured product opened a search for its own name, nothing
 * offered the cart after adding to it. The journeys the planner was asked
 * for shaped the screens and were then thrown away. A flow keeps them: the
 * page writer is told each screen's hand-offs, each process's landing is
 * read from it, the build walks it as its person, and it is drawn.
 */
export const AppFlow = z.object({
  id: JourneyId,
  /** "Buy something", "Fulfil an order". */
  name: z.string(),
  /** Who takes it — the role the person holds. */
  role: RoleId.optional(),
  /** The goal it reaches, in the person's terms (one of their persona's goals). */
  goal: z.string().default(""),
  /** In order; the last is where it ends. */
  steps: z.array(FlowStep).min(2),
  /** What the person sees when it is done: "their order, open, with its status". */
  ends: z.string().default(""),
  ...artifactBase,
});

// ===========================================================================
// THE APPLICATION'S EMAILS, AS ITS OWNER DESIGNED THEM
// ===========================================================================

/**
 * One piece of an email, in the order it is read. The words of a block may
 * name what the email was sent with: `{{subject}}`, `{{content}}` (the words
 * a workflow's email step or the platform wrote), `{{code}}`, `{{link}}`,
 * `{{app.name}}`, `{{recipient.email}}`, `{{year}}`. A block is laid out by
 * the platform's email renderer for every mail client — no code, no HTML.
 */
export const EmailBlock = z.object({
  /** Stable within its template, so an editor can move and change it. */
  id: z.string().regex(/^[a-z0-9_-]{1,40}$/),
  type: z.enum(["heading", "text", "content", "button", "code", "image", "divider", "spacer", "note"]),
  /** heading / text / note / button: the words. content: unused (it is the sent words). */
  text: z.string().max(4000).optional(),
  /** button: where it goes (`{{link}}` for the link the email was sent with). image: where a click goes. */
  href: z.string().max(2000).optional(),
  /** image: the picture's address (`{{app.logo}}` for the application's logo). */
  src: z.string().max(2000).optional(),
  alt: z.string().max(200).optional(),
  /** image: shown width in pixels (it never grows past the email). */
  width: z.number().int().min(16).max(600).optional(),
  align: z.enum(["left", "center", "right"]).optional(),
  /** heading: large or small. spacer: small, medium or large. */
  size: z.enum(["small", "medium", "large"]).optional(),
});

/**
 * How every email of the application looks: its colours, its logo and its
 * footer. Copied from the application's brand when the owner (or Smith) turns
 * the designer on, then theirs to change; a template never repeats it.
 */
export const EmailTheme = z.object({
  /** The header band, buttons and links. */
  brandColor: z.string().max(32).default("#2563eb"),
  /** Words on the brand colour. */
  onBrandColor: z.string().max(32).default("#ffffff"),
  /** Behind the email card. */
  backgroundColor: z.string().max(32).default("#f4f5f7"),
  /** The email card. */
  panelColor: z.string().max(32).default("#ffffff"),
  textColor: z.string().max(32).default("#1f2937"),
  mutedColor: z.string().max(32).default("#6b7280"),
  /** A web-safe font stack; the first a mail app has is used. */
  font: z.string().max(200).default("Arial, Helvetica, sans-serif"),
  /** Corner rounding of the card and buttons, in pixels. */
  radius: z.number().int().min(0).max(24).default(8),
  /** band: logo on a band of the brand colour. plain: logo on the card. none: no header. */
  header: z.enum(["band", "plain", "none"]).default("band"),
  /** The logo's address; empty shows the application's name instead. */
  logo: z.string().max(2000).default(""),
  /** filled or outline buttons. */
  buttonStyle: z.enum(["filled", "outline"]).default("filled"),
  /** Under every email; may name {{app.name}} and {{year}}. */
  footer: z.string().max(1000).default("© {{year}} {{app.name}}"),
});

/**
 * One kind of email and how it is laid out. `key` is the kind:
 * the platform's own (`sign_in_code`, `password_reset`, `two_step_code`,
 * `verify_email`, `magic_link`, `new_device`, `sign_in_paused`, `invite`,
 * `notification`), `workflow` (every workflow email step that names no
 * other), or `custom_<name>`, which a workflow's email step chooses by its
 * `template`. `on: false` keeps the design but sends that kind as before.
 */
export const EmailTemplate = z.object({
  key: z.string().regex(/^(sign_in_code|password_reset|two_step_code|verify_email|magic_link|new_device|sign_in_paused|invite|notification|workflow|custom_[a-z0-9_]{1,40})$/),
  /** What the owner calls it, for a custom template. */
  name: z.string().max(120).optional(),
  on: z.boolean().default(true),
  /** Replaces the subject; may name {{subject}}. Empty keeps the subject as sent. */
  subject: z.string().max(300).optional(),
  /** A line mail apps show beside the subject. */
  preheader: z.string().max(300).optional(),
  blocks: z.array(EmailBlock).max(40).default([]),
});

/**
 * THE APPLICATION'S EMAILS. The words of an email come from where it was
 * sent — a workflow's email step, or the platform's own message (a sign-in
 * code, an invitation) — and its look from here: a theme every email shares
 * and, per kind of email, the blocks it is laid out in. Absent, emails go out
 * as before (the application's own `layoutEmail`, else the words alone).
 * A kind with a template that is on is laid out by the designer even where
 * the application has its own `layoutEmail`; the owner chose it.
 */
export const Emails = z.object({
  /** Lay out every email in the theme, even a kind with no template of its own. */
  themeAll: z.boolean().default(true),
  theme: EmailTheme.default({}),
  templates: z.array(EmailTemplate).max(60).default([]),
});

/**
 * HOW THE APPLICATION APPEARS IN SEARCH AND WHEN IT IS SHARED. Written by its
 * owner (App settings → SEO) and by Smith when asked; no build agent writes it,
 * so what a person chose is never merged over by a model's proposal. Absent,
 * every page still has a title (its name, in `titleTemplate`), the
 * application's description, and its public pages are indexed on the live app
 * (never on the test version, and never a page behind sign-in).
 */
export const SeoHeadTag = z.object({
  id: z.string().min(1).max(60),
  /** What is put on every page: a script (by address, or its code), a meta tag, or a link tag. */
  kind: z.enum(["script", "meta", "link"]),
  /** A script's address. */
  src: z.string().max(2000).optional(),
  /** A script's own code, when it has no address. */
  code: z.string().max(20000).optional(),
  /** The tag's attributes (a meta tag's `name` and `content`, a link's `rel` and `href`, a script's `async`). */
  attrs: z.record(z.string().max(2000)).default({}),
  /** Which side carries it: the live app only, unless the owner says the test version too. */
  environments: z.array(z.enum(["production", "test"])).min(1).default(["production"]),
  enabled: z.boolean().default(true),
});

export const PageSeo = z.object({
  page: PageId,
  /** The page's own title (the template is applied to it); absent: the page's name. */
  title: z.string().max(120).optional(),
  description: z.string().max(320).optional(),
  keywords: z.array(z.string().max(60)).max(30).default([]),
  /** The picture a link to this page shows when shared (an absolute address or a path in the app). */
  image: z.string().max(2000).optional(),
  /** The address search engines should treat as this page's own, when it is not the page itself. */
  canonical: z.string().max(2000).optional(),
  /** false keeps a public page out of search; a page behind sign-in is never indexed. */
  index: z.boolean().optional(),
  /**
   * A page with a record in its address (`/jobs/[id]`): the record's own fields its title,
   * description and shared picture are read from. Absent: its record type's name-like field
   * for the title. Read only on a public page, as a signed-out visitor reads the record.
   */
  recordTitle: z.string().max(80).optional(),
  recordDescription: z.string().max(80).optional(),
  recordImage: z.string().max(80).optional(),
  /** What the page is, for search engines' structured data (schema.org type). */
  schemaType: z.enum(["WebPage", "AboutPage", "ContactPage", "FAQPage", "CollectionPage", "ItemPage",
    "Product", "Article", "JobPosting", "Event", "Organization", "LocalBusiness"]).optional(),
});

export const Seo = z.object({
  /** Every page's title in this shape; `%s` is the page's title (default "%s · <application name>"). */
  titleTemplate: z.string().max(120).optional(),
  /** What the application is, when a page says nothing of its own. */
  description: z.string().max(320).optional(),
  keywords: z.array(z.string().max(60)).max(30).default([]),
  /** The picture a shared link shows when its page has none. */
  image: z.string().max(2000).optional(),
  /** The browser tab's icon; absent: the application's own icon (from its logo). */
  favicon: z.string().max(2000).optional(),
  /** The address the live app is reached at, for canonical links and the sitemap; absent: its main address. */
  siteUrl: z.string().max(300).optional(),
  /** false keeps the whole live app out of search. The test version is never indexed. */
  index: z.boolean().default(true),
  /** Site-ownership proofs search engines give (Google Search Console, Bing, Yandex, …). */
  verification: z.object({
    google: z.string().max(200).optional(),
    bing: z.string().max(200).optional(),
    yandex: z.string().max(200).optional(),
    other: z.array(z.object({ name: z.string().min(1).max(100), content: z.string().max(500) })).max(20).default([]),
  }).default({}),
  headTags: z.array(SeoHeadTag).max(30).default([]),
  pages: z.array(PageSeo).default([]),
});

/**
 * A FEATURE SKILL THIS APPLICATION TOOK IN. A feature skill is a package the
 * organisation keeps in its library (an approval chain, a booking calendar
 * with slots, a paywall): a Blueprint fragment with parameters, its guidance
 * and the statements that prove it. The package itself is platform data, not
 * the application's; what is kept here is which package, at which version,
 * with which answers, and which artifacts it added or reused. That is enough
 * to say what an app is made of, and it is versioned with everything else, so
 * undoing the change that applied a skill also takes this row away. A newer
 * version of the package never changes an app that recorded an older one.
 */
export const AppliedSkill = z.object({
  /** The package's slug in the organisation's library. */
  skill: z.string().regex(/^[a-z0-9][a-z0-9-]{1,62}$/),
  name: z.string().max(128).default(""),
  /** The version applied (semver), pinned. */
  version: z.string().regex(/^\d+\.\d+\.\d+$/),
  /** The parameters as they were answered. */
  params: z.record(z.string(), z.union([z.string(), z.number(), z.boolean()])).default({}),
  appliedAt: z.string(),
  by: z.string().max(200).default(""),
  /** Artifacts the skill created in this application. */
  added: z.array(AnyArtifactId).default([]),
  /** Artifacts the application already had that a parameter bound the skill to. */
  reused: z.array(AnyArtifactId).default([]),
});

export const Blueprint = z.object({
  schemaVersion: z.literal(BLUEPRINT_SCHEMA_VERSION),
  /** Bumped on every accepted change (§91). Indexes into changeHistory. */
  version: z.number().int().min(1).default(1),
  state: ApplicationState.default("DISCOVERY"),

  application: ApplicationMeta,
  product: Product.default({}),
  domainReference: DomainReference.default({}),

  roles: z.array(Role).default([]),
  permissions: z.array(Permission).default([]),
  modules: z.array(Module).default([]),
  pages: z.array(PageContract).default([]),
  navigation: Navigation.default({}),
  components: z.array(ComponentDef).default([]),
  widgets: z.array(Widget).default([]),

  data: DataModel.default({}),
  workflows: z.array(Workflow).default([]),
  /** The paths people take through the application (`AppFlow`). */
  flows: z.array(AppFlow).default([]),
  businessRules: z.array(BusinessRule).default([]),
  apis: z.array(ApiEndpoint).default([]),
  integrations: z.array(Integration).default([]),
  /** Whether it takes money, how, through which of the organisation's gateways. */
  payments: Payments.default({}),
  security: Security.default({}),
  /** How the application's emails look, per kind of email (see `Emails`). */
  emails: Emails.optional(),
  /** How it appears in search and when a link to it is shared (see `Seo`). */
  seo: Seo.optional(),
  /**
   * THE APPLICATION ON A PHONE. `installable`: it offers itself for the home
   * screen (a manifest, icons, a service worker that keeps the shell — never
   * the data — so it opens offline). `display` and `orientation` are the
   * manifest's. `push`: notifications reach a person's subscribed devices,
   * signed with the application's own keys; a `send_notification` step
   * names `push` among its `channels` to use it. `store`: a wrapper for the
   * app stores, set only by the owner, with the bundle id the stores know.
   * Decided by the product analysis from the requirements: who uses it,
   * where, and whether being told matters when the app is closed.
   */
  mobile: z
    .object({
      installable: z.boolean().default(true),
      display: z.enum(["standalone", "fullscreen", "minimal-ui", "browser"]).default("standalone"),
      orientation: z.enum(["any", "portrait", "landscape"]).default("any"),
      push: z.boolean().default(false),
      store: z
        .object({
          enabled: z.boolean().default(false),
          bundleId: z.string().regex(/^[a-zA-Z][a-zA-Z0-9]*(\.[a-zA-Z][a-zA-Z0-9]*)+$/).optional(),
        })
        .default({}),
      /**
       * A NATIVE APP BESIDE THE WEB ONE. `enabled`: every page is also written
       * as a React Native screen (`nativeCode`) in an Expo project that reads
       * and writes through this application's own API — the same data, the
       * same workflows, the same rules. Opt-in, because it is a second page
       * writer's cost; it needs password sign-in (the phone signs in with the
       * session cookie), and its bundle id is `store.bundleId`.
       */
      native: z
        .object({
          enabled: z.boolean().default(false),
        })
        .default({}),
      /**
       * WHERE PEOPLE USE THE APP, as the person chose it when Smith asked.
       * `web`: a website that also works on phones. `web_native`: the website
       * and a native iPhone/Android app. `web_pwa`: the website, installable
       * from the browser. `native_only`: only the phone app (the web app is
       * its backend and writes no pages). `pwa_only`: a phone-first website,
       * installed from the browser. Absent for an app made before the choice
       * existed, which is read as `native.enabled` says.
       */
      surface: z.enum(["web", "web_native", "web_pwa", "native_only", "pwa_only"]).optional(),
      nativeRoles: z.array(z.string()).describe("The roles that get the phone app, when the person chose a plan role by role (a driver gets phone screens, the administrator stays on the website). A page only those roles may open is drawn as a phone screen; a page only other roles may open is not. Absent or empty: every page is drawn, as before.").optional(),
      mapFirstRoles: z.array(z.string()).describe("The roles whose phone app is map-first (they share a position as they move, navigate, or take jobs as they arrive): the home page of each has `phone.experience: \"map_first\"` and covers the pages that are states of the job. Absent or empty: every page is its own screen.").optional(),
    })
    .default({}),

  /** §41–§45 — designs the user connected. Empty for a prompt-only app,
   *  which is also what tells the orchestrator there is no Figma work to do. */
  designSources: z.array(DesignSource).default([]),
  designSystem: DesignSystem.default({}),
  uiRegistry: UiRegistry.default({}),
  /** §34 — one per distinct page pattern the app uses. Authored by A2UI. */
  patternTemplates: z.array(PatternTemplate).default([]),
  /** §34 — pages authored individually. Takes precedence over the
   *  pattern template when both exist for a page. */
  pageLayouts: z.array(PageLayout).default([]),
  /** §34 — the whole app sketched once: per-page skeletons and the
   *  conventions every page inherits. Authored by A2UI before any page is. */
  composition: Composition.default({}),
  /** §34 — this application's own component kit, composed by every page
   *  (see `ComponentKit`). Written after the direction and before any page. */
  componentKit: ComponentKit.default({}),
  /** §34 — pages written as React against the library and the typed SDK.
   *  Takes precedence over the page's `pageLayouts` tree when both exist. */
  pageCode: z.array(PageCode).default([]),
  /** One native screen per page, when `mobile.native.enabled` (see `NativeCode`). */
  nativeCode: z.array(NativeCode).default([]),
  /** A design held as the specification, converted to React (see `DrawnView`). */
  drawnViews: z.array(DrawnView).default([]),
  /** Phone and desktop drawings of one screen (see `DrawnPair`). */
  drawnPairs: z.array(DrawnPair).default([]),
  /** The frame files this application owns (see `FrameCode`). */
  frameCode: z.array(FrameCode).default([]),
  /** Zones and what happens at them, when the app reacts to places (see `Geofencing`). */
  geofencing: Geofencing.optional(),

  requirements: z.array(Requirement).default([]),
  completeness: Completeness.default({}),
  decisions: z.array(Decision).default([]),
  /** §25/§95 — what the user was shown at each gate, and what they answered. */
  approvals: z.array(Approval).default([]),
  tests: z.array(Test).default([]),

  runtime: Runtime.default({}),
  database: Database.default({}),
  deployment: Deployment.default({}),
  dependencies: z.array(z.string()).default([]),

  codeMap: z.array(CodeMapEntry).default([]),
  /** Feature skills taken in from the organisation's library (see `AppliedSkill`). */
  appliedSkills: z.array(AppliedSkill).default([]),
  changeHistory: z.array(ChangeRecord).default([]),
});

export type Blueprint = z.infer<typeof Blueprint>;
export type AppliedSkill = z.infer<typeof AppliedSkill>;
export type PageContract = z.infer<typeof PageContract>;
export type UiDesigner = z.infer<typeof UiDesigner>;
export type Requirement = z.infer<typeof Requirement>;
export type Decision = z.infer<typeof Decision>;
export type Entity = z.infer<typeof Entity>;
export type Workflow = z.infer<typeof Workflow>;
export type Widget = z.infer<typeof Widget>;
export type DataSource = z.infer<typeof DataSource>;
export type QuerySource = z.infer<typeof QuerySource>;
export type ChartSpec = z.infer<typeof ChartSpec>;
export type PatternTemplate = z.infer<typeof PatternTemplate>;
export type PageLayout = z.infer<typeof PageLayout>;
export type ClientStateValue = z.infer<typeof ClientStateValue>;
export type ClientAction = z.infer<typeof ClientAction>;
export type ClientActions = z.infer<typeof ClientActions>;
export type SectionSketch = z.infer<typeof SectionSketch>;
export type PageSketch = z.infer<typeof PageSketch>;
export type Composition = z.infer<typeof Composition>;
