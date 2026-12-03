"""Curated selection for `import_more.py`: which skills to take from which repositories.

Data only. Each repo is pinned at the commit that was its default-branch HEAD when the selection
was made, with the star count read from GitHub the same day (stars are the ranking proxy; GitHub
has no per-skill stars). Each pick is `path | category | tags | summary` (summary: plain words,
what it does for the person using it).

Re-selecting: run `import_more.py --discover` to re-read HEAD commits, stars and licences, then
update the pins below by hand. Nothing here is fetched at import time without its pinned ref.
"""

STARS_CHECKED = "2026-12-04"

# repo -> (stars, commit sha, picks)
REPOS: dict[str, tuple[int, str, str]] = {}


def _repo(name: str, stars: int, ref: str, picks: str) -> None:
    REPOS[name] = (stars, ref, picks)


_repo("obra/superpowers", 332212, "22f0b463e7a5e579904dd6211a520321035526f7", """
""")

_repo("anthropics/skills", 204014, "6e83444ffacecd38b93d1be8381967de84a427f6", """
skills/doc-coauthoring | documents | documentation,specs,proposals,writing | A step-by-step workflow for writing docs, proposals and specs together: gather context, draft by section, test on a fresh reader.
""")

_repo("addyosmani/agent-skills", 122420, "57d90c8b288b6d87787e6451f24af6e095ef4488", """
skills/accessibility-engineering | frontend | accessibility,wcag,audit,remediation | Audits a page or component for WCAG 2.2 AA problems and fixes the violations found.
skills/ci-cd-and-automation | engineering | ci-cd,pipelines,deployment,quality-gates | Setting up build, test and deployment pipelines with quality gates and safe rollout strategies.
skills/code-simplification | engineering | refactoring,readability,maintainability,cleanup | Makes working code easier to read and maintain without changing what it does.
skills/deprecation-and-migration | engineering | migration,deprecation,legacy,rollout | Removing old systems or APIs and moving users and data to the replacement safely, including schema changes.
skills/frontend-ui-engineering | frontend | ui,components,accessibility,responsive | Building production-quality, accessible, responsive interfaces: components, layouts and state.
skills/idea-refine | product | ideas,validation,strategy,thinking | Sharpens a vague idea into an actionable concept by exploring options and stress-testing assumptions.
skills/observability-and-instrumentation | engineering | logging,metrics,tracing,monitoring | Adds logging, metrics, tracing and alerts so production behaviour can be seen and diagnosed.
skills/performance-optimization | quality | performance,web-vitals,profiling,optimization | Finds and fixes slowness across frontend, backend and database, measuring before and after.
skills/planning-and-task-breakdown | product | planning,tasks,estimation,scope | Breaks a spec into ordered, implementable tasks with clear scope and dependencies.
skills/security-and-hardening | security | security,owasp,authentication,input-validation | Hardens code against common vulnerabilities: user input, authentication, data storage and integrations.
skills/shipping-and-launch | engineering | launch,deployment,checklist,monitoring | A pre-launch checklist and rollout plan covering monitoring, rollback and what must be in place before going live.
skills/spec-driven-development | product | specs,requirements,planning,prd | Write the spec before the code: objectives, scope, acceptance criteria and open questions.
""")

_repo("emilkowalski/skills", 62484, "f2a50de0df80919bea4a498af1c7d2b38bce5ebf", """
skills/animate | design | animation,motion,easing,ux | Builds an animation by deciding in order whether it should move, why, with what properties, curve and duration.
skills/animate-expo | frontend | react-native,expo,reanimated,gestures | Animations in React Native and Expo: which thread, spring or timing, gesture handoff and haptics.
skills/animation-performance | frontend | animation,performance,css,frame-rate | Keeps web animations smooth by using composite-only properties and finding the cause of dropped frames.
skills/apple-design | design | apple,gestures,springs,typography | Apple-style interface design for the web: fluid springs, interruptible gestures, depth and careful type.
skills/choreograph | design | animation,sequencing,motion,polish | Coordinates several animating elements so the group reads as one intentional motion.
skills/emil-design-eng | design | ui-polish,components,details,interaction | Design-engineering habits for the invisible details that make interface components feel great.
skills/fix-layout-shift | frontend | layout-shift,cls,performance,fonts | Finds and fixes content that jumps as fonts, images and data load, and buttons that move before a click.
skills/gestures | frontend | gestures,drag,swipe,sheets | Drag, swipe and sheet interactions that follow the finger one-to-one and can be interrupted.
skills/mobile-native | frontend | mobile,pwa,css,touch | CSS and meta-tag fixes that make a web app feel installed on a phone: tap flashes, 100vh, zoom, safe areas.
skills/pick-ui-library | frontend | libraries,components,tooling,selection | Picks the right library for a frontend need from a curated list: primitives, toasts, drawers, charts and more.
skills/review-animations | quality | animation,review,motion,polish | Reviews motion code against a high craft bar, flagging problems rather than approving by default.
""")

