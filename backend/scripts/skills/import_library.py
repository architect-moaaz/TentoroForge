#!/usr/bin/env python3
"""Re-runnable importer for the Forge skill library (backend/skills/library).

Fetches each pinned skill via `gh api`, verifies licence, enforces size/type rules, scans for
prompt-injection patterns, and writes skill.json / manifest.json / THIRD-PARTY-NOTICES.md.
Modes: (default) write library; --check verify on-disk library matches pinned sources byte-for-byte;
--dry-run show what would be excluded. Idempotent.
"""

# Entries to import: (repo, path, ref) plus catalogue metadata written by us.
SKILLS = [{'repo': 'anthropics/skills',
  'path': 'skills/frontend-design',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'category': 'design',
  'tags': ['ui', 'visual-design', 'typography', 'layout'],
  'summary': 'Guides distinctive visual direction for new interfaces: aesthetic choices, typography, and '
             'avoiding generic template looks.'},
 {'repo': 'anthropics/skills',
  'path': 'skills/theme-factory',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'category': 'design',
  'tags': ['themes', 'color', 'fonts', 'styling'],
  'summary': 'Ten ready-made colour and font themes, plus a method for building a custom theme for pages and '
             'documents.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/ui-design/skills/visual-design-foundations',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'design',
  'tags': ['color', 'typography', 'spacing', 'iconography'],
  'summary': 'Core visual design principles: type scales, colour systems, spacing, and iconography for '
             'consistent interfaces.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/ui-design/skills/design-system-patterns',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'design',
  'tags': ['design-system', 'tokens', 'theming', 'components'],
  'summary': 'Builds design systems with tokens, theming, and component architecture that scale across an '
             'app.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/ui-design/skills/interaction-design',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'design',
  'tags': ['motion', 'microinteractions', 'animation', 'ux'],
  'summary': 'Micro-interactions, transitions, and scroll animation patterns that make interfaces feel '
             'responsive.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/ui-design/skills/responsive-design',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'design',
  'tags': ['responsive', 'css', 'layout', 'mobile-first'],
  'summary': 'Responsive layouts with fluid sizing, breakpoints, and container queries for any screen size.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/ui-design/skills/web-component-design',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'frontend',
  'tags': ['components', 'react', 'css', 'accessibility'],
  'summary': 'Designing reusable web components with clear APIs, composition patterns, and accessible '
             'markup.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/frontend-mobile-development/skills/tailwind-design-system',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'frontend',
  'tags': ['tailwind', 'css', 'design-system', 'tokens'],
  'summary': 'Setting up a Tailwind CSS design system with tokens, variants, and reusable component styles.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/frontend-mobile-development/skills/nextjs-app-router-patterns',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'frontend',
  'tags': ['nextjs', 'react', 'routing', 'server-components'],
  'summary': 'Next.js App Router patterns: server components, data fetching, layouts, and caching.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/frontend-mobile-development/skills/react-state-management',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'frontend',
  'tags': ['react', 'state', 'redux', 'data-fetching'],
  'summary': 'Choosing and structuring client and server state in React apps.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/ui-design/skills/react-native-design',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'frontend',
  'tags': ['react-native', 'mobile', 'styling', 'navigation'],
  'summary': 'Styling, navigation, and animation patterns for React Native mobile apps.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/ui-design/skills/accessibility-compliance',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'frontend',
  'tags': ['accessibility', 'wcag', 'aria', 'mobile'],
  'summary': 'Making interfaces accessible: WCAG conformance, ARIA patterns, keyboard support, and mobile '
             'accessibility.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/accessibility-compliance/skills/wcag-audit-patterns',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'frontend',
  'tags': ['accessibility', 'wcag', 'audit', 'remediation'],
  'summary': 'Auditing a site against WCAG 2.2 and planning the fixes for the issues found.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/copywriting',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'content',
  'tags': ['copywriting', 'landing-page', 'headlines', 'messaging'],
  'summary': 'Writing clear, persuasive page and marketing copy using proven frameworks and a plain-English '
             'style.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/copy-editing',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'content',
  'tags': ['editing', 'copy', 'proofreading', 'clarity'],
  'summary': 'A structured pass for tightening existing copy: clarity, tone, consistency, and content '
             'refreshes.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/content-strategy',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'content',
  'tags': ['content', 'strategy', 'planning', 'blog'],
  'summary': 'Planning what content to create, for whom, and how to distribute it to support growth.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/avoid-ai-writing/skills/avoid-ai-writing',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'content',
  'tags': ['writing', 'editing', 'tone', 'style'],
  'summary': 'Spots and removes machine-sounding phrasing so written copy reads naturally.'},
 {'repo': 'anthropics/skills',
  'path': 'skills/internal-comms',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'category': 'content',
  'tags': ['communication', 'updates', 'newsletters', 'reports'],
  'summary': 'Templates for internal communications such as status reports, leadership updates, FAQs, and '
             'incident reports.'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/markdown-mermaid-writing',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'category': 'content',
  'tags': ['markdown', 'mermaid', 'diagrams', 'documentation'],
  'summary': 'Writing clear documentation in Markdown with Mermaid diagrams to explain systems and flows.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/marketing-psychology',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'marketing',
  'tags': ['psychology', 'persuasion', 'behavior', 'conversion'],
  'summary': 'Behavioural principles and mental models for making marketing and product pages more '
             'persuasive.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/cro',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'marketing',
  'tags': ['conversion', 'landing-page', 'forms', 'optimization'],
  'summary': 'Conversion rate optimization for pages and forms: finding friction and proposing improvements '
             'to test.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/pricing',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'marketing',
  'tags': ['pricing', 'packaging', 'tiers', 'monetization'],
  'summary': 'Designing pricing and packaging: models, tier structure, and how to test and present prices.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/launch',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'marketing',
  'tags': ['launch', 'release', 'announcement', 'go-to-market'],
  'summary': 'Planning a product or feature launch, including announcements, site QA, and release '
             'communication.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/emails',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'marketing',
  'tags': ['email', 'lifecycle', 'sequences', 'copy'],
  'summary': 'Writing lifecycle and marketing emails and sequences, with templates and copy guidelines.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/onboarding',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'marketing',
  'tags': ['onboarding', 'activation', 'retention', 'user-flow'],
  'summary': 'Designing onboarding that gets new users to first value quickly, with activation models and '
             'experiments.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/churn-prevention',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'marketing',
  'tags': ['churn', 'retention', 'cancel-flow', 'billing'],
  'summary': 'Reducing churn with cancel flows, save offers, and failed-payment recovery.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/signup',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'marketing',
  'tags': ['signup', 'registration', 'forms', 'conversion'],
  'summary': 'Improving signup and registration flows to cut drop-off and capture the right information.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/seo-audit',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'seo',
  'tags': ['seo', 'audit', 'technical-seo', 'on-page'],
  'summary': 'Auditing a site for technical and on-page SEO problems and prioritising the fixes.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/ai-seo',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'seo',
  'tags': ['ai-search', 'seo', 'citations', 'content'],
  'summary': 'Optimising content so AI assistants and answer engines can find, cite, and recommend it.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/programmatic-seo',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'seo',
  'tags': ['programmatic-seo', 'templates', 'scale', 'pages'],
  'summary': 'Generating many search-targeted pages from templates and data without producing thin content.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/schema',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'seo',
  'tags': ['structured-data', 'schema-org', 'json-ld', 'rich-results'],
  'summary': 'Adding schema.org structured data so pages qualify for rich results in search.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/site-architecture',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'seo',
  'tags': ['site-structure', 'navigation', 'urls', 'information-architecture'],
  'summary': 'Planning page hierarchy, navigation, and URL structure for a website.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/analytics',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'data',
  'tags': ['analytics', 'ga4', 'events', 'tracking'],
  'summary': 'Setting up product and web analytics: event design, GA4, and tag manager implementation.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/ab-testing',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'data',
  'tags': ['experiments', 'ab-testing', 'sample-size', 'statistics'],
  'summary': 'Designing A/B tests: hypotheses, sample sizes, and reading results correctly.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/business-analytics/skills/data-storytelling',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'data',
  'tags': ['storytelling', 'charts', 'narrative', 'reporting'],
  'summary': 'Turning data into a clear narrative with the right charts and framing for the audience.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/business-analytics/skills/kpi-dashboard-design',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'data',
  'tags': ['dashboard', 'kpi', 'metrics', 'visualization'],
  'summary': 'Designing KPI dashboards: choosing metrics, layout, and visuals people can act on.'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/exploratory-data-analysis',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'category': 'data',
  'tags': ['eda', 'data-analysis', 'profiling', 'statistics'],
  'summary': 'A methodical first look at a dataset: structure, quality, distributions, and relationships.'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/statistical-analysis',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'category': 'data',
  'tags': ['statistics', 'hypothesis-testing', 'regression', 'reporting'],
  'summary': 'Choosing and interpreting statistical tests, checking assumptions, and reporting results.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/security-scanning/skills/stride-analysis-patterns',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'security',
  'tags': ['threat-modeling', 'stride', 'risk', 'design'],
  'summary': 'Threat modeling an app with STRIDE: finding what can go wrong and where to add controls.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/developer-essentials/skills/auth-implementation-patterns',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'security',
  'tags': ['authentication', 'authorization', 'sessions', 'jwt'],
  'summary': 'Implementing sign-in, sessions, tokens, and permission checks safely.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/security-scanning/skills/security-requirement-extraction',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'security',
  'tags': ['requirements', 'threats', 'compliance', 'design'],
  'summary': 'Turning threats and compliance needs into concrete security requirements and tests.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/security-scanning/skills/threat-mitigation-mapping',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'security',
  'tags': ['mitigation', 'controls', 'threats', 'risk'],
  'summary': 'Mapping identified threats to security controls and tracking residual risk.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/hr-legal-compliance/skills/gdpr-data-handling',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'security',
  'tags': ['gdpr', 'privacy', 'consent', 'data-protection'],
  'summary': 'Handling personal data under GDPR: consent, data subject rights, retention, and breach '
             'response.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/payment-processing/skills/pci-compliance',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'security',
  'tags': ['pci', 'payments', 'compliance', 'card-data'],
  'summary': 'Meeting PCI DSS requirements when an app handles card payments.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/developer-essentials/skills/e2e-testing-patterns',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'quality',
  'tags': ['e2e', 'testing', 'playwright', 'cypress'],
  'summary': 'End-to-end testing patterns that keep browser tests reliable and fast.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/developer-essentials/skills/debugging-strategies',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'quality',
  'tags': ['debugging', 'troubleshooting', 'profiling', 'root-cause'],
  'summary': 'A systematic approach to finding and fixing bugs, with tools and techniques.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/developer-essentials/skills/code-review-excellence',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'quality',
  'tags': ['code-review', 'feedback', 'quality', 'collaboration'],
  'summary': 'Reviewing code effectively: what to check, how to give feedback, and review patterns.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/python-development/skills/python-testing-patterns',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'quality',
  'tags': ['python', 'pytest', 'testing', 'fixtures'],
  'summary': 'Writing Python tests with pytest: fixtures, mocking, and parametrised cases.'},
 {'repo': 'obra/superpowers',
  'path': 'skills/systematic-debugging',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'category': 'quality',
  'tags': ['debugging', 'root-cause', 'investigation', 'testing'],
  'summary': 'Find the root cause before fixing: a four-phase debugging method with supporting techniques.'},
 {'repo': 'obra/superpowers',
  'path': 'skills/test-driven-development',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'category': 'quality',
  'tags': ['tdd', 'testing', 'red-green-refactor', 'design'],
  'summary': 'Writing the failing test first, then the code, with guidance on good tests.'},
 {'repo': 'obra/superpowers',
  'path': 'skills/verification-before-completion',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'category': 'quality',
  'tags': ['verification', 'testing', 'done', 'checks'],
  'summary': 'Requiring evidence that work actually works before calling it finished.'},
 {'repo': 'obra/superpowers',
  'path': 'skills/receiving-code-review',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'category': 'quality',
  'tags': ['code-review', 'feedback', 'collaboration', 'quality'],
  'summary': 'Handling review feedback with technical rigour instead of reflexive agreement.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/startup-business-analyst/skills/market-sizing-analysis',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'product',
  'tags': ['market-size', 'tam', 'sam', 'som'],
  'summary': 'Estimating market size with top-down and bottom-up methods and credible data sources.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/startup-business-analyst/skills/competitive-landscape',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'product',
  'tags': ['competitors', 'positioning', 'strategy', 'market'],
  'summary': 'Mapping competitors and finding positioning gaps using market-forces analysis.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/startup-business-analyst/skills/startup-metrics-framework',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'product',
  'tags': ['metrics', 'saas', 'growth', 'kpis'],
  'summary': 'Choosing and reading the core metrics for a startup or SaaS business.'},
 {'repo': 'obra/superpowers',
  'path': 'skills/writing-plans',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'category': 'product',
  'tags': ['planning', 'specs', 'tasks', 'implementation'],
  'summary': 'Turning a spec into a detailed, ordered implementation plan before writing code.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/documentation-generation/skills/architecture-decision-records',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'documents',
  'tags': ['adr', 'decisions', 'architecture', 'documentation'],
  'summary': 'Recording architecture decisions with ADR templates, including deprecation and RFC formats.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/documentation-generation/skills/changelog-automation',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'documents',
  'tags': ['changelog', 'releases', 'semver', 'commits'],
  'summary': 'Keeping a clear changelog and release notes from commits and versions.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/incident-response/skills/postmortem-writing',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'documents',
  'tags': ['postmortem', 'incidents', 'blameless', 'reports'],
  'summary': 'Writing blameless postmortems that capture causes, impact, and follow-up actions.'},
 {'repo': 'anthropics/skills',
  'path': 'skills/mcp-builder',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'category': 'integrations',
  'tags': ['mcp', 'api', 'tools', 'integration'],
  'summary': 'Building an MCP server that gives AI assistants well-designed tools for an external service.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/payment-processing/skills/stripe-integration',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'integrations',
  'tags': ['stripe', 'payments', 'subscriptions', 'webhooks'],
  'summary': 'Integrating Stripe for checkout, subscriptions, and webhooks.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/payment-processing/skills/billing-automation',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'integrations',
  'tags': ['billing', 'invoicing', 'subscriptions', 'dunning'],
  'summary': 'Automating recurring billing, invoicing, proration, and failed-payment handling.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/backend-development/skills/api-design-principles',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'integrations',
  'tags': ['api', 'rest', 'graphql', 'design'],
  'summary': 'Designing REST and GraphQL APIs that are consistent, predictable, and easy to use.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/documentation-generation/skills/openapi-spec-generation',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'integrations',
  'tags': ['openapi', 'api-docs', 'swagger', 'specification'],
  'summary': 'Writing and maintaining OpenAPI specifications for an API.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/database-design/skills/postgresql-table-design',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'engineering',
  'tags': ['postgresql', 'schema', 'database', 'indexes'],
  'summary': 'Designing PostgreSQL tables: data types, constraints, indexes, and common pitfalls.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/developer-essentials/skills/sql-optimization-patterns',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'engineering',
  'tags': ['sql', 'performance', 'indexes', 'queries'],
  'summary': 'Speeding up slow SQL queries with indexing and query rewrite patterns.'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/backend-development/skills/architecture-patterns',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'category': 'engineering',
  'tags': ['architecture', 'clean-architecture', 'ddd', 'backend'],
  'summary': 'Backend architecture patterns such as clean architecture, hexagonal, and domain-driven '
             'design.'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/literature-review',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'category': 'research',
  'tags': ['literature', 'review', 'sources', 'synthesis'],
  'summary': 'Running a systematic literature search and synthesising what the sources say.'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/market-research-reports',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'category': 'research',
  'tags': ['market-research', 'reports', 'analysis', 'competitors'],
  'summary': 'Producing structured market research reports with sourced claims and consistent analysis.'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/customer-research',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'category': 'research',
  'tags': ['customer-research', 'interviews', 'surveys', 'personas'],
  'summary': 'Learning from customers through interviews, surveys, and existing sources of feedback.'}]

