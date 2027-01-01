"""What a turn is asking for, and what each kind of asking needs.

`_UNDERSTAND_ASK_REQUIRED` demanded `screen`, `element_label`,
`current_behavior`, `desired_behavior` and `target_file` of every request. All
five describe a rename. So "build a dashboard at / with five widgets" could not
be EXPRESSED in the structure Smith answers in, let alone executed — the model
either failed validation or produced an `element_label` it had invented, and
the dispatcher then found nothing to rename and reported that the current state
already matched.

The fix is not to make the fields optional. That turns a mis-shaped contract
into no contract, and the relevance check that closes the "cheapest-edit-wins"
loophole — diff must touch `target_file` + `element_label` — depends on them
being present FOR A RENAME. Requirements are per verb, because a rename and a
composition genuinely need different facts.

WHY A CLOSED SET. An open `verb` string would let the model invent
`refactor_everything` and the dispatcher would fall through to the same silent
no-op this exists to remove. Unknown verbs are named as unknown and answered
honestly.
"""

from __future__ import annotations

#: verb -> the fields a turn must carry to be actionable.
#:
#: Each verb asks for what its own machinery needs and nothing more: a
#: composition needs a route, not a description of a page that does not exist
#: yet; a rename needs the screen, the text and the new text.
REQUIRED_BY_VERB: dict[str, set[str]] = {
    # The screen and the control's exact visible text. `new_value` is what to
    # write and the move derives it when a behaviour was described instead;
    # a rename with none is a removal, which is `remove`'s job. The old
    # classifier also demanded `screen`, `current_behavior` and
    # `desired_behavior` — descriptions, not inputs — and the dispatcher
    # excused `rename` from the slot gate because of it. Smith v4 holds every
    # verb to its declared fields, so the declaration is what the edit needs.
    "rename": {"element_label", "target_file"},
    # A control taken off a screen: the screen and the control's exact visible
    # text. No `new_value` — that is what makes it a removal to the move.
    # Without this verb the model had to express "remove the delete button"
    # as a rename with nothing to write, and as often chose compose_route,
    # which re-laid the screen out with the control still declared on it.
    "remove": {"target_file", "element_label"},
    # The look of the application — colours, type, density. Lives in
    # `designSystem`, a section no other verb touches; "change the theme
    # colour to green" was squeezed into a rename of the palette decision's
    # wording. Needs only the change, in the user's words: the design agent
    # re-decides the section against it.
    "restyle": {"change"},
    # The owner's mark. Nothing is required of the understanding, and that is
    # the point: the one thing this verb needs is a FILE, and a file is not
    # something the model can put in a field. It comes from what the person
    # attached to the turn, which the loop hands to the tool directly.
    "set_logo": set(),
    # Its own verb, not a flag on the one above: which of the two this is has
    # to be read off the sentence by the model. A flag set here from the word
    # "remove" would be wrong on "remove the old logo and use this one".
    "remove_logo": set(),
    # Workflows — the business processes. `workflow` is what the new one
    # should do (add) or which existing one is meant (edit/remove); `change`
    # is what should be different about it. `route` may name the screen a
    # new manual workflow starts from.
    # The menu — entries, order, labels, groups, landing route. `navigation`
    # is a singleton section; the ask in the user's words is all it needs.
    "edit_navigation": {"change"},
    "add_workflow": {"workflow"},
    "edit_workflow": {"workflow", "change"},
    "remove_workflow": {"workflow"},
    # When a process runs: the clock's fields of the Blueprint (`trigger.cron`,
    # `trigger.enabled`, a human step's `dueIn`/`escalateTo`), and one that
    # changes nothing — "run it now".
    "set_schedule": {"workflow", "change"},
    "pause_schedule": {"workflow"},
    "resume_schedule": {"workflow"},
    "set_deadline": {"workflow", "change"},
    "run_now": {"workflow"},
    # An outside system that calls the application: which one, and what it
    # tells the app (its events, in the user's words).
    "add_webhook": {"integration", "change"},
    # The app's own addresses: which one, and (for status) optionally which.
    "connect_domain": {"domain"},
    "remove_domain": {"domain"},
    "domain_status": set(),
    "rename_app_address": {"domain"},
    "add_dns_records": set(),
    "give_organisations_addresses": set(),
    # The audit trail: read it, export it, verify its chain, change the policy.
    # Organisations: a new one, and which one a login belongs to.
    "add_organisation": {"change"},
    "move_login": {"change"},
    # How people sign in: which ways in, the provider's groups as roles, whose
    # domains may sign in through a provider.
    "set_sign_in_method": {"change"},
    "map_sso_roles": {"change"},
    "restrict_sign_in_domains": {"change"},
    # How the emails look: the theme, each kind's layout, a step's design.
    "design_email": {"change"},
    "remove_sign_in_provider": {"change"},
    "set_sign_up_rule": {"change"},
    # The application on a phone: installable, orientation, push; a test push.
    "edit_mobile": {"change"},
    # How it appears in search and when a link to it is shared (App settings → SEO).
    "edit_seo": {"change"},
    "test_notification": {"change"},
    # Money: a refund through the payment service; the currency money is in.
    "refund": {"change"},
    "set_currency": {"change"},
    # How it takes money: which of the organisation's gateways, what it sells.
    "set_up_payments": {"change"},
    "show_audit": {"change"},
    "export_audit": set(),
    "verify_audit": set(),
    "edit_audit": {"change"},
    # Access — roles, permissions, who reaches which screen. One verb: the
    # security agent re-decides the model and a second call the screens.
    "edit_access": {"change"},
    # THE PEOPLE, not the roles. `edit_access` says what a Ward Manager may
    # do; these say who Dave is and whether he can get in at all — the moment
    # an owner hands the application to their team, and previously a dead end
    # in both directions ("set up logins for my six staff", "reset Dave's
    # password"). Not a Blueprint change: people are data, not definition.
    #
    # `add_login` takes the EMAIL, because that is what identifies an account
    # and what the person types to sign in; a name alone ("a login for Dave")
    # is the request without the one fact it needs, so it is asked for. The
    # other two take `person` — an email, or the name they were added under,
    # resolved against the roster and refused when it is ambiguous.
    "add_login": {"email"},
    "remove_login": {"person"},
    "reset_login": {"person"},
    # Business rules — what constrains a form or a record.
    "add_rule": {"rule"},
    "edit_rule": {"rule", "change"},
    "remove_rule": {"rule"},
    # A RULE AND A WORKFLOW, TOGETHER. "connect the <rule> to the <workflow>":
    # often already linked (every step that saves the record checks
    # it), which is said with the step; otherwise an extra check step.
    "link_rule": {"rule", "workflow"},
    "unlink_rule": {"rule", "workflow"},
    # The data model — a new entity, or one retired with everything on it.
    "add_entity": {"entity"},
    "remove_entity": {"entity"},
    # A field renamed or removed across the whole document (deterministic).
    "rename_field": {"entity", "field", "new_value"},
    "remove_field": {"entity", "field"},
    # The definition after the build: requirements flow to what cites them;
    # the product is what the app is called and for; APIs and integrations.
    "add_requirement": {"requirement"},
    "edit_requirement": {"requirement", "change"},
    "remove_requirement": {"requirement"},
    "edit_product": {"change"},
    "add_api": {"api"},
    "remove_api": {"api"},
    "add_integration": {"integration"},
    "remove_integration": {"integration"},
    # CONNECTED, NOT JUST WRITTEN DOWN. `add_integration` records a service
    # and the NAMES of its secrets and changes nothing else — which from the
    # owner's chair is indistinguishable from an application that is broken:
    # the "email the customer" step still runs and the customer still hears
    # nothing. This verb is the ask "make it actually talk to X", and it is
    # answered one of two ways: outbound email has an adapter and is connected
    # for real, and everything else is refused with the reason and the nearest
    # thing that works. `integration` is the service in the user's words —
    # "our Outlook", "Xero", "our own account" — and never a credential: the
    # value is set by the owner on the platform, and only its variable NAME is
    # ever spoken about here (§42).
    "connect_service": {"integration"},
    "compose_route": {"route"},
    "add_widgets": {"route", "widgets"},
    # A whole screen retired: the route stops resolving, the entry leaves the
    # menu, and every link to it comes off the screens that held it. Needs the
    # route and nothing else — a page is named by where it is.
    "remove_page": {"route"},
    # A new field on an existing entity's data model. `field` carries at least
    # {name, type}; the column is created nullable via drizzle-kit push, so it
    # is a migration, never a rebuild. Displaying it is a separate edit_page.
    "add_field": {"entity", "field"},
    # `token_env` is the NAME of an environment variable, never the token.
    # §42 puts `chat history` first on the list of places the raw
    # credential must not come to rest, and Smith's conversation is
    # persisted — so the field Smith may ask for is the reference.
    # `treat_as` is deliberately NOT required here. Smith asks for it in
    # `_connect_figma` with the consequence spelled out, because "specification"
    # and "reference" build different applications from the same file — and a
    # missing-field message ("I just need treat as") would be a worse way to
    # ask than the sentence that explains the difference.
    # Nor is `token_env` (2026-10-22): the organisation's Figma token from
    # Settings → Integrations is used whatever name is given, so nobody is
    # asked for a variable name.
    "connect_figma": {"figma_url"},
    # The same contract for the second design tool: the page, and the NAME of
    # the variable holding the API key — never the key.
    "connect_uxpilot": {"uxpilot_ref", "key_env"},
    # Undoes what the two above did to the page set: the design record goes,
    # every page stops naming a frame, and the screens are composed from the
    # component library. Needs nothing: with several designs connected, Smith
    # reads which from the words (its id, its link) or asks.
    "disconnect_design": set(),
    # Undo. Needs nothing: it is always the last change, and asking which one
    # would be asking the person to know what Smith recorded.
    "revert": set(),
    # The guide the owner hands their staff. Needs nothing: the audiences and
    # the screens are read off the composed application, not off the ask —
    # asking who it is for would be asking the owner to list their own roles.
    "write_guide": set(),
    # What the application has cost to run. Needs nothing — it is always this
    # application, and the ledger is read whole. Answers a question that had
    # no verb at all: "how much has this cost me?" was the last entry on the
    # owner phrasebook's dead-end list, and every figure it wants has been on
    # disk the whole time.
    "spend": set(),
    # The owner's own data, from the spreadsheet they attached. Needs only
    # WHICH RECORDS it holds — the file is not a slot, for the same reason
    # `revert` has none: it is always the one just attached, and an attachment
    # id is a thing only Smith has seen. First turn describes and waits;
    # `services.smith.data_import` holds the plan between the two.
    "import_data": {"entity"},
    # Their data, back out. NEEDS NOTHING: an entity narrows it to one sheet,
    # and no entity is the honest reading of "back it up somewhere" — all of
    # them, in one file. A required slot here would turn a question anybody
    # can ask into one they have to phrase correctly.
    "export_data": set(),
    # THE TWO ASKS THAT NEEDED A SIGNAL, NOT A VERB. "it crashed" and "it's
    # really slow" were the only entries on the owner's phrasebook whose gap
    # was not a missing capability: nothing left the running application for
    # Smith to answer from, so the owner's sentence WAS the whole report.
    # The application now reports its own failures and its own slow responses
    # into its incident ledger, and these two read it back. Neither needs a
    # field — a person saying "it crashed" is telling you they do not know
    # what crashed, and asking them would be the whole problem again.
    "explain_crash": set(),
    "explain_slowness": set(),
    # A copy of the whole thing — records AND the definition — that the owner
    # keeps. Needs nothing; there is only ever one application to copy.
    "back_up": set(),
    "save_as_template": set(),
    # Where this app's templates stand, and sending one for review — the
    # Templates page's status and its Submit for review, from the chat.
    "template_status": set(),
    "submit_template": set(),
    # THE ASKS THAT REACH NOTHING, GIVEN SOMEWHERE TO LAND. Each of these is a
    # thing people ask for that Smith genuinely cannot do. Without a verb they
    # were classified as whatever was nearest — "delete the Wards page" as a
    # control removal — or fell to "I did not recognise that", which is true
    # and useless. As verbs they are recognised, answered with the REASON, and
    # offered the nearest thing that does work. They change nothing.
    "rename_entity": {"entity", "new_value"},
    "change_field_type": {"entity", "field"},
    "edit_api": {"api"},
    "reorder": {"route"},
    "rebuild": set(),
    # THE APP AND ITS DEFINITION, BACK IN STEP. Needs nothing: it is always
    # this application, written out again from what it already says.
    "sync_app": set(),
    "refresh_sample_data": {"entity"},
    # WHAT A SCREEN HOLDS — its sections (`pages[].sections`): a list, the
    # panel a record opens in, tabs, dialogs. Changed in the definition and
    # carried through to the menu, the workflows, the code and the template
    # (`services.smith.screen_change`). `new_section` and `set` are objects
    # of a section's settings; `section` names one by its label.
    "add_section": {"route", "new_section"},
    "edit_section": {"route", "section", "set"},
    "remove_section": {"route", "section"},
    "reorder_sections": {"route", "order"},
    "move_section": {"route", "section", "to_route"},
    "merge_screens": {"route", "from_route"},
    "split_section": {"route", "section"},
}