_repo("pbakaus/impeccable", 121513, "6b1eed9ab0ee4ae3b7257ed11024c70f91d5c607", """
plugin/skills/impeccable | design | frontend,design,critique,polish | Designs, critiques and polishes websites, landing pages, dashboards and app screens with a high visual bar.
""")

_repo("Leonxlnx/taste-skill", 125167, "952435f63acece7d2fcb4b4d3c1786c1c43603e0", """
skills/taste-skill | design | frontend,design,websites,copy | An anti-generic frontend skill for professional company sites: plain copy, one system, one section per screen.
""")

_repo("cathrynlavery/diagram-design", 78530, "8a6398c954b61fd98e0a7cfbd4f384ec10e1b7d6", """
skills/diagram-design | documents | diagrams,architecture,flowcharts,svg | Makes clean, branded diagrams as HTML and SVG: architecture, flowcharts, sequences, timelines and more.
""")

_repo("coreyhaines31/marketingskills", 64201, "68882ca594fc09dccb6385118df4b06ded66a26e", """
skills/ad-creative | marketing | ads,creative,headlines,testing | Writes and judges ad creative: headlines, descriptions and angles, and which to run or kill.
skills/ads | marketing | paid-ads,google-ads,meta,linkedin | Plans, runs and fixes paid ads on Google, Meta and LinkedIn, including what is and is not working.
skills/aso | marketing | app-store,aso,keywords,screenshots | Audits and improves an App Store or Google Play listing: title, keywords, screenshots and ratings.
skills/attribution | marketing | attribution,channels,revenue,measurement | Works out which marketing channels really drive revenue and which numbers can be trusted.
skills/competitor-profiling | research | competitors,research,pricing,positioning | Researches competitors into dated profiles: what they charge, claim and are doing.
skills/competitors | seo | comparison-pages,alternatives,vs-pages,seo | Creates and audits "X vs Y" and "alternatives to X" pages that rank and convert.
skills/conversion-tracking | marketing | tracking,conversions,ga4,ad-platforms | Sets up, audits and fixes conversion tracking to Google Ads, Meta, GA4, LinkedIn and TikTok.
skills/lead-magnets | marketing | lead-magnets,email-capture,content,conversion | Plans or improves what you give away for an email address and how much to ask for in return.
skills/link-building | seo | backlinks,outreach,authority,seo | Earns backlinks that lift rankings and AI citations, and decides which links are worth chasing.
skills/marketing-ideas | marketing | ideas,growth,tactics,saas | A bank of marketing and growth tactics for software products, to pick from when stuck.
skills/paywalls | product | paywall,upgrade,monetization,in-app | Creates or improves in-app paywalls and upgrade moments, and when to ask free users to pay.
skills/popups | marketing | popups,modals,banners,conversion | Designs popups, slide-ins and banners that convert without annoying visitors.
skills/product-marketing | marketing | positioning,messaging,context,icp | Builds the product marketing context document that other marketing work can build on.
skills/referrals | marketing | referrals,affiliates,word-of-mouth,rewards | Designs referral and affiliate programs: what to reward, how much to pay and where to promote.
skills/social | marketing | social-media,linkedin,x,content | Plans organic social content for LinkedIn, X, Instagram, TikTok and Facebook.
""")