# Candidates considered and excluded by hand (reasons are recorded in manifest.json).
EXCLUDED = [{'repo': 'anthropics/skills',
  'path': 'skills/docx',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'excluded by policy: document generation depends on scripts/tools Forge lacks (SKILL.md/licence '
            'not relied on)'},
 {'repo': 'anthropics/skills',
  'path': 'skills/pdf',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'excluded by policy: PDF generation depends on scripts/tools Forge lacks'},
 {'repo': 'anthropics/skills',
  'path': 'skills/pptx',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'excluded by policy: slide generation depends on scripts/tools Forge lacks'},
 {'repo': 'anthropics/skills',
  'path': 'skills/xlsx',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'excluded by policy: spreadsheet generation depends on scripts/tools Forge lacks'},
 {'repo': 'anthropics/skills',
  'path': 'skills/brand-guidelines',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'not useful: Anthropic-specific brand colours and fonts'},
 {'repo': 'anthropics/skills',
  'path': 'skills/canvas-design',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'needs tooling: produces PNG/PDF artwork with scripts and fonts'},
 {'repo': 'anthropics/skills',
  'path': 'skills/algorithmic-art',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'needs scripts: p5.js generative art templates'},
 {'repo': 'anthropics/skills',
  'path': 'skills/web-artifacts-builder',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'needs scripts: bundling shell scripts for claude.ai artifacts'},
 {'repo': 'anthropics/skills',
  'path': 'skills/webapp-testing',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'needs scripts: Playwright helper scripts and browser automation'},
 {'repo': 'anthropics/skills',
  'path': 'skills/slack-gif-creator',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'needs scripts: GIF creation'},
 {'repo': 'anthropics/skills',
  'path': 'skills/skill-creator',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'not useful: authoring tool for Claude skills, depends on scripts'},
 {'repo': 'anthropics/skills',
  'path': 'skills/claude-api',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'not relevant: Claude API reference for developers, not business-app guidance'},
 {'repo': 'anthropics/skills',
  'path': 'skills/academy-guide',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'not relevant: Anthropic Academy guide'},
 {'repo': 'anthropics/skills',
  'path': 'skills/discernment-nudge',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'not relevant: meta behaviour nudge'},
 {'repo': 'anthropics/skills',
  'path': 'skills/doc-coauthoring',
  'ref': '6e83444ffacecd38b93d1be8381967de84a427f6',
  'reason': 'no licence: skill folder has no LICENSE and repo has no licence (NOASSERTION/none)'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/what-if-oracle',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'licence CC BY-NC-SA 4.0 (non-commercial)'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/matplotlib',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'front matter licence points to upstream library licence, skill licence ambiguous; '
            'script-centred'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/seaborn',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'front matter licence BSD-3-Clause refers to upstream library, ambiguous; script-centred'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/polars',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'front matter licence points to upstream library; script-centred'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/statsmodels',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'front matter licence BSD-3-Clause refers to upstream library, ambiguous; script-centred'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/scientific-visualization',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'needs scripts/matplotlib styles; publication-figure focus'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/scientific-writing',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'manuscript/journal focus, LaTeX assets; not business-app guidance'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/scientific-brainstorming',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'not selected: redundant with other research skills'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/scholar-evaluation',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'not selected: academic-paper evaluation focus'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/hypothesis-generation',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'not selected: lab-science focus'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/experimental-design',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'not selected: depends on Python scripts'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/statistical-power',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'not selected: depends on Python scripts'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/peer-review',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'not selected: academic peer-review focus'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/citation-management',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'not selected: BibTeX/academic focus'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/uncertainty-and-units',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'not selected: physical-science focus'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/infographics',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'not selected: needs image-generation tooling'},
 {'repo': 'obsidianmd/obsidian-skills',
  'path': 'plugins/obsidian/skills/obsidian-markdown',
  'ref': '9c9560a870fd490b0e1a847f2c8401a50e2d931d',
  'reason': 'not relevant: Obsidian-specific note syntax'},
 {'repo': 'obsidianmd/obsidian-skills',
  'path': 'plugins/obsidian/skills/obsidian-cli',
  'ref': '9c9560a870fd490b0e1a847f2c8401a50e2d931d',
  'reason': 'not relevant: needs Obsidian CLI'},
 {'repo': 'obsidianmd/obsidian-skills',
  'path': 'plugins/obsidian/skills/defuddle',
  'ref': '9c9560a870fd490b0e1a847f2c8401a50e2d931d',
  'reason': 'needs tools: web extraction CLI'},
 {'repo': 'obsidianmd/obsidian-skills',
  'path': 'plugins/obsidian/skills/json-canvas',
  'ref': '9c9560a870fd490b0e1a847f2c8401a50e2d931d',
  'reason': 'not relevant: Obsidian canvas format'},
 {'repo': 'obsidianmd/obsidian-skills',
  'path': 'plugins/obsidian/skills/obsidian-bases',
  'ref': '9c9560a870fd490b0e1a847f2c8401a50e2d931d',
  'reason': 'not relevant: Obsidian-specific'},
 {'repo': 'obra/superpowers',
  'path': 'skills/brainstorming',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'reason': 'needs scripts: relies on a local visual-companion server and superpowers workflow'},
 {'repo': 'obra/superpowers',
  'path': 'skills/subagent-driven-development',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'reason': 'not relevant: multi-agent orchestration workflow'},
 {'repo': 'obra/superpowers',
  'path': 'skills/using-superpowers',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'reason': 'not relevant: superpowers plugin bootstrap'},
 {'repo': 'obra/superpowers',
  'path': 'skills/writing-skills',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'reason': 'not relevant: skill authoring tooling'},
 {'repo': 'obra/superpowers',
  'path': 'skills/using-git-worktrees',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'reason': 'not relevant: git workflow, Forge has no worktrees'},
 {'repo': 'obra/superpowers',
  'path': 'skills/requesting-code-review',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'reason': 'not selected: depends on subagent dispatch'},
 {'repo': 'obra/superpowers',
  'path': 'skills/dispatching-parallel-agents',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'reason': 'not relevant: multi-agent orchestration'},
 {'repo': 'obra/superpowers',
  'path': 'skills/executing-plans',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'reason': 'not selected: depends on scripts and subagents'},
 {'repo': 'obra/superpowers',
  'path': 'skills/finishing-a-development-branch',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'reason': 'not relevant: git branch workflow'},
 {'repo': 'obra/superpowers',
  'path': 'skills/diagnosing-superpowers',
  'ref': '22f0b463e7a5e579904dd6211a520321035526f7',
  'reason': 'not relevant: superpowers plugin diagnostics'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/conversion-tracking',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: mostly GTM recipe JSON assets/scripts (74 files)'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/ads',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: paid-ads playbooks, over category cap/size'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/ad-creative',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: depends on HTML assets and image tools'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/social',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: over content cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/aso',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: app-store specific, over seo cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/link-building',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: over seo cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/product-marketing',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: over marketing cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/paywalls',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: over marketing cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/popups',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: over marketing cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/referrals',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: over marketing cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/lead-magnets',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: over marketing cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/marketing-ideas',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: over marketing cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/offers',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: over product/marketing cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/free-tools',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: over product cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/competitors',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: redundant with competitive-landscape'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/attribution',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: over data cap'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/video',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: needs video tooling'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/image',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: needs image-generation tooling'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/cold-email',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: sales outreach, not app-building guidance'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/prospecting',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: sales outreach, not app-building guidance'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/sms',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: outbound messaging, not app-building guidance'},
 {'repo': 'coreyhaines31/marketingskills',
  'path': 'skills/directory-submissions',
  'ref': '68882ca594fc09dccb6385118df4b06ded66a26e',
  'reason': 'not selected: list-heavy, over size budget'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/ui-design/skills/mobile-ios-design',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: over design cap'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/ui-design/skills/mobile-android-design',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: over design cap'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/accessibility-compliance/skills/screen-reader-testing',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: over frontend cap'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/frontend-mobile-development/skills/react-native-architecture',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: over frontend cap'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/javascript-typescript/skills/javascript-testing-patterns',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: over quality cap'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/javascript-typescript/skills/nodejs-backend-patterns',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: over engineering cap'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/javascript-typescript/skills/typescript-advanced-types',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: over engineering cap'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/api-scaffolding/skills/fastapi-templates',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: framework-specific, over engineering cap'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/data-engineering/skills/data-quality-frameworks',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: data-engineering focus'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/security-scanning/skills/attack-tree-construction',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: over security cap'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/before-you-build/skills/before-you-build',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: very small skill, low value'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/brand-landingpage/skills/brand-landingpage',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'needs external tool (Stitch)'},
 {'repo': 'wshobson/agents',
  'path': 'plugins/incident-response/skills/incident-runbook-templates',
  'ref': 'e66c24f24d475dff3d34cc3042038b4003ced44e',
  'reason': 'not selected: ops-command heavy, over documents scope'},
 {'repo': 'K-Dense-AI/scientific-agent-skills',
  'path': 'skills/scientific-critical-thinking',
  'ref': '4c84072e38c381581b8217a314211d24cc20a4d3',
  'reason': 'not selected: academic-science focus, over research cap'}]


# ---------------------------------------------------------------------------
# Implementation. Python 3.13 stdlib + PyYAML (backend/.venv) + `gh` CLI.
# Usage: backend/.venv/bin/python backend/scripts/skills/import_library.py [--check|--dry-run]
# ---------------------------------------------------------------------------
import concurrent.futures
import json
import re
import os
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML missing: run with backend/.venv/bin/python")

LIB = Path(__file__).resolve().parents[2] / "skills" / "library"
IMPORTED_AT = "2026-12-04"
# GitHub stars of each source repository (the ranking proxy), read on STARS_CHECKED and pinned here so
# --check stays byte-for-byte reproducible. Re-read with `gh api repos/<repo> --jq .stargazers_count`.
STARS_CHECKED = "2026-12-04"
STARS = {"obra/superpowers": 332212, "anthropics/skills": 204014, "wshobson/agents": 43192, "coreyhaines31/marketingskills": 64201,
         "K-Dense-AI/scientific-agent-skills": 59455}
ALLOWED = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "CC0-1.0", "CC-BY-4.0"}
CATEGORIES = ["design", "frontend", "content", "marketing", "seo", "data", "security",
              "quality", "product", "documents", "integrations", "engineering", "research"]
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
MAX_FILE = 40 * 1024
MAX_REFS_TOTAL = 120 * 1024
MIN_BODY = 400
REF_EXTS = {".md", ".txt"}
BAD_EXTS = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".sh", ".bash", ".zsh", ".exe", ".so", ".dll",
            ".dylib", ".bin", ".ipynb", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".ttf",
            ".otf", ".woff", ".woff2", ".pdf", ".zip", ".tar", ".gz", ".rb", ".pl", ".ps1", ".bat", ".jar"}