#: A section's settings, in the words the screen verbs' help uses.
SECTION_SETTINGS = (
    "A section's settings: `label`; `entity` (the record it shows); `shows` (list, board, calendar, "
    "map, record, summary or form); `placement` (main, tab, panel or dialog); `opensFrom` (for a "
    "panel or dialog, the section it opens from); `param` (the link that opens a panel on one "
    "record: `ticket` for `?ticket=<id>`); `addsHere` (records are added here); `live` (it "
    "refreshes by itself); `menuEntry` (a menu path, \"Support > Refunds\", that opens it); "
    "`actions` (what people do there, in their words — each gets a process if it has none); "
    "`roles` (the role names who alone see it; [] for everyone the screen is for)."
)

#: What each verb is for, in the words a model should recognise. Shown in the
#: tool description so the choice is made from a list rather than guessed.
VERB_HELP: dict[str, str] = {
    "rename": (
        "Change the wording of something that already exists. Needs the exact "
        "current text and what it should say instead."
    ),
    "remove": (
        "Take a control off a screen that exists — a button, a row action, a "
        "link: \"remove the delete button\". Needs the screen and the control's "
        "exact visible text. The screen stops declaring what the control did."
    ),
    "restyle": (
        "Change the application's COLOURS — its palette: \"change the theme "
        "colour to green\", \"make it darker\", \"warmer colours\". Re-decides "
        "the colour roles; every screen picks them up through the tokens. "
        "Colours ONLY: the frame (side rail, top bar, bottom dock, its tone, "
        "the sign-in layout), the fonts and the density are `write_section` "
        "on `designSystem`, and the screens' layout is `rewrite_pages` / "
        "`write_page_code` with `whole`. Needs the change in the user's words."
    ),
    "set_logo": (
        "Put the owner's LOGO in the application: \"put our logo in the "
        "corner\", \"use this as our logo\", \"here is our brand mark\". "
        "The image comes from the file attached to the message; there is no "
        "field for it and none can be invented. It renders in the rail's brand "
        "block on every screen, where the application's initial otherwise is. "
        "NOT restyle — that is colour, type and density, and it carries no image."
    ),
    "remove_logo": (
        "Take the owner\'s logo back OUT of the application: \"remove the logo\", "
        "\"drop our logo\", \"go back to no logo\". The rail shows the "
        "application\'s initial again. Needs nothing."
    ),
    "edit_navigation": (
        "Change the app's menu: \"put Master Data first\", \"call it Nurse "
        "Directory\", \"hide the registration page from the menu\", \"group "
        "these under Admin\", \"open on Master Data\". Needs the change in the "
        "user's words."
    ),
    "add_workflow": (
        "Add a business process: \"email the admin after a registration\", "
        "\"archive a nurse instead of deleting\". Declares the workflow, authors "
        "its steps against the node catalogue, and puts a control for it on the "
        "screen it starts from. Needs what it should do, in the user's words; "
        "the screen is optional."
    ),
    "edit_workflow": (
        "Change what an existing workflow does: \"when a nurse is registered, "
        "also notify the ward manager\". Re-authors its steps against the "
        "change; its name and inputs stay. Needs which workflow and what should "
        "be different."
    ),
    "remove_workflow": (
        "Retire a workflow and take its controls off every screen: \"remove the "
        "delete nurse workflow\". Needs which workflow."
    ),
    "set_schedule": (
        "Run a process on the clock: \"send the reminder every Monday at 9\", "
        "\"run the digest nightly at 6\", \"check for overdue invoices every "
        "hour\". Sets when (a cron the engine keeps, in the application's "
        "zone). Needs which process and the cadence in the user's words."
    ),
    "pause_schedule": (
        "Stop a scheduled process until it is resumed: \"pause the nightly "
        "digest\", \"stop sending the reminders for now\". Needs which process."
    ),
    "resume_schedule": (
        "Start a paused schedule again: \"resume the reminders\". Needs which process."
    ),
    "set_deadline": (
        "How long a person has for a step of a process, and who gets it when "
        "they are late: \"approvals not done in 2 days go to the manager\", "
        "\"give reviewers 4 hours\". Needs which process and the deadline in "
        "the user's words."
    ),
    "run_now": (
        "Run a scheduled process right now, on a copy of the data, and say what "
        "happened: \"run the digest now\", \"fire the reminder\". Needs which process."
    ),
    "add_webhook": (
        "Let an outside system call the application: \"let Shopify tell the app "
        "when an order is paid\", \"accept payment.succeeded from Stripe\". Gives the "
        "address to call, the header it signs with and the NAME of the secret to set. "
        "Needs which system and what it tells the app."
    ),
    "connect_domain": (
        "Put the published app on the owner's own domain or subdomain: \"put it on "
        "app.acme.com\", \"use our domain acme.com\", \"make portal.acme.com the main "
        "address\". Says the DNS records to add and watches until it is live; never "
        "asks for a key. Needs the address."
    ),
    "remove_domain": (
        "Stop the app answering at one of its own addresses: \"remove app.acme.com\", "
        "\"drop the old domain\". Needs the address."
    ),
    "domain_status": (
        "Where the app's own addresses stand, checked now: \"is my domain working?\", "
        "\"where do I point my DNS?\", \"is app.acme.com live yet?\". The address is "
        "optional; without one, every address the app has."
    ),
    "add_dns_records": (
        "Write an own address's DNS records at the DNS account the organisation "
        "connected (Cloudflare, Route 53, GoDaddy): \"add the DNS records for me\", "
        "\"set up the DNS for app.acme.com\", \"yes, replace the old record\". With no account "
        "connected, answers with a one-click approval link at the provider where it offers one. Never "
        "replaces mail records; asks before replacing anything else. The address is "
        "optional; without one, every own address still waiting."
    ),
    "give_organisations_addresses": (
        "Give each organisation of an app of several organisations its own address "
        "under a domain the owner holds: \"give each organisation its own address under "
        "clinicapp.com\", \"each clinic gets its own subdomain\", \"keep sign-in separate per "
        "organisation\". `domain` is the domain; sign-in is shared across the addresses "
        "unless asked otherwise."
    ),
    "rename_app_address": (
        "Rename the free address the platform gives the app (<name>.apps.tentoro.ai): "
        "\"call our address aqua\", \"rename our tentoro address to clinic-hub\". "
        "`domain` is the new name before the dot. Not for the owner's own domain."
    ),
    "add_organisation": (
        "Add an organisation to an application that serves several: \"add an "
        "organisation called Northside Clinic\". Needs its name."
    ),
    "move_login": (
        "Put a login in an organisation, with a role there: \"move "
        "dave@clinic.com to Northside as a Nurse\". Needs the email and the "
        "organisation; the role is optional."
    ),
    "set_sign_in_method": (
        "Change the ways people sign in: \"sign in by magic link only\", \"turn "
        "passwords off\", \"turn on magic links as well\", \"passwords only\". A "
        "change that leaves nobody a way in is refused. Connecting an identity "
        "provider (Microsoft, Google, LinkedIn, Okta, OpenID Connect, SAML) is connect_service."
    ),
    "map_sso_roles": (
        "Which role a person signing in through the organisation's provider "
        "gets, by their group: \"people in the Finance group are Accountants, "
        "everyone else is a Viewer\". Needs at least one group or a default."
    ),
    "restrict_sign_in_domains": (
        "Whose email domains may sign in through a provider: \"only @acme.com "
        "may sign in\", \"anyone may sign in\". Needs the domains, or that "
        "anyone may."
    ),
    "design_email": (
        "How the application's emails look, without code: the colours, logo "
        "header, buttons and footer every email shares; what one kind of email "
        "(an invitation, a sign-in code, a notification, the workflow emails) "
        "says and shows around the words it is sent with; or a new design that "
        "chosen workflow email steps use. The words themselves stay the email "
        "step's. Needs what should change."
    ),
    "remove_sign_in_provider": (
        "Stop offering one identity provider on the sign-in screen: \"stop "
        "offering LinkedIn sign-in\", \"remove the Okta sign-in\". Needs which "
        "provider when there are several. Refused when it is the only way in."
    ),
    "set_sign_up_rule": (
        "What happens when someone new signs in through a provider: their account "
        "is made then, with a starting role (\"new people who sign in with Google "
        "start as a Viewer\"), or only people already invited may sign in "
        "(\"only invited people may sign in with Microsoft\"). Needs which, and "
        "the role when accounts are made."
    ),
    "edit_seo": (
        "How the application appears in search and when a link to it is shared: \"keep the app out of "
        "Google\", \"title the Products page 'All products'\", \"the app's description is '...'\", "
        "\"titles look like '%s | Acme'\", \"the Google verification code is abc123\", \"add Google "
        "Analytics G-ABC123\", \"the shared picture is https://...\". Needs the change in the user's words."
    ),
    "edit_mobile": (
        "How the application behaves on a phone: \"make it installable\", \"turn "
        "on push notifications\", \"portrait only\", \"full screen\", \"a store "
        "wrapper with bundle id com.acme.app\". Needs which of these."
    ),
    "test_notification": (
        "Send a test push notification to a person's subscribed devices: \"send "
        "me a test notification\", \"send a test notification to dave@acme.com\". "
        "Says how many devices were reached, or that none is subscribed."
    ),
    "refund": (
        "Refund a payment through the payment service: \"refund order 1234\", "
        "\"give the customer their money back for booking 88\". Runs the "
        "application's refund process on a copy and says what it did. Needs "
        "which payment or record."
    ),
    "set_currency": (
        "The currency money is kept and shown in: \"prices are in dirhams\", "
        "\"use GBP\". Needs the currency."
    ),
    "set_up_payments": (
        "How the application takes money, through the organisation's own payment "
        "gateways (Settings → Integrations → Payments): \"take payments through Razorpay\", \"add "
        "a Pro plan at 499 rupees a month\", \"members must subscribe to use it\", "
        "\"stop taking payments\". One-time payments, subscriptions with their "
        "plans, or both; payers are routed to the right gateway by currency. Never "
        "takes a key in the chat. Needs what to change, in the user's words."
    ),
    "show_audit": (
        "Read the audit trail: \"who changed the invoices yesterday\", \"what did "
        "Dave do on 2026-10-01\", \"show me the deletions\". Answers from the "
        "record: who, what, when, before and after. Needs what to look for, in "
        "the user's words."
    ),
    "export_audit": (
        "Export the whole audit trail as a file: \"export the audit trail\", "
        "\"give me the audit log for the auditors\"."
    ),
    "verify_audit": (
        "Check the audit trail is intact — every entry still chained to the one "
        "before: \"is the audit trail intact\", \"verify the record\"."
    ),
    "edit_audit": (
        "Change what is kept on the record: \"keep every change on the record\", "
        "\"keep the trail for seven years\", \"let the compliance officer read "
        "the audit trail\", \"require a reason to change an invoice\". Re-decides "
        "the audit policy. Needs the change in the user's words."
    ),
    "edit_access": (
        "Change who can do what: \"add a Ward Manager role\", \"only admins can "
        "delete a nurse\", \"make Master Data admin-only\", \"let anyone open "
        "registration without signing in\". Re-decides roles, permissions and "
        "screen access. Needs the change in the user's words."
    ),
    "add_login": (
        "Give a PERSON a login: \"set up a login for dave@clinic.com\", \"add "
        "my new receptionist\", \"my six staff need accounts\". The account is "
        "created with no password and a one-time setup link the person uses to "
        "choose their own — nobody is ever told someone else's password. Needs "
        "the email address they will sign in with; their name and the role "
        "they sign in as are optional. NOT edit_access, which changes what a "
        "role may do rather than who exists."
    ),
    "remove_login": (
        "Stop a PERSON signing in: \"remove Dave's login\", \"Sarah has left\", "
        "\"take away dave@clinic.com's access\". The account is deactivated, "
        "not deleted — the records they created still point at it. Needs who, "
        "by email or the name they were added under."
    ),
    "reset_login": (
        "Give a PERSON a way back in: \"reset Dave's password\", \"Sarah is "
        "locked out\", \"send dave@clinic.com a new password link\". Their old "
        "password stops working and they get a one-time link to choose a new "
        "one. Needs who, by email or the name they were added under."
    ),
    "add_rule": (
        "Add a business rule: \"years of experience cannot exceed 60\", \"a nurse "
        "needs at least one speciality\". Authored against the entities and "
        "projected so it fires on the form. Needs the rule in the user's words."
    ),
    "edit_rule": (
        "Change an existing business rule. Needs which rule and what should be "
        "different."
    ),
    "remove_rule": ("Retire a business rule. Needs which rule."),
    "link_rule": (
        "Connect a business rule to a workflow, or make a workflow follow a rule: \"link the "
        "<rule> to the <workflow> workflow\", \"make <workflow> check the <rule>\", \"use the "
        "<rule> in <workflow>\". A rule is checked AUTOMATICALLY by every workflow step "
        "that saves its record, so it is often linked already — that is said, with the step; a workflow's "
        "own older check that does not match is shown to the person and kept, and it is replaced by the "
        "rule only when the person says so in their own message (\"replace the old check…\"); otherwise the rule becomes an extra "
        "check step at the start of the workflow. NOT a question about where a rule is used (read "
        "`rule_links` and answer). Needs the rule and the workflow."
    ),
    "unlink_rule": (
        "Take a rule's extra check step out of a workflow: \"stop checking the <rule> in <workflow>\", "
        "\"remove the rule step from <workflow>\". The automatic check when the workflow saves the record "
        "stays while the rule is on (that is said). Needs the rule and the workflow."
    ),
    "add_entity": (
        "Add a NEW ENTITY to the data model: \"add a Ward entity with a name and "
        "a capacity\". Declares it, authors its fields, projects the data layer. "
        "NOT add_field (that is one column on an existing entity). Needs the "
        "entity in the user's words."
    ),
    "remove_entity": (
        "Retire an entity and everything standing on it — its screens, its "
        "workflows, its relationships. Needs which entity."
    ),
    "rename_field": (
        "Rename a field of an entity everywhere it is used — columns, forms, "
        "bindings, workflows, rules. Needs the entity, the field and the new name."
    ),
    "remove_field": (
        "Remove a field from an entity and from every screen, workflow and rule "
        "that used it. Needs the entity and the field."
    ),
    "add_requirement": ("Record a new requirement in the user's words. Nothing implements it until asked."),
    "edit_requirement": (
        "Restate an existing requirement; the screens, workflows and rules that "
        "cite it are re-authored against the new wording. Needs which "
        "requirement and what it should say."
    ),
    "remove_requirement": ("Retire a requirement. Needs which one."),
    "edit_product": (
        "Change what the application is called or is for: its name, "
        "description, objectives, terminology, personas, language. Needs the "
        "change in the user's words."
    ),
    "add_api": ("Declare an API endpoint: \"an endpoint that lists wards\". Needs it in the user's words."),
    "remove_api": ("Retire an endpoint. Needs which one (method and path, or id)."),
    "add_integration": (
        "WRITE DOWN an outside service without wiring it up: \"make a note "
        "that we use Stripe for payments\". Records the NAMES of the secrets "
        "it needs, never their values, and says plainly that nothing is "
        "connected. Needs it in the user's words. NOT connect_service, which "
        "makes the application actually talk to it."
    ),
    "remove_integration": ("Retire an integration. Needs which one."),
    "connect_service": (
        "Make the application actually talk to an outside service: \"connect "
        "it to our Outlook\", \"send the emails through our own account\", "
        "\"send email through SendGrid\", \"connect it to Xero\". "
        "Outbound email has an adapter and is "
        "connected for real — the service is recorded, the app sends through "
        "it, and the owner sets the key on the platform, never here. Anything "
        "else is answered with why it cannot be connected and the nearest "
        "thing that works. Needs the service in the user's words. NOT "
        "add_integration, which only writes the service down."
    ),
    "compose_route": (
        "Build or rebuild the screen at a route — when a route renders "
        "nothing, or the user wants it laid out again from scratch. For a NEW "
        "screen about one kind of record (a list of areas, a screen to manage "
        "suppliers), also pass `entity`: that record's name — its add, edit and "
        "delete are then declared as workflows the screen can call."
    ),
    "add_widgets": (
        "Add named sections or widgets to a screen that exists: "
        '"put upcoming sessions and quorum status on the dashboard". NOT for a '
        "new data-model field — that is add_field."
    ),
    "remove_page": (
        "Take a whole SCREEN out of the application: \"delete the Wards page\", "
        "\"remove the reports screen\". Its route stops resolving, it leaves the "
        "menu, and every link to it comes off the screens that had one. The "
        "screen is retired rather than deleted, so undo brings it back. NOT "
        "`remove`, which takes one control off a screen that stays. Needs the "
        "route."
    ),
    "add_field": (
        "Add ONE NEW field/attribute to an existing entity's DATA MODEL: "
        '"add a discount field to offers", "give tasks a due date". This is '
        "the verb whenever the ask introduces a new field on an entity, EVEN "
        "IF it also says \"and show it on <page>\" — the column must exist "
        "before any page can show it, and add_widgets/compose_route cannot "
        "create a column. Needs the entity name and the field ({name, type}). "
        "Displaying the field is a separate later edit_page turn."
    ),
    "connect_figma": (
        "Attach a Figma design as evidence for the application: \"use this "
        "Figma design <url>\". Another link adds another design beside the "
        "ones already connected; the same link again refreshes it, and carries "
        "on a read that was cut off. Needs the design URL and the NAME of the "
        "environment variable holding the Figma token — never the token. Smith then asks whether the design is the specification or a reference."
    ),
    "connect_uxpilot": (
        "Attach a UX Pilot page as evidence for the application: \"use this "
        "UX Pilot page <id or url>\". Needs the page and the NAME of the "
        "environment variable holding the UX Pilot API key — never the key. "
        "Smith then asks whether the design is the specification or a reference."
    ),
    "disconnect_design": (
        "Stop building screens from the connected Figma or UX Pilot design: "
        "\"disconnect the Figma design\", \"drop the design\", \"compose the "
        "pages from components instead\", \"disconnect FIGMA-002\". The design "
        "record is removed (one of several, when the words name it), no page "
        "names its frames any more, and those screens are composed from the "
        "component library. The requirements, entities and rules are untouched."
    ),
    "rename_entity": (
        "They want a whole KIND OF RECORD called something else everywhere: "
        "\"call nurses colleagues\", \"rename the Ward record to Unit\". "
        "The data model is re-decided with the new name; pages and processes that still say the old one are reported to follow up. Needs the record and the new name. NOT rename_field, "
        "which is one box on a record."
    ),
    "change_field_type": (
        "They want an existing box to hold a different KIND of value: \"make "
        "the phone number a number instead of text\", \"the date should be a "
        "date, not free text\". The field is re-authored with the new type and the migration says what carries across. Needs the record and the box."
    ),
    "edit_api": (
        "They want an existing endpoint CHANGED rather than added or removed: "
        "\"make that endpoint take a date range\". The endpoint is re-decided by the API author. Needs "
        "which endpoint."
    ),
    "reorder": (
        "They want things MOVED AROUND on a screen that already exists: "
        "\"move the chart above the table\", \"put the search at the top\". "
        "Nothing rearranges a composed screen. Needs the screen."
    ),
    "write_guide": (
        "Write the short guide the owner gives their staff: \"write me a "
        "one-page guide for the team\", \"something I can hand to the staff\", "
        "\"how do I explain this to my team?\". One page, per role, in the "
        "words of the people who will use it — derived from the screens that "
        "actually built, and saved as a file at the top of the application so "
        "it can be printed and handed on. Changes nothing about the "
        "application. Needs nothing."
    ),
    "explain_crash": (
        "Something in the RUNNING application broke and they are telling "
        "you: \"it crashed\", \"the app crashed\", \"I got an error\", "
        "\"it broke when I clicked save\", \"something went wrong\". NOT "
        "a page that shows 404, \"not found\", or nothing: that is a page "
        "answering as written — its loader returned null, or the preview "
        "has no such record — and is a change to that page, not an incident "
        "(a tester's \"it's showing 404\" was answered with the crash "
        "ledger, 2026-09-26). I read "
        "what the application itself reported — what failed, where, how often "
        "and what it said — and offer the repair when the crash names one. "
        "Needs nothing: not knowing what broke is the reason they are asking."
    ),
    "explain_slowness": (
        "The running application is SLOW and they are telling you: \"it's "
        "really slow\", \"this takes forever\", \"why is it so slow\", "
        "\"loading takes ages\". I read what the application timed and say "
        "what has been taking too long, and I say plainly that I cannot make "
        "it faster on its own. Needs nothing."
    ),
    "save_as_template": (
        "Keep this application as a TEMPLATE the organisation can start new apps "
        "from: \"save this as a template\", \"make a template of this app\", "
        "\"I want to reuse this app later\". Saves its whole definition — screens, "
        "records, processes, rules, roles, look — to Templates as a private template, "
        "where anyone in the organisation can use it for the same app again or one like "
        "it; publishing it to everyone in the Templates Gallery is a separate review by "
        "Tentoro that the person starts from Templates. Takes an optional name in "
        "`new_value`; changes nothing in this application."
    ),
    "template_status": (
        "Where the organisation's TEMPLATES stand: \"is my template approved?\", \"is it in the "
        "gallery yet?\", \"what templates do we have?\", \"did Tentoro review it?\". Each template "
        "with its status (private, waiting for review, in the Gallery, sent back with the reviewer's "
        "note), version and how often it was used. Changes nothing. Needs nothing."
    ),
    "submit_template": (
        "Send this app's template to Tentoro for review, to be published in the Templates Gallery: "
        "\"submit my template for review\", \"publish the template to the gallery\", \"send it to "
        "Tentoro\". The newest template of this app that is not already waiting or published; the "
        "app's own page pictures are added first when it has none. Free unless they say otherwise. "
        "NOT save_as_template (that makes the template). Takes an optional template name in `new_value`."
    ),
    "back_up": (
        "A copy of the whole application the owner keeps: \"back it up "
        "somewhere\", \"what if I lose all this?\", \"can I take a backup?\". "
        "The records and the definition in one archive, downloaded now. Says "
        "plainly that nothing is scheduled and there is no restore button."
    ),
    "revert": (
        "Undo the last change: \"undo that\", \"undo\", \"put it back\", "
        "\"that was wrong, revert it\", \"go back\". The application is "
        "restored as it stood before the change and every projection is "
        "written out again. Said twice it goes back two changes. Needs "
        "nothing — it is always the most recent change."
    ),
    "import_data": (
        "Load the data they already have into the application: \"here's our "
        "customer spreadsheet, load it in\", \"import these suppliers\", "
        "\"can you put our existing bookings in\". The file is the one they "
        "attached. Needs only WHICH KIND OF RECORD it holds (\"customers\"). "
        "The first turn writes nothing — it says how many rows would land, "
        "how many would not and why, and which column becomes which field; "
        "the rows are loaded on a yes. A column the record has no field for "
        "is refused, not guessed at."
    ),
    "export_data": (
        "Give them their data back as a spreadsheet: \"can I get all this out "
        "as a spreadsheet?\", \"export the customers\", \"download the "
        "bookings\". Reads the records out of the "
        "application's own database and produces the file on this turn. "
        "`entity` narrows it to one kind of record; with none, every kind goes "
        "into one zip. A backup of records AND definition is `back_up`. Changes nothing — the "
        "application is untouched and there is nothing to undo."
    ),
    "rebuild": (
        "Regenerate the application from its definition. The honest answer "
        "when a change is larger than a single screen."
    ),
    "refresh_sample_data": (
        "Rewrite the sample records a record type starts with, when they are "
        "wrong: \"the sample areas pair Nepal with Uttar Pradesh\", \"make the "
        "demo products real ones\", \"the sample data should only be India and "
        "Sri Lanka\". Needs WHICH record type; `change` carries what they said. "
        "The examples are re-authored row by row and exactly the old sample "
        "rows in the running app are replaced; rows people entered stay."
    ),
    "sync_app": (
        "Bring the running application back in step with its definition: the "
        "definition already says what the person is asking for, but they report "
        "the application does not show it — \"I still can't see it in the "
        "menu\", \"I made it public and it still asks me to sign in\", \"it "
        "says it's there but it isn't\". Every file of the application is "
        "written out again from the definition, in seconds and with no model "
        "call, and what was out of step is named. Use it BEFORE concluding "
        "there is nothing to change, whenever what you read and what the person "
        "sees disagree. Needs nothing."
    ),
    "spend": (
        "What this application has cost to run: \"how much has this cost "
        "me?\", \"what has this spent so far\", \"show me the usage\", "
        "\"how many tokens has this burned\". Reads the usage ledger for "
        "this application and reports the model spend — building it, the "
        "changes since, and where it went. Says plainly that the figure is "
        "the platform's cost of running the models and not an invoice. Needs "
        "nothing, and changes nothing."
    ),
    "add_section": (
        "Add a PART to a screen that exists — a list, a tab, the panel a record opens in, a dialog: "
        "\"add a refunds tab to the support screen\", \"show the order's items in a panel\", \"a "
        "calendar of bookings on the front desk\", \"a dialog to add a note\". `new_section` is the "
        "section: at least its `label`, plus any of its settings, and `first`, or `after`/`before` "
        "another section, for where it goes. " + SECTION_SETTINGS + " Its actions get processes, "
        "the menu gets its entry, and the screen's code is changed to draw it. NOT a new screen "
        "(`compose_route`), NOT a chart (`add_widgets`)."
    ),
    "edit_section": (
        "Change a PART of a screen: rename it, show other records, show it as a board or a calendar "
        "or a map, make it a tab or a panel or a dialog or put it on the screen itself, open it from "
        "another list, let records be added there or not, make it live, put it in the menu or take "
        "it out (`menuEntry: \"\"`), give it actions or take them away (`actions`, or "
        "`add_actions`/`remove_actions`), show it only to some roles or to everyone again (`roles`, "
        "or `add_roles`/`remove_roles`). `section` names it; `set` holds only what changes. "
        + SECTION_SETTINGS
    ),
    "remove_section": (
        "Take a PART off a screen that stays: \"remove the refunds tab\", \"take the notes panel off "
        "the order screen\". The panels and dialogs that open from it go with it, its menu entries "
        "come off, and its processes are no longer started there (they are kept). NOT `remove_page` "
        "(the whole screen) and NOT `remove` (one button)."
    ),
    "reorder_sections": (
        "Change the ORDER of a screen's parts — which tab comes first, what sits on top: \"put "
        "Refunds first\", \"tabs in this order: Open, Waiting, Closed\". `order` lists sections by "
        "name; those not named keep their order after them. NOT `reorder` (moving controls around "
        "inside one part)."
    ),
    "move_section": (
        "MOVE a part of one screen to another: \"move the refunds tab to the finance screen\". It "
        "takes its panels and dialogs, its menu entries and its processes with it. Needs the screen "
        "it is on, the section, and `to_route`."
    ),
    "merge_screens": (
        "FOLD a whole screen into another, as its parts: \"put coupons and campaigns on one "
        "marketing screen\", \"merge the refunds page into support\". `route` is the screen that "
        "stays, `from_route` the one folded in; its sections become tabs, and its menu entries, "
        "links, processes and widgets follow. The folded-in screen's address stops answering."
    ),
    "split_section": (
        "Give a part of a screen a SCREEN OF ITS OWN: \"make refunds its own page\", \"take the "
        "calendar out into a separate screen\". It moves with its panels, dialogs and processes to a "
        "new route (`new_route`, or the screen's route plus its name), which gets a menu entry."
    ),
}


