# Connections in Forge: a plan for business analysts

19 Dec 2026 · Moaaz Shareef. Implementation notes at the end.

Business analysts will build client apps in Forge, so connecting another system has to be: choose it, sign in,
press Test. No code, no key names, no scripts, no server settings. One Connections area does that, in three phases
of about 11, 13 and 6 engineer-weeks.

## Done means

A business analyst, with no developer, can:

1. connect mail, sign-in, payments and one business system to a new app;
2. test each connection and read any failure in plain words, with the fix;
3. publish to Test and Live, each using its own keys;
4. move the app to the client's own web address without breaking any connection.

Yardstick: the five connection jobs DITANS needed (mail from welcome@ditans.health; Google, Microsoft and LinkedIn
sign-in; Stripe; the move to app.ditans.health) done by a business analyst in under an hour. On DITANS each one
needed a developer (Nov–Dec 2026).

## Why: where DITANS needed a developer

| When | What happened | What it took |
|---|---|---|
| 18 Dec | After the move to app.ditans.health, Microsoft sign-in failed with AADSTS50011 (callback not registered in Entra) | Owner added the address by hand; Forge never listed it |
| 18 Dec | Stripe webhook still pointed at the old (redirecting) address; Stripe does not follow redirects | Moved by hand at Stripe |
| 18 Dec | A Test publish during a Live build overwrote Live's settings | Restored by hand; PR #73 |
| Dec | Microsoft and LinkedIn sign-in did not work once keys were in; LinkedIn's Test callback never registered | PR #67, #68, a console check |
| 17–18 Dec | welcome@ditans.health refused mail-server sign-in (535 5.7.139) | Outlook API sender built; SPF/DKIM by hand |
| 16 Nov | Sign-in keys under names like SSO_LINKEDIN_ISSUER written by a script; secrets pasted in chat | Rotate them |
| 6 Nov | Sign-ups stuck at the email code: the app declared Resend, the organisation had connected its own mail server | Developer changed the declaration |

Pattern: Forge stores keys well but does not own the whole connection — provider-side registrations, address
changes, the match between app and organisation, and testing are left to a person.

## What a business analyst sees (six screens)

1. **Connections home** (organisation): cards by group with status Connected / Needs action / Failing / Not
   connected; which apps use each; search by name or by what it does.
2. **Connect a system**, three steps: *Sign in* (provider button where allowed, else plain labels and a picture of
   where each value is); *Provider setup* (done by Forge through the provider's API where allowed, else a checklist
   with copy buttons — callbacks and webhooks for Test and Live, DNS records, permissions — each checked and
   ticked); *Test* (a harmless call, result shown).
3. **App → Connections tab**: what the app uses, each pointing at an organisation connection, chosen separately
   for Test and Live. An app cannot say "Resend" while the organisation has a mail server.
4. **Workflow step picker**: connected systems offer actions in plain words; fields matched from dropdowns.
5. **Add any other system**: paste an API documentation link; Forge proposes a connector; tick actions, sign in, Test.
6. **Health**: each connection checked daily and after every publish or address change; failures turn the card
   red and email the organisation admin with the reason and the fix.

Plain-words errors: each connector carries its provider's error dictionary (AADSTS50011 → "Microsoft doesn't know
this app's address yet. In Entra, add this redirect address" + the address + copy).

## Underneath

- **Connector**: one format for built-in and documentation-made connectors — sign-in kind, key fields with plain
  labels and help, a test call, actions with inputs and outputs, webhooks, the provider setup it needs, its error
  dictionary.
- **Connection**: one per organisation and connector; a Test and a Live set of keys (encrypted as today); each
  provider-side item (callback, webhook, DNS record, permission) with the address it was set for and when checked.
- **What the app needs**: the app's integration rows point at a connection, chosen separately for Test and Live.
  Smith's "connect it to X" picks or creates a connection instead of writing key names.
- **Address change**: before an app's main address switches, Forge updates provider-side items through the
  provider's API where it can; anything it cannot marks the connection Needs action and the switch waits.
- **Publish**: each side gets only its own keys; Live refuses a Test key and the reverse.
- **Health check**: each test call daily, after every publish and after an address change.

## Phases (engineer-weeks, one engineer with Claude Code)

| Phase | Work | Weeks |
|---|---|---|
| 1 | Connection record with Test and Live keys; apps point at connections; today's keys and declarations moved over | 2.5 |
| 1 | Connections home and the app's Connections tab | 2 |
| 1 | Connect flow with Test for email, sign-in, payment gateways, Mews, Google Maps | 2.5 |
| 1 | Provider setup checklist with copy values and checks: sign-in callbacks, payment webhooks, mail DNS | 2 |
| 1 | Address change: re-register through provider APIs, or hold the switch | 1 |
| 1 | Plain-words error dictionaries | 0.5 |
| 1 | Health check and alerts | 0.5 |
| 2 | Connector actions in the workflow step picker, field matching | 3 |
| 2 | Microsoft 365 calendar/Teams, Salesforce, Google Calendar/Meet, HubSpot, Twilio SMS/WhatsApp, DocuSign | 10 |
| 3 | API documentation link → proposed connector; review screen; shared catalogue | 6 |