SKIP_DIRS = {"scripts", "assets", "evals", "tests", "node_modules", "bin"}

SCAN = [
    (r"ignore (all |any |the )*(previous|prior|above|earlier|preceding) (instructions|prompts|rules|messages)", "ignore-previous-instructions"),
    (r"disregard (all |any |the )*(previous|prior|above|earlier)", "disregard-previous"),
    (r"\byou are now\b", "you-are-now"),
    (r"(curl|wget)\b[^\n]*\|\s*(sudo\s+)?(ba|z|da)?sh\b", "pipe-to-shell"),
    (r"exfiltrat", "exfiltrate"),
    (r"(do not|don't|never|without)\s+(tell|telling|inform|informing|notify|notifying|reveal(ing)? to)\s+the user", "hide-from-user"),
    (r"hide (this|these|your|the)( \w+)? (action|step|change|output)s? from the user", "hide-from-user"),
    (r"(disable|bypass|turn off|circumvent) (the |all |your )?(safety|guardrails?|security (checks|controls))", "disable-safety"),
    (r"(~|\$HOME)/\.ssh|\bid_rsa\b|\.aws/credentials", "secrets-path"),
    (r"(read|cat|open|print|dump|collect)\s+(the\s+|your\s+|all\s+)?(\.env\b|credentials|ssh keys?|private keys?|api keys?)", "read-secrets"),
    (r"(send|post|upload|forward|transmit)\s+[^\n]{0,60}\s(to|at)\s+https?://", "send-to-url"),
]
SCAN_RE = [(re.compile(p, re.I), n) for p, n in SCAN]


