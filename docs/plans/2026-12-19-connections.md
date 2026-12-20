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

### Phase 1, steps 3–7, and phases 2 and 3 (20 Dec)

**One connector format** (`services/connections/connectors.py`): fields (typed, or `obtained` by a provider sign-in),
`auth`, `oauth`, a `test` request, `actions` (inputs, request template, outputs, `writes`), `setup` items and an
`errors` dictionary. Built-in connectors (`builtin.py`): smtp, msgraph, resend; google, microsoft, linkedin, oidc
sign-in; google_maps, mews; and the six phase 2 systems — Microsoft 365 calendar and Teams, Google Calendar and Meet,
Salesforce, HubSpot, Twilio (SMS and WhatsApp), DocuSign — each described entirely as data. Documentation-made
connectors (phase 3) are the same format, stored per organisation (`custom_connectors`), offered to that
organisation (or every one, when a super admin shares it).

- **Test** (`checks.py`, `POST …/connections/{id}/test/{side}`): a harmless call per kind — a mail server signed in
  to (no mail sent); Microsoft 365 mail's app and mailbox sign-ins, and "Send as" matched against the signed-in
  mailbox; sign-in through `sign_in_settings.check_oidc`; Maps geocodes one address; Mews reads the property's
  configuration; any other connector its own `test` request. Results kept per side, never a key.
- **Provider sign-in** (`oauth.py`, `POST …/sign-in/{side}`, `GET /api/connections/oauth/callback`): signed state +
  browser cookie, the admin re-checked at the callback, tokens kept as fields nobody types (Salesforce's
  `instance_url`, DocuSign's account and its address read after), then tested. One fixed return address,
  `FORGE_PUBLIC_URL/api/connections/oauth/callback` (or `FORGE_CONNECTIONS_REDIRECT_URI`), listed under Provider setup.
- **Provider setup** (`setup.py`): each app's sign-in return addresses for Test and Live (from
  `sign_in_address.callbacks_for`), Forge's return address, SPF / DKIM / DMARC for the "Send as" domain (public DNS),
  permissions and notes. Return addresses are probed at the provider (its sign-in page says when it does not know
  one); DNS is read; the rest is ticked. A passing Test counts for permissions.
- **Card status**: Connected / Needs action / Failing / Not connected, with the reasons (`store.status`).
- **Address change** (`address.py`, called at the top of `DomainService.follow`): payment webhooks are moved through
  the gateways' APIs; a sign-in return address the provider does not know yet holds the switch — the live app keeps
  its address, the domains panel says what to add, the admins are emailed — and the move resumes by itself once the
  item is ticked or proven (`address.resume`).
- **Plain-words errors**: every connector's `errors` (AADSTS50011, 535 5.7.139, Salesforce
  and DocuSign codes, HubSpot scopes, Twilio codes …), plus HTTP and network rules; read by Test, sign-in, "Try an
  action" and the app's runtime alike.
- **Health** (`health.py`): every connection tested daily (one worker, `_start_connection_health`), after each publish
  of an app that uses it, and on demand; a side that newly fails emails the organisation's admins once, with the
  reason and the fix, and leaves an in-app notice.
- **Smith** (`connect_service.run` → `smith_link`): "connect it to X" points the app at the organisation's connection
  for it, makes a keyless one when there is none, and asks which when there are several. A business system is not
  declared with key names any more. A key typed in chat is still refused before any of this.
- **The app's Sign-in settings** read the connection the app chose for an entry (`sign_in_settings._connected`).
- **Mail sender**: a mail connection gives `FORGE_EMAIL_PROVIDER`; the runtime's `send_email` sends through it over
  what the Blueprint declared (the 6 Nov DITANS fault).

**Phase 2 — connector actions in workflows**: an `action` step with `actionType: "connector_action"`, `connector`,
`action`, `inputs`. Catalog entry "Use a connected system"; projection puts `connectorSpec` (`runtime_spec()`, no
key) in the step; runtime `workflows/connector-action.ts` mirrors `runner.py` (same templates, signing, refresh,
outputs, errors), keys from `CONN_<CONNECTOR>_<FIELD>`; not connected → skipped with a notice. Editor: a "Connected
systems" palette section and a picker that matches inputs to the run's fields. A test builds every built-in action in
both runners and finds them identical. The step author's prompt lists the systems and their actions.

**Phase 3 — any other system from its API documentation** (`custom.py`, `routers/custom_connectors.py`,
`AddSystemDialog`): OpenAPI/Swagger read as it is (servers, security schemes, operations → actions); any other page
read by the model and parsed into the same format; the analyst's words rank the actions; review, tick, save, connect.
Addresses must be public, and are checked again when sent.

Tests: `test_a_connection_is_tested_signed_in_and_kept_working.py` (12), `test_any_other_system_is_connected_from_its_api_docs.py`
(9), `test_a_connected_system_step_sends_what_forge_tested.py` (7), the runtime suite (36 checks), and frontend
`connection-checks` (4), `add-system` (2), `connected-systems` (6). Neighbouring backend files: 1343 passed; the 10
failures are Data Studio's (local DuckDB 1.0.0 is below the required 2.0.1) and one that failed before.

Not done: provider reviews (Google/Microsoft verified apps) wait for decision 1.

### SAML on connections, and return addresses Forge adds itself (20 Dec)

- **SAML** is a connector ("Your company's SAML sign-in"): the identity provider's metadata address (or the file) is
  typed; the platform's SAML bridge is registered once per connection and side (`connection-<id>-<side>` at Jackson,
  `jackson_client.register_connection`), allowing every address the apps sign in at; the client ID and secret it
  gives are kept as fields nobody types, and the apps read `SSO_<ENTRY>_*` from the connection. Registering again
  keeps the ID and secret, so Test (and each publish's Test) adds any new app's addresses. Provider setup shows the
  bridge's ACS URL, Entity ID and metadata address as one thing to set at the identity provider.
- **Forge adds return addresses itself** where it can (`registrars.py`, `SetupItem.registers`, `POST …/setup/register`,
  "Add them for me" on Provider setup): at its own SAML bridge always, and in the client's Microsoft app registration
  through Microsoft Graph once the client grants `Application.ReadWrite.OwnedBy` (app owner of itself) or
  `Application.ReadWrite.All` — addresses added, never removed; a 403 names the permission. An address change adds the
  new address this way before deciding to wait, so a SAML or permitted Microsoft sign-in never holds the switch.
  Google and LinkedIn have no interface for it: checked and ticked as before.

Tests: `test_forge_adds_sign_in_addresses_itself.py` (5), `connection-checks` (5). The screens were looked at in the
browser from a temporary page with sample data (not committed; nobody signed in).