#: Sentences people actually typed, per verb — the examples the model is
#: shown beside each tool in the catalogue (`tools.render`). They lived in
#: the old classifier's prompt; there is no prompt now, so they live with the
#: verb. The phrasebook checks each is still quoted somewhere the model reads.
VERB_EXAMPLES: dict[str, tuple[str, ...]] = {
    'set_schedule': (
        'send the payment reminder every Monday at 9',
        'run the nightly digest at 6pm',
    ),
    'pause_schedule': (
        'pause the nightly digest',
        'stop the reminders for now',
    ),
    'resume_schedule': (
        'resume the reminders',
        'start the digest again',
    ),
    'set_deadline': (
        'approvals not done in 2 days go to the manager',
        'reviewers get 4 hours, then it goes to the admin',
    ),
    'run_now': (
        'run the digest now',
        'fire the payment reminder',
    ),
    'add_webhook': (
        'let Shopify tell the app when an order is paid',
        'accept payment.succeeded from Stripe',
    ),
    'connect_domain': (
        'put it on app.acme.com',
        'make portal.acme.com the main address',
    ),
    'remove_domain': (
        'remove app.acme.com',
    ),
    'domain_status': (
        'is my domain working?',
        'where do I point my DNS?',
    ),
    'rename_app_address': (
        'call our address aqua',
    ),
    'add_dns_records': (
        'add the DNS records for me',
    ),
    'give_organisations_addresses': (
        'give each organisation its own address under clinicapp.com',
    ),
    'add_organisation': (
        'add an organisation called Northside Clinic',
        'we have a new branch, Riverside',
    ),
    'move_login': (
        'move dave@clinic.com to Northside as a Nurse',
        'put sara@shop.com in the Riverside branch',
    ),
    'set_sign_in_method': (
        'sign in by magic link only',
        'turn passwords off',
    ),
    'map_sso_roles': (
        'people in the Finance group are Accountants, everyone else is a Viewer',
        'the Admins group signs in as Administrator',
    ),
    'restrict_sign_in_domains': (
        'only @acme.com may sign in',
        'anyone with a company Google account may sign in',
    ),
    'design_email': (
        'make our emails use our brand colours with the logo at the top',
        'add a button to the invitation email and a friendlier footer',
    ),
    'remove_sign_in_provider': (
        'stop offering LinkedIn sign-in',
        'remove the Okta sign-in',
    ),
    'set_sign_up_rule': (
        'only invited people may sign in with Microsoft',
        'new people who sign in with Google start as a Viewer',
    ),
    'edit_seo': (
        'keep the app out of google',
        "title the products page 'All products'",
    ),
    'edit_mobile': (
        'turn on push notifications',
        'the app should be portrait only on phones',
    ),
    'test_notification': (
        'send me a test notification',
        'send a test push to dave@acme.com',
    ),
    'refund': (
        'refund order 1234',
        'give the customer their money back for booking 88',
    ),
    'set_currency': (
        'prices are in dirhams',
        'use GBP',
    ),
    'set_up_payments': (
        'take payments through razorpay',
        'let people subscribe for 9 dollars a month',
    ),
    'show_audit': (
        'who changed the invoices yesterday',
        'show me the deletions',
    ),
    'export_audit': (
        'export the audit trail',
        'give me the audit log for the auditors',
    ),
    'verify_audit': (
        'is the audit trail intact',
        'verify the record',
    ),
    'edit_audit': (
        'keep every change on the record',
        'require a reason to change an invoice',
    ),
    'compose_route': (
        'The page is empty',
        'add a dashboard at /',
    ),
    'add_widgets': (
        'I cannot see fathersName on the registration page',
        'show phone on the nurse form',
    ),
    'remove': (
        'get rid of the export link',
    ),
    'add_field': (
        'customers need a phone number',
    ),
    'rename_field': (
        'rename yearsOfExperience to experienceYears',
    ),
    'remove_field': (
        'drop the location field from nurses',
    ),
    'remove_entity': (
        "we don't need the Department entity",
    ),
    'add_workflow': (
        'send a reminder every Monday',
    ),
    'edit_workflow': (
        'the delete should ask for a reason first',
    ),
    'remove_workflow': (
        'stop sending the welcome email',
    ),
    'edit_rule': (
        'raise the experience cap to 70',
    ),
    'restyle': (
        'change the theme colour from blue to green',
    ),
    'edit_product': (
        'call the app Nurse Roster',
        'it is for ward managers',
        'the interface should be in Arabic',
    ),
    'add_requirement': (
        'the app should also let a nurse mark herself unavailable',
    ),
    'remove_api': (
        'remove the export endpoint',
    ),
    'remove_integration': (
        'drop the Stripe integration',
    ),
    'write_guide': (
        'how do I explain this to the people using it?',
        'a cheat sheet for the drivers',
    ),
    'spend': (
        'what have I spent on this',
        'what did the build cost',
        'how many tokens has this used',
    ),
    'rebuild': (
        'rebuild everything',
        'generate the app',
    ),
    'refresh_sample_data': (
        'the sample areas are wrong, make them real India and Sri Lanka ones',
        'fix the demo data so each country has its own states',
    ),
    'sync_app': (
        'I still cannot see it in the menu',
        'it says it is public but it still asks me to sign in',
    ),
    'link_rule': (
        'link the deposit rule to the Book a room workflow',
        'make Approve leave check the days left rule',
    ),
    'unlink_rule': (
        'stop checking the late fee rule in Return a book',
    ),
    'save_as_template': (
        'save this app as a template',
        'I want to reuse this app later for another client',
    ),
    'template_status': (
        'is my template approved yet?',
        'what templates do we have?',
    ),
    'submit_template': (
        'submit my template for review',
        'publish the template to the gallery',
    ),
    'back_up': (
        'what happens if I lose all this?',
    ),
    'add_section': (
        'add a refunds tab to the support screen',
        'on the orders screen, open the order items in a panel when I click an order',
    ),
    'edit_section': (
        'only the team lead should see the refunds tab on the support screen',
        'show bookings on the front desk as a calendar instead of a list',
    ),
    'remove_section': (
        'take the notes tab off the customer screen',
    ),
    'reorder_sections': (
        'put the refunds tab first on the support screen',
    ),
    'move_section': (
        'move the refunds tab from support to the finance screen',
    ),
    'merge_screens': (
        'fold the campaigns page into the marketing screen',
    ),
    'split_section': (
        'make the refunds tab on support its own page',
    ),
}