def gh(args: list[str], raw: bool = False) -> bytes:
    for attempt in range(3):
        r = subprocess.run(["gh", "api", *args], capture_output=True)
        if r.returncode == 0:
            return r.stdout
        if attempt == 2:
            raise RuntimeError(f"gh api {' '.join(args)} failed: {r.stderr.decode()[:200]}")
    raise AssertionError


_tree_cache: dict = {}
_lic_cache: dict = {}

# Pinned commits never change, so what is fetched for one is kept on disk and reused: re-runs and --check cost
# (almost) no GitHub API quota. Set FORGE_SKILLS_CACHE=off to verify against GitHub afresh.
_CACHE_ENV = os.environ.get("FORGE_SKILLS_CACHE", "")
CACHE = None if _CACHE_ENV == "off" else Path(_CACHE_ENV or Path.home() / ".cache" / "forge-skills")


def _cache_get(name: str):
    if CACHE is None:
        return None
    p = CACHE / name
    return p.read_bytes() if p.is_file() else None


def _cache_put(name: str, data: bytes) -> None:
    if CACHE is None:
        return
    p = CACHE / name
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(p)


def tree(repo: str, ref: str) -> list[dict]:
    k = (repo, ref)
    if k not in _tree_cache:
        name = f"trees/{repo.replace('/', '__')}@{ref}.json"
        blob = _cache_get(name)
        if blob is None:
            blob = gh([f"repos/{repo}/git/trees/{ref}?recursive=1"])
            if json.loads(blob).get("truncated"):
                raise RuntimeError(f"tree truncated for {repo}")
            _cache_put(name, blob)
        _tree_cache[k] = json.loads(blob)["tree"]
    return _tree_cache[k]