_repo("K-Dense-AI/scientific-agent-skills", 59455, "4c84072e38c381581b8217a314211d24cc20a4d3", """
skills/matplotlib | data | matplotlib,plots,python,visualization | Creates and customises plots with Matplotlib for fine-grained control over charts.
skills/seaborn | data | seaborn,statistics,python,visualization | Statistical charts with Seaborn and pandas: distributions, relationships and comparisons.
skills/polars | data | polars,dataframes,etl,python | Fast DataFrame work in Polars for data cleaning, analysis and moving from pandas.
skills/scikit-learn | data | machine-learning,scikit-learn,python,modeling | Supervised and unsupervised machine learning in Python with scikit-learn.
skills/statsmodels | data | statistics,regression,python,modeling | Fits and checks statistical models in Python: regression, GLMs and mixed models.
skills/scientific-visualization | data | charts,figures,accessibility,publication | Makes truthful, accessible, publication-ready figures and checks them for problems.
skills/scientific-critical-thinking | research | evidence,critical-thinking,claims,methods | Judges the quality of claims and evidence: study design, bias, and whether conclusions follow.
skills/statistical-power | data | sample-size,power,experiments,statistics | Works out the sample size and statistical power needed to plan a study or test.
""")

_repo("wshobson/agents", 43192, "e66c24f24d475dff3d34cc3042038b4003ced44e", """
plugins/accessibility-compliance/skills/screen-reader-testing | quality | accessibility,screen-readers,testing,voiceover | Tests web apps with screen readers such as VoiceOver, NVDA and JAWS and fixes what they reveal.
plugins/api-scaffolding/skills/fastapi-templates | engineering | fastapi,python,api,async | Production-ready FastAPI project structure with async patterns, dependency injection and error handling.
plugins/brand-landingpage/skills/brand-landingpage | design | landing-page,branding,typography,color | Designs a brand-first landing page after an interview about colours, type and tone.
plugins/cicd-automation/skills/deployment-pipeline-design | engineering | ci-cd,deployment,pipelines,approvals | Designs multi-stage CI/CD pipelines with approval gates, security checks and rollout order.
plugins/cicd-automation/skills/secrets-management | security | secrets,ci-cd,vault,credentials | Keeps secrets out of code and pipelines with vaults, rotation and least-privilege access.
plugins/developer-essentials/skills/error-handling-patterns | engineering | errors,exceptions,resilience,validation | Error handling across languages: exceptions, result types, retries and graceful failure.
plugins/framework-migration/skills/database-migration | engineering | database,migrations,zero-downtime,orm | Runs database migrations across ORMs and platforms with zero-downtime and rollback plans.
plugins/frontend-mobile-development/skills/react-native-architecture | frontend | react-native,expo,navigation,offline | Production React Native architecture with Expo, navigation, native modules and offline sync.
plugins/javascript-typescript/skills/javascript-testing-patterns | quality | jest,vitest,testing-library,mocking | Testing strategy for JavaScript with Jest, Vitest and Testing Library: unit, integration and mocks.
plugins/javascript-typescript/skills/typescript-advanced-types | frontend | typescript,generics,types,patterns | Advanced TypeScript types: generics, conditional and mapped types, and type-safe patterns.
plugins/javascript-typescript/skills/nodejs-backend-patterns | engineering | nodejs,express,fastify,backend | Production Node.js services with Express or Fastify: middleware, auth, errors and structure.
plugins/llm-application-dev/skills/prompt-engineering-patterns | engineering | prompts,llm,evaluation,templates | Writing and tuning prompts for LLM features: structure, examples, evaluation and iteration.
plugins/llm-application-dev/skills/rag-implementation | engineering | rag,embeddings,vector-search,llm | Builds retrieval-augmented generation: chunking, embeddings, vector stores and retrieval quality.
plugins/ui-design/skills/mobile-ios-design | design | ios,swiftui,hig,mobile | iOS Human Interface Guidelines and SwiftUI patterns for native-feeling iPhone apps.
""")