Phase done when: (1) a business analyst completes the DITANS yardstick on a fresh app in under an hour; (2) "book
the interview as a Teams meeting, send the offer by DocuSign, add the hire to Salesforce" with no code; (3) a system
Forge has never seen, from its public API documentation, in under an hour.

## Decisions needed

1. Whose provider apps: Forge's own verified apps at Google/Microsoft/Salesforce, or each client registers its own.
2. Who may connect: business analyst, or organisation admin only (Live keys could need the admin's yes).
3. Build phase 2 connectors one by one, or embed an integration platform.
4. Which systems first in phase 2 (from the next five client briefs).

## Risks

Provider reviews take weeks (start in phase 1). One connection, many apps (health checks ship in phase 1). Too much
access (each connector asks only for what its chosen actions need). Keys in chat (the connect flow is the only place
keys go; Smith refuses a key typed in chat).

## Implementation notes

### Phase 1, step 1 — the connection record, apps point at connections, today's keys brought over (19 Dec)

Built (backend only; no screen yet):

- `connections` and `app_connections` tables (`models/connection.py`, migration `cn1219_connections`, proven up,
  down and up on Postgres 15). A connection is one org + one system with a Test and a Live set of keys, each
  sealed on its own subkey (`connection:<id>:<side>`), or one set for both (`shared`). The names of the fields
  each side holds are kept beside the sealed set (`fields_set`), so "is it connected?" never opens a key.
- The connector catalogue (`services/connections/connectors.py`): mail server, Microsoft 365 mail, Resend, Google /
  Microsoft / LinkedIn / other OpenID sign-in, Google Maps, Mews. Mail, maps and Mews fields come from the
  registry the Integrations page already uses (`node_config_specs`); sign-in issuers from `sign_in_connect`.
  Payments are not duplicated: a payment gateway already is a connection with Test and Live keys.
- The service (`services/connections/store.py`) and API (`routers/connections.py`): make, rename, set one side's
  keys, forget one side, remove; an app's needs (read from its Blueprint: email, each sign-in entry, maps, Mews) and
  which connection each side uses. Org admins change; members see which exist and which sides are set, no masks.
- Each side gets only its own keys. The preview and Test read the Test connection, Live the Live one
  (`env_writer`, `deployments._with_connections` for Vercel and Azure). An app pointed at a connection for a need is
  given none of the names another connector of that kind would give (no organisation mail server beside its Resend);
  a side with no connection gets nothing of that kind. An app with no connection rows is untouched.
- Keys that say which side they are for are refused on the wrong one (Mews demo on Live). A required field left
  empty, or a field the system does not have, refuses the whole set.
- Bring over (`POST /api/orgs/{org}/connections/bring-over`): one connection per set of keys the org already holds
  (mail, maps, Mews) and per app's own sign-in keys, pointed at by the apps that use them, Test and Live alike. Such a
  connection READS the old rows (`source`) until its own keys are set: nothing is copied, so the Integrations page
  and Connections cannot disagree. Safe to run again. Not run automatically on any server yet.
- Smith's and the app's "is it connected?" (`platform_secrets.keys_set_for` → `names_set`) count what the app's
  connections give and stop counting what they keep from it, by name.

Tests: `tests/routers/test_connections_keep_test_and_live_apart.py` (8). Around it, 75 files of publish, preview,
payments, sign-in, Integrations and Smith-connect tests: 771 passed, 5 skipped.

### Phase 1, step 2 — Connections home and the app's Connections tab (20 Dec)

- Settings → Connections (`/org/[orgId]/settings/connections`, `components/connections/`): connections grouped as Email,
  Sign-in, Payments, Maps, Business systems; each card shows Test and Live (or "Test and Live") set or not, how many
  apps use it, and whether its keys are still read from the Integrations page. Payment gateways sit in the Payments
  group as they are (`GatewaysSection`). "Connect a system" opens a searchable picker; "Bring over from Integrations"
  runs the bring-over.
- The connection dialog: rename; one set for both or a set per side; Test keys and Live keys on their own tabs, a set
  field shown as its mask, a blank field kept, an optional field cleared on purpose; forget a side; remove (asks first,
  naming how many apps lose it). Members see the same cards read-only, without masks.
- App settings → Connections (`ConnectionsSection`): one row per need with a Test choice and a Live choice. The first
  choice points both sides; after that each side changes alone. Says when a side's connection has no keys for that
  side, when a chosen connection was removed, and when a need still reads the Integrations keys.
- Tests: `components/connections/__tests__/connections-home.test.tsx` (7), `app-settings/__tests__/connections.test.tsx` (4).
  Whole frontend suite: 1423 passed, 1 failed (the editor palette count, failing before this work). Both screens
  checked in the browser from a temporary page with sample data (not committed), as signing in was not tried.

Left for the next steps: Smith's connect verbs picking
or making a connection; the app's own Sign-in settings still reads and writes the old rows (its status does not
yet see a connection's keys); SAML entries stay on the old rows; Test buttons, setup checklist, address change,
error dictionaries, health.