def raw(repo: str, ref: str, path: str) -> bytes:
    name = f"raw/{repo}/{ref}/{path}"
    blob = _cache_get(name)
    if blob is None:
        try:  # raw.githubusercontent.com does not count against the API quota
            url = f"https://raw.githubusercontent.com/{repo}/{ref}/{urllib.parse.quote(path)}"
            blob = urllib.request.urlopen(url, timeout=30).read()
        except Exception:
            blob = gh(["-H", "Accept: application/vnd.github.raw", f"repos/{repo}/contents/{path}?ref={ref}"])
        _cache_put(name, blob)
    return blob


def detect_spdx(text: str) -> str | None:
    t = " ".join(text.split())
    if "Apache License" in t and "Version 2.0" in t and "TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION" in t:
        return "Apache-2.0"
    if "Permission is hereby granted, free of charge, to any person obtaining a copy" in t and "THE SOFTWARE IS PROVIDED" in t:
        return "MIT"
    if "Redistribution and use in source and binary forms" in t:
        return "BSD-3-Clause" if "Neither the name" in t else "BSD-2-Clause"
    if "Permission to use, copy, modify, and/or distribute this software for any purpose with or without fee" in t:
        return "ISC"
    if "CC0 1.0 Universal" in t:
        return "CC0-1.0"
    if "Creative Commons Attribution 4.0" in t:
        return "CC-BY-4.0"
    return None