_repo("github/awesome-copilot", 41814, "248b8a4c2574212218cf6b219c9d8c6eca1eefca", """
skills/landing-page-conversion-audit | marketing | landing-page,cro,audit,conversion | Audits a landing, sales or checkout page for conversion leaks and ranks the fixes.
skills/prd | product | prd,requirements,specs,planning | Writes clear Product Requirements Documents for software features.
skills/premium-frontend-ui | design | frontend,ui,motion,polish | A guide to building immersive, high-performance interfaces with careful motion and visual detail.
skills/supabase-rls-policies | security | supabase,rls,postgres,authorization | Writes, reviews and tests Supabase Row Level Security policies so users only reach their own data.
skills/create-technical-spike | engineering | spike,research,decisions,time-boxing | Creates time-boxed technical spike documents to answer an open question before committing to a design.
skills/documentation-writer | documents | documentation,diataxis,technical-writing,docs | Technical writing using the Diataxis model: tutorials, how-to guides, reference and explanation.
skills/multi-stage-dockerfile | engineering | docker,containers,build,optimization | Optimised multi-stage Dockerfiles for any language: smaller images and faster builds.
skills/server-side-conversion-tracking | marketing | tracking,conversions,server-side,analytics | Sets up server-side conversion tracking so purchases are reported accurately despite blockers.
skills/gtm-product-led-growth | marketing | plg,self-serve,growth,expansion | Builds self-serve acquisition and expansion motions and decides when product-led growth fits.
skills/gtm-positioning-strategy | marketing | positioning,messaging,differentiation,strategy | Finds and owns a defensible market position when messaging sounds like everyone else.
skills/gsap-framer-scroll-animation | frontend | scroll,gsap,framer-motion,animation | Builds scroll-driven animation and effects with GSAP and Framer Motion.
skills/github-actions-hardening | security | github-actions,ci,supply-chain,hardening | Reviews GitHub Actions workflows for security weaknesses and hardens them.
skills/gdpr-compliant | security | gdpr,privacy,consent,compliance | Applies GDPR-compliant engineering practices across a codebase: consent, data rights and retention.
""")

_repo("AgriciDaniel/claude-seo", 34474, "b209a0976b2bf5b1363c537c2505a53c2680316f", """
skills/seo-technical | seo | technical-seo,crawlability,core-web-vitals,rendering | Audits crawlability, indexability, security, mobile, Core Web Vitals and rendering.
skills/seo-content | seo | content,eeat,readability,quality | Evaluates page content for usefulness, E-E-A-T, readability and thin-content risk.
skills/seo-hreflang | seo | hreflang,international,multilingual,seo | Audits, validates and generates hreflang tags for multi-language and multi-region sites.
skills/seo-images | seo | images,alt-text,performance,formats | Checks image alt text, size, format, responsive images and lazy loading for SEO and speed.
skills/seo-local | seo | local-seo,google-business-profile,citations,reviews | Audits local SEO: Google Business Profile, NAP consistency, citations, reviews and location pages.
skills/seo-cluster | seo | keywords,clusters,topic-hubs,internal-linking | Groups keywords by search-result overlap and designs hub-and-spoke content with internal links.
skills/seo-content-brief | seo | content-brief,keywords,outline,competitors | Produces competitive SEO content briefs with section word counts and keyword placement.
""")

_repo("davila7/claude-code-templates", 34763, "592c28d43df53b9878db5243b85b35f5dce44b82", """
cli-tool/components/skills/web-development/astro | frontend | astro,static-sites,islands,content | Builds content-focused sites with Astro: zero JavaScript by default and islands architecture.
cli-tool/components/skills/web-development/progressive-web-app | frontend | pwa,offline,service-worker,installable | Builds installable Progressive Web Apps with offline support and caching strategies.
cli-tool/components/skills/web-development/shadcn | frontend | shadcn,react,components,tailwind | Adds and manages shadcn/ui components and projects correctly.
cli-tool/components/skills/web-development/tanstack-query-expert | frontend | tanstack-query,react-query,caching,data-fetching | Server-state management with TanStack Query: fetching, caching, mutations and invalidation.
cli-tool/components/skills/web-development/zod-validation-expert | frontend | zod,validation,typescript,schemas | Zod schema validation in TypeScript: parsing, custom errors and type inference.
cli-tool/components/skills/web-development/web-performance-optimization | quality | performance,core-web-vitals,loading,bundles | Speeds up websites and web apps: loading time, Core Web Vitals and bundle size.
cli-tool/components/skills/creative-design/c4-architecture | documents | c4,architecture,mermaid,diagrams | Writes architecture documentation with C4-model Mermaid diagrams.
cli-tool/components/skills/creative-design/mermaid-diagrams | documents | mermaid,diagrams,uml,flowcharts | Creates software diagrams in Mermaid: flowcharts, sequences, class and entity diagrams.
cli-tool/components/skills/creative-design/claude-d3js-skill | data | d3,visualization,charts,svg | Builds interactive data visualisations with d3.js.
cli-tool/components/skills/creative-design/mobile-design | design | mobile,ios,android,touch | Mobile-first design thinking for iOS and Android: touch targets, navigation and platform conventions.
""")