DEFAULT_VERB = "rename"


def verb_of(understanding: dict) -> str:
    """The verb this understanding is asking for.

    Defaults to `rename` when unset, so an older caller — or a model that
    ignores the field — behaves exactly as before rather than falling into an
    unknown-verb branch it has never seen.
    """
    verb = str((understanding or {}).get("verb") or "").strip().lower()
    return verb or DEFAULT_VERB


def missing_fields(understanding: dict) -> list[str]:
    """Fields this verb needs and does not have.

    A list value counts as present when it is non-empty: `widgets` is the point
    of `add_widgets`, and an empty list is the request without its content.
    """
    verb = verb_of(understanding)
    required = REQUIRED_BY_VERB.get(verb)
    if required is None:
        return []                      # unknown verb: reported separately
    out = []
    for key in sorted(required):
        value = (understanding or {}).get(key)
        if isinstance(value, str):
            if not value.strip():
                out.append(key)
        elif isinstance(value, (list, tuple, dict)):
            # `field` arrives as `{}` when the model named none, and an empty
            # dict is not a field spec. Untreated it passed this gate and
            # reached the seam as "Nurse has no field ''" — the same silence
            # `widgets: []` is checked for one line up.
            if not value:
                out.append(key)
        elif value is None:
            out.append(key)
    return out


def is_known(understanding: dict) -> bool:
    return verb_of(understanding) in REQUIRED_BY_VERB