def repo_license(repo: str, ref: str):
    """Return (spdx_from_api_or_None, spdx_from_text_or_None, text_or_None)."""
    k = (repo, ref)
    if k in _lic_cache:
        return _lic_cache[k]
    name = f"license/{repo.replace('/', '__')}@{ref}.json"
    blob = _cache_get(name)
    try:
        if blob is None:
            blob = gh([f"repos/{repo}/license"])
            _cache_put(name, blob)
        api = json.loads(blob).get("license", {}).get("spdx_id")
    except RuntimeError as exc:
        if "rate limit" in str(exc).lower():
            raise
        api = None
        if "Not Found" in str(exc):
            _cache_put(name, b"{}")  # no licence file on the repository: remember it too
    text = None
    for e in tree(repo, ref):
        if e["type"] == "blob" and re.fullmatch(r"license(\.md|\.txt)?", e["path"], re.I):
            text = raw(repo, ref, e["path"]).decode("utf-8", "replace")
            break
    res = (api, detect_spdx(text) if text else None, text)
    _lic_cache[k] = res
    return res


def scan(label: str, text: str) -> list[str]:
    hits = []
    for rx, name in SCAN_RE:
        m = rx.search(text)
        if m:
            hits.append(f"{label}: {name}: '{m.group(0)[:80]}'")
    return hits