_repo("zarazhangrui/frontend-slides", 33660, "9906a34d640d2111f724544cbc50f7f130569ae1", """
plugins/frontend-slides/skills/frontend-slides | documents | slides,presentations,html,animation | Creates animation-rich HTML presentations from scratch or from an existing slide deck.
""")

_repo("alirezarezvani/claude-skills", 30879, "40b19f35dbeb989f87fae219f700cbc7af635a61", """
marketing-skill/skills/business-name-fit | marketing | naming,branding,trademark,international | Names a company or product and checks the name works across languages and markets.
marketing-skill/skills/webinar-marketing | marketing | webinars,events,registration,promotion | Plans, promotes and fixes a webinar: registrations, show-up rate and follow-up.
marketing-skill/skills/campaign-analytics | data | campaigns,roas,attribution,reporting | Analyses campaign performance from your numbers: ROAS, CPA, ROI and attribution.
engineering/skills/feature-flags-architect | engineering | feature-flags,rollouts,kill-switch,experiments | Adds, rolls out and retires feature flags and kill switches safely.
engineering/skills/i18n-localization | engineering | i18n,localization,translation,ui-text | Adds UI text and new languages properly: string extraction, translation files and locale checks.
engineering/skills/mobile-release | engineering | mobile,app-store,google-play,release | Ships an iOS or Android update through the App Store or Google Play with a clean checklist.
engineering/skills/runbook-generator | engineering | runbooks,operations,incident-response,deploy | Writes runbooks for deploys, incident response, maintenance and rollback.
engineering-team/skills/email-template-builder | engineering | email,templates,react-email,transactional | Builds transactional email templates that render well, with a sending provider in mind.
product-team/skills/design-qa | quality | design-qa,ui-review,handoff,polish | Checks a finished UI screen against the design before it is called done or shipped.
product-team/skills/roadmap-communicator | product | roadmap,release-notes,changelog,stakeholders | Writes roadmap narratives, release notes and stakeholder updates.
product-team/skills/ux-researcher-designer | design | ux-research,personas,journey-maps,usability | UX research basics: personas, journey maps, usability tests and synthesis.
""")

_repo("phuryn/pm-skills", 28505, "9af7bfd0bc47fdad43c2eaa7a43cd13918e7aaef", """
pm-execution/skills/create-prd | product | prd,requirements,planning,jtbd | Creates a lean product requirements document with objective, segments, value propositions and release plan.
pm-execution/skills/user-stories | product | user-stories,acceptance-criteria,backlog,invest | Writes user stories with acceptance criteria using the 3 C's and INVEST checks.
pm-execution/skills/pre-mortem | product | risk,pre-mortem,launch,planning | Runs a pre-mortem on a plan: sorts real risks from overblown worries and the unspoken ones.
pm-execution/skills/prioritization-frameworks | product | prioritization,rice,kano,moscow | A guide to nine prioritisation methods with formulas and when to use each.
pm-execution/skills/release-notes | content | release-notes,changelog,communication,updates | Turns tickets or PRDs into clear, user-facing release notes grouped by type.
pm-execution/skills/test-scenarios | quality | test-cases,qa,user-stories,scenarios | Turns user stories into test scenarios with starting conditions, steps and expected results.
pm-market-research/skills/user-personas | research | personas,research,jtbd,segments | Builds user personas from research data, including jobs, pains, gains and surprises.
pm-market-research/skills/customer-journey-map | research | journey-map,ux,pain-points,onboarding | Maps the customer journey with stages, touchpoints, emotions and opportunities.
pm-market-research/skills/survey-design | research | surveys,nps,questionnaires,research | Designs or reviews a survey: start from the decision, ask about facts, pilot it, report honestly.
pm-marketing-growth/skills/north-star-metric | data | north-star,metrics,kpis,growth | Defines a North Star metric and supporting input metrics, checked against seven criteria.
pm-product-strategy/skills/value-proposition | marketing | value-proposition,jtbd,messaging,customers | Designs a value proposition: who, why, what before, how, what after and alternatives.
pm-product-strategy/skills/product-strategy | product | strategy,vision,positioning,defensibility | Builds a nine-section product strategy covering vision, segments, trade-offs, metrics and defensibility.
pm-product-strategy/skills/monetization-strategy | product | monetization,pricing,revenue,experiments | Brainstorms monetisation models with audience fit, risks and quick validation experiments.
pm-product-discovery/skills/opportunity-solution-tree | product | discovery,opportunities,experiments,outcomes | Maps an outcome to opportunities, solutions and experiments with an Opportunity Solution Tree.
pm-product-discovery/skills/interview-script | research | interviews,jtbd,mom-test,discovery | Writes a customer interview script that avoids leading questions and asks about past behaviour.
pm-product-discovery/skills/metrics-dashboard | data | dashboards,kpis,metrics,alerts | Designs a product metrics dashboard: key metrics, data sources, chart types and alert thresholds.
pm-data-analytics/skills/ab-test-analysis | data | ab-testing,significance,experiments,statistics | Reads A/B test results: significance, sample size, confidence intervals and a ship, extend or stop call.
pm-data-analytics/skills/cohort-analysis | data | cohorts,retention,engagement,analytics | Analyses retention curves and feature adoption by cohort to see how users stick.
pm-data-analytics/skills/sql-queries | data | sql,queries,bigquery,postgres | Writes SQL from plain-language questions across dialects, reading the schema you give it.
pm-go-to-market/skills/ideal-customer-profile | marketing | icp,customers,segments,research | Defines the ideal customer profile from research data: behaviours, jobs and needs.
""")