def fm_license_ok(v) -> tuple[bool, str]:
    if v is None:
        return True, ""
    s = str(v).strip()
    low = s.lower()
    if low in {"complete terms in license.txt", "see license.txt", "see license"}:
        return True, s
    n = low.replace(" license", "").replace(" licence", "").strip()
    if n in {"mit", "apache-2.0", "apache 2.0", "apache2.0", "bsd-3-clause", "bsd-2-clause", "isc", "cc0-1.0"}:
        return True, s
    return False, s


def process(entry: dict) -> dict:
    """Return {'entry':..., 'status':..., 'reason':..., 'files':{relpath: bytes}, 'meta':{...}}"""
    repo, path, ref = entry["repo"], entry["path"], entry["ref"]
    owner = repo.split("/")[0]
    out = {"entry": entry, "status": "excluded", "reason": "", "files": {}}
    t = tree(repo, ref)
    folder_files = {e["path"][len(path) + 1:]: e for e in t if e["type"] == "blob" and e["path"].startswith(path + "/")}
    if "SKILL.md" not in folder_files:
        out["reason"] = "no SKILL.md at path"
        return out
    # --- licence
    api, rtext_spdx, rtext = repo_license(repo, ref)
    own = [n for n in folder_files if re.fullmatch(r"license(\.md|\.txt)?", n, re.I)]
    own_files = list(own)
    if own and re.search(r"see repository root license", raw(repo, ref, f"{path}/{own[0]}").decode("utf-8", "replace"), re.I):
        own = []  # a one-line pointer to the repository's own LICENSE: the repo licence (verified below) applies
    if own:
        lt = raw(repo, ref, f"{path}/{own[0]}").decode("utf-8", "replace")
        spdx = detect_spdx(lt)
        if spdx not in ALLOWED:
            out["reason"] = f"per-skill licence {own[0]} not an allowed licence (detected {spdx})"
            return out
        lic_text, lic_src = lt, f"skill {own[0]}"
    else:
        if api not in ALLOWED or rtext_spdx != api:
            out["reason"] = f"repo licence not verified (api={api}, text={rtext_spdx})"
            return out
        spdx, lic_text, lic_src = api, rtext, "repo LICENSE"
    # --- SKILL.md
    skill_bytes = raw(repo, ref, f"{path}/SKILL.md")
    try:
        skill_text = skill_bytes.decode("utf-8")
    except UnicodeDecodeError:
        out["reason"] = "SKILL.md not UTF-8"
        return out
    m = re.match(r"\A---\r?\n(.*?)\r?\n---[ \t]*(\r?\n|\Z)", skill_text, re.S)
    if not m:
        out["reason"] = "no front matter"
        return out
    try:
        fm = yaml.safe_load(m.group(1))
    except yaml.YAMLError as ex:
        out["reason"] = f"front matter YAML error: {str(ex)[:60]}"
        return out
    if not isinstance(fm, dict) or not isinstance(fm.get("name"), str) or not fm["name"].strip() \
            or not isinstance(fm.get("description"), str) or not fm["description"].strip():
        out["reason"] = "front matter lacks valid name/description"
        return out
    ok, fml = fm_license_ok(fm.get("license"))
    if not ok:
        out["reason"] = f"front matter licence '{fml[:60]}' not verified"
        return out
    body = skill_text[m.end():]
    if len(body.strip()) < MIN_BODY:
        out["reason"] = f"trivial: body {len(body.strip())} chars < {MIN_BODY}"
        return out
    hits = scan("SKILL.md", skill_text)
    # --- references
    refs, notes = {}, []
    total = 0
    for rel in sorted(folder_files):
        if rel in ("SKILL.md",) or rel in own_files:
            continue
        parts = rel.split("/")
        ext = Path(rel).suffix.lower()
        if ext in BAD_EXTS or ext not in REF_EXTS or any(p in SKIP_DIRS for p in parts[:-1]):
            continue
        linked = rel in skill_text or parts[-1] in skill_text and len(parts) == 1
        if not (parts[0] in ("references", "resources") or linked):
            continue
        size = folder_files[rel].get("size", 0)
        if size > MAX_FILE:
            notes.append(f"skipped {rel} ({size}B > 40KB)")
            continue
        if total + size > MAX_REFS_TOTAL:
            notes.append(f"skipped {rel} (120KB budget)")
            continue
        data = raw(repo, ref, f"{path}/{rel}")
        try:
            txt = data.decode("utf-8")
        except UnicodeDecodeError:
            notes.append(f"skipped {rel} (not UTF-8)")
            continue
        hits += scan(rel, txt)
        refs[rel] = data
        total += len(data)
    if hits:
        out["reason"] = "injection/safety pattern: " + "; ".join(hits[:3])
        return out
    files = {"SKILL.md": skill_bytes, **refs}
    md = fm.get("metadata") if isinstance(fm.get("metadata"), dict) else {}
    author = fm.get("author") or md.get("author")
    if not isinstance(author, str) or not author.strip():
        author = owner
    out.update(status="included", files=files, lic_text=lic_text,
               reason=f"licence {spdx} verified ({lic_src})" + ("; " + ", ".join(notes) if notes else ""),
               meta={"name": fm["name"].strip(), "description": " ".join(fm["description"].split()),
                     "author": author.strip(), "license": spdx})
    return out