_repo("google/skills", 25537, "070438eb823484675d5a01b82fe2f5f7c042dd2a", """
skills/cloud/firebase-basics | integrations | firebase,setup,projects,hosting | Gets started with Firebase: project setup, selecting projects and registering apps.
skills/identity/sign-in-with-google-web | integrations | google-sign-in,oauth,authentication,web | Adds and secures Sign In With Google on the web with Google Identity Services.
skills/analytics/google-analytics-data-api-basics | data | google-analytics,reporting,api,metrics | Pulls Google Analytics reports with the Analytics Data API.
skills/cloud/google-cloud-solution-n-tier-serverless-web-app | engineering | google-cloud,serverless,architecture,security | Designs secure serverless web apps on Google Cloud with security checklists and deployment guidance.
""")

_repo("Jeffallan/claude-skills", 12601, "91a7ed22e518ffa820e965029e3b9d601b92608f", """
plugin/skills/fastapi-expert | engineering | fastapi,python,pydantic,async | Builds high-performance async Python APIs with FastAPI and Pydantic v2.
plugin/skills/react-expert | frontend | react,hooks,components,typescript | React 18+ apps: components, hooks, state and Next.js App Router projects.
plugin/skills/nextjs-developer | frontend | nextjs,app-router,server-components,server-actions | Next.js 15+ apps with the App Router, server components and server actions.
plugin/skills/vue-expert | frontend | vue,composition-api,pinia,components | Vue 3 components with the Composition API, Pinia stores and server rendering.
plugin/skills/typescript-pro | frontend | typescript,types,generics,config | Advanced TypeScript: custom type guards, utility and branded types, and strict configuration.
plugin/skills/firebase-expert | integrations | firebase,firestore,auth,cloud-functions | Builds, secures and reviews Firebase apps: Firestore, Auth, rules and Cloud Functions.
plugin/skills/playwright-expert | quality | playwright,e2e,testing,flaky-tests | Writes and debugs end-to-end tests with Playwright and fixes flaky browser tests.
""")

_repo("huggingface/skills", 11470, "b76dfd959d2b2efdd4ccd385df702a962b659cf2", """
skills/transformers-js | engineering | transformers-js,machine-learning,javascript,browser | Runs machine-learning models directly in JavaScript, in the browser or Node, with Transformers.js.
""")

_repo("expo/skills", 4289, "1223b9b2e3e2081f6728369472601990515d9c58", """
plugins/expo/skills/expo-router | frontend | expo,expo-router,navigation,routing | Navigation for Expo Router: file-based routes, groups, dynamic routes and links.
plugins/expo/skills/expo-data-fetching | frontend | expo,data-fetching,react-query,caching | Data fetching in Expo apps: fetch, React Query, authenticated requests and caching.
plugins/expo/skills/expo-design-system | design | expo,design-system,tokens,theming | Creates or extends an Expo app's theme, design tokens and reusable component conventions.
plugins/expo/skills/eas-app-stores | engineering | eas,app-store,google-play,testflight | Builds and submits iOS and Android apps with EAS to TestFlight, the App Store and Google Play.
""")

_repo("supabase/agent-skills", 3184, "c9be0e931b7930f7d02126d04774d904c381e7d7", """
skills/supabase | integrations | supabase,auth,database,realtime | Working with Supabase: Database, Auth, Edge Functions, Realtime, Storage and cron.
skills/supabase-postgres-best-practices | engineering | postgres,performance,supabase,schema | Postgres best practices from Supabase to apply before writing or changing database code.
""")

_repo("stripe/ai", 2111, "8a8b80ffe79d150d1a577b6dfb358b917a3212cb", """
skills/stripe-best-practices | integrations | stripe,payments,integration,testing | Guides Stripe integration decisions: test environments, API choices and going live.
skills/stripe-implementation-planner | integrations | stripe,planning,architecture,billing | Plans which Stripe products to use and how to integrate them for a first setup or a big expansion.
""")

_repo("getsentry/skills", 1228, "a582c51ee29d0f35e6ac321340796f77d43da733", """
skills/security-review | security | security,code-review,vulnerabilities,audit | Reviews code for security vulnerabilities, with checklists for the common weaknesses.
skills/find-bugs | quality | bugs,code-review,security,quality | Finds bugs, security problems and quality issues in the changes on a branch.
skills/pr-writer | engineering | pull-requests,descriptions,review,git | Writes reviewer-friendly pull request titles and descriptions.
skills/django-perf-review | quality | django,performance,n-plus-one,orm | Reviews Django code for slow queries and N+1 problems.
""")

_repo("cloudflare/skills", 3592, "47dfc2ce969bf62acf8bc231198ade4bb02712e0", """
skills/workers-best-practices | engineering | cloudflare,workers,serverless,production | Best practices for writing and configuring production Cloudflare Workers.
skills/turnstile-spin | security | turnstile,captcha,bot-protection,forms | Adds Cloudflare Turnstile bot protection to an existing frontend and backend, including server-side checks.
""")

# --- repositories looked at and not used (why), written to the manifest as repo-level rows -----------------------
REPO_EXCLUSIONS: list[tuple[str, int, str]] = [
    ("sickn33/agentic-awesome-skills", 50793, "not used: a 10k-skill aggregator of copied third-party skills; their original authors and licences cannot be verified from this repository's single MIT licence"),
    ("VoltAgent/awesome-agent-skills", 37759, "not used directly: a list of links, no skills of its own; linked repositories were reviewed individually"),
    ("vercel-labs/agent-skills", 35415, "excluded: repository has no licence file (no licence granted)"),
    ("trailofbits/skills", 8632, "excluded: CC-BY-SA-4.0 (share-alike) is not an allowed licence; the content is also security-research oriented"),
    ("deanpeters/Product-Manager-Skills", 8238, "excluded: licence not recognised by GitHub (NOASSERTION)"),
    ("NeoLabHQ/context-engineering-kit", 1871, "excluded: GPL-3.0 is not an allowed licence"),
    ("angular/skills", 744, "excluded: no licence reported by GitHub"),
    ("microsoft/skills", 3308, "not used: Azure SDK-specific skills, too narrow for general app building"),
    ("morluto/rea", 488463, "excluded: reverse-engineering focus; star count is implausibly high for its age and was not trusted"),
    ("DietrichGebert/ponytail", 204269, "excluded: steers the assistant's persona and working style rather than giving craft guidance; star count not trusted"),
    ("mvanhorn/last30days-skill", 80187, "excluded: research tool that depends on bundled scripts and external accounts"),
    ("alchaincyf/huashu-design", 31602, "not used: skill sits at the repository root with no folder to pin"),
    ("nexu-io/open-design", 110879, "not used: templates tied to the project's own daemon and rendering pipeline"),
]