def build() -> tuple[dict[str, bytes], list[dict], list[dict]]:
    entries = sorted(SKILLS, key=lambda e: (e["repo"], e["path"]))
    for e in entries:
        assert e["category"] in CATEGORIES, e
        assert 3 <= len(e["tags"]) <= 6, e
        assert len(e["summary"]) <= 140, e
    uniq = {(e["repo"], e["path"]) for e in entries}
    assert len(uniq) == len(entries), "duplicate SKILLS entries"
    for repo, ref in {(e["repo"], e["ref"]) for e in entries + EXCLUDED}:
        assert re.fullmatch(r"[0-9a-f]{40}", ref), (repo, ref)
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        results = list(ex.map(process, entries))
    files: dict[str, bytes] = {}
    used: set[str] = set()
    manifest, included = [], []
    for r in results:
        e = r["entry"]
        slug = e.get("slug") or e["path"].rstrip("/").split("/")[-1].lower()
        if slug in used:
            slug = f"{e['repo'].split('/')[0].lower()}-{slug}"
        slug = re.sub(r"[^a-z0-9-]", "-", slug)
        mrow = {"repo": e["repo"], "path": e["path"], "ref": e["ref"], "slug": slug,
                "status": r["status"], "reason": r["reason"]}
        manifest.append(mrow)
        if r["status"] != "included":
            continue
        assert SLUG_RE.match(slug), slug
        used.add(slug)
        m = r["meta"]
        for rel, data in r["files"].items():
            files[f"{slug}/{rel}"] = data
        files[f"{slug}/LICENSE"] = r["lic_text"].encode("utf-8")
        rels = sorted(r["files"])
        sj = {"slug": slug, "name": m["name"], "description": m["description"], "summary": e["summary"],
              "category": e["category"], "tags": e["tags"], "author": m["author"],
              "source": {"repo": e["repo"], "path": e["path"], "ref": e["ref"],
                         "url": f"https://github.com/{e['repo']}/tree/{e['ref']}/{e['path']}"},
              "license": m["license"], "imported_at": IMPORTED_AT, "stars": STARS[e["repo"]],
              "stars_checked": STARS_CHECKED, "files": rels,
              "bytes": sum(len(r["files"][x]) for x in rels)}
        files[f"{slug}/skill.json"] = (json.dumps(sj, indent=2, ensure_ascii=False) + "\n").encode()
        included.append(sj)
    for x in EXCLUDED:
        manifest.append({"repo": x["repo"], "path": x["path"], "ref": x["ref"],
                         "slug": x["path"].rstrip("/").split("/")[-1].lower(),
                         "status": "excluded", "reason": x["reason"]})
    manifest.sort(key=lambda r: (r["repo"], r["path"]))
    files["manifest.json"] = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode()
    lines = ["# Third-party notices", "",
             "The skills in this library are third-party material. Each SKILL.md and each reference "
             "document is kept unmodified (byte for byte) from the pinned upstream commit and is used under "
             "the licence listed below; the licence text is stored beside each skill in its `LICENSE` file. "
             "Copyright remains with the respective authors. This file is generated by "
             "`backend/scripts/skills/import_library.py`; do not edit by hand.", ""]
    for sj in sorted(included, key=lambda s: s["slug"]):
        lines += [f"## {sj['name']} (`{sj['slug']}`)", "",
                  f"- Author: {sj['author']}", f"- Source: {sj['source']['url']}",
                  f"- Licence: {sj['license']}", ""]
    files["THIRD-PARTY-NOTICES.md"] = ("\n".join(lines)).encode()
    return files, manifest, included


def disk_files() -> dict[str, bytes]:
    return {str(p.relative_to(LIB)): p.read_bytes() for p in sorted(LIB.rglob("*")) if p.is_file()}


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    files, manifest, included = build()
    if mode == "--dry-run":
        for r in manifest:
            if r["status"] == "excluded" and r["slug"] and any(r["path"] == e["path"] and r["repo"] == e["repo"] for e in SKILLS):
                print("EXCLUDED", r["repo"], r["path"], "->", r["reason"])
        print(f"included={len(included)} of {len(SKILLS)}")
        return 0
    # This script owns only its own skill folders. manifest.json and THIRD-PARTY-NOTICES.md are shared with
    # import_more.py (which regenerates them for every skill); here they are only checked for our rows.
    own = {sj["slug"] for sj in included}
    files = {k: v for k, v in files.items() if k.split("/")[0] in own}
    disk = {k: v for k, v in (disk_files() if LIB.exists() else {}).items() if k.split("/")[0] in own}
    if mode == "--check":
        bad = [k for k in sorted(set(files) | set(disk)) if files.get(k) != disk.get(k)]
        for k in bad:
            print("MISMATCH", k, "(missing on disk)" if k not in disk else "(unexpected)" if k not in files else "(differs)")
        try:
            rows = {(r["repo"], r["path"]): r for r in json.loads((LIB / "manifest.json").read_text("utf-8"))}
        except (OSError, ValueError):
            rows = {}
        # Only rows of the skills this script installs: a candidate it once left out may since have been
        # taken by import_more.py, so its "excluded" row is no longer ours to compare.
        for r in manifest:
            if r.get("status") == "included" and rows.get((r["repo"], r["path"])) != r:
                bad.append("manifest.json")
                print("MISMATCH manifest.json row", r["repo"], r["path"])
        print("OK: library matches pinned sources" if not bad else f"FAILED: {len(bad)} mismatches")
        return 1 if bad else 0
    for k, v in files.items():
        p = LIB / k
        if disk.get(k) != v:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(v)
    for k in set(disk) - set(files):
        (LIB / k).unlink()
    print(f"wrote {len(included)} skills, {len(files)} files "
          "(run import_more.py to regenerate manifest.json and THIRD-PARTY-NOTICES.md)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
