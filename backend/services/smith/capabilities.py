"""What Smith can do, in one place, because it is answered in three.

"What can you do?" was answered by the model paraphrasing the verb list in
`understand_ask`'s prompt, and the unknown-verb reply ran the same thirty
entries together in one semicolon-separated sentence. Both listed the CHANGES
and nothing else, so two real capabilities never appeared: `verify & fix`,
which is offered by name the moment a build finishes, and the lifecycle
commands — `status`, `preview`, `export`, and publishing, which is refused.
Someone asking what Smith can do was told about thirty things it does to an
application and none of the things it does WITH one.

GROUPED, AND THE GROUPING IS CHECKED. Thirty bullets is a wall; the groups
below are the ones the catalogue uses, which is how a person thinks about
them. Each names the verbs it covers, and a test asserts those cover
`REQUIRED_BY_VERB` exactly — so a verb added without a home fails rather than
going quietly unmentioned, which is the defect this module exists for.
"""

from __future__ import annotations

from services.smith.verbs import REQUIRED_BY_VERB

#: (heading, what it covers in plain words, the verbs it accounts for)
GROUPS: tuple[tuple[str, str, frozenset[str]], ...] = (
    ("The screens",
     "Build a screen that isn't there, lay one out again, add a section to "
     "one, change the words on something, take a control off, or remove a "
     "whole screen.",
     frozenset({"compose_route", "add_widgets", "rename", "remove",
                "remove_page"})),
    ("What a screen holds",
     "Add a tab, a list, a panel or a dialog to a screen; change one — what it "
     "shows, how, where it sits, who sees it, what people do there; take one "
     "off, put them in another order, move one to another screen, fold two "
     "screens into one, or give a part a screen of its own.",
     frozenset({"add_section", "edit_section", "remove_section", "reorder_sections",
                "move_section", "merge_screens", "split_section"})),
    ("What it keeps",
     "Add a box to a kind of record, rename or remove one everywhere it is "
     "used, or add and retire a whole kind of record.",
     frozenset({"add_field", "rename_field", "remove_field",
                "add_entity", "remove_entity", "rename_entity", "change_field_type"})),
    ("What it does by itself",
     "Add, change or stop a process — an email after a registration, an "
     "archive instead of a delete, a reminder on a timer — and when it runs: "
     "on a schedule, paused, now, with a deadline that hands a late task on.",
     frozenset({"add_workflow", "edit_workflow", "remove_workflow",
                "set_schedule", "pause_schedule", "resume_schedule", "set_deadline", "run_now"})),
    ("What it will not let people do",
     "Add, change or drop a rule that stops a record being saved — and tell you which "
     "workflows use each rule, or make a workflow check one.",
     frozenset({"add_rule", "edit_rule", "remove_rule", "link_rule", "unlink_rule"})),
    ("Who is allowed to do what",
     "Roles, permissions, and which screens each kind of person can open.",
     frozenset({"edit_access", "show_audit", "export_audit", "verify_audit", "edit_audit"})),
    ("The people who log in",
     "Give someone a login, take one away, or send someone a fresh link when "
     "they are locked out. Each person sets their own password — I never see "
     "one, and never tell you anyone else's.",
     frozenset({"add_login", "remove_login", "reset_login", "add_organisation", "move_login",
                "set_sign_in_method", "map_sso_roles", "restrict_sign_in_domains",
                "remove_sign_in_provider", "set_sign_up_rule"})),
    ("How it looks",
     "The colours, type and density of the whole application, the menu down "
     "the side, and your own logo in the corner of every screen — attach the "
     "image and ask.",
     frozenset({"restyle", "edit_navigation", "set_logo", "remove_logo", "edit_mobile", "test_notification", "edit_seo",
                "design_email"})),
    ("What it is, and what it talks to",
     "Its name and purpose, requirements written down for later, and API "
     "endpoints. Outside services: I connect the email for real — you name "
     "the service, set its key once on the platform, and the app sends "
     "through it — and anything I have no adapter for I write down with the "
     "names of the secrets it would need, and say so every time rather than "
     "letting it look connected.",
     frozenset({"edit_product", "add_requirement", "edit_requirement",
                "remove_requirement", "add_api", "edit_api", "remove_api",
                "add_integration", "remove_integration", "connect_service", "add_webhook", "refund", "set_currency",
                "set_up_payments"})),
    ("Its own address",
     "Put the published app on your domain or a subdomain of it. I say the DNS "
     "record to add, watch until it answers with a valid certificate, and move "
     "sign-in and links to it; ask me where it stands any time. With your DNS "
     "account connected I add the records myself. I rename the free "
     "address the platform gives it too, and give each organisation its own "
     "address. The same as App settings → Domains.",
     frozenset({"connect_domain", "remove_domain", "domain_status", "rename_app_address", "add_dns_records",
                "give_organisations_addresses"})),
    ("Your own data",
     "Load the records you already have — attach a spreadsheet and say which "
     "records it holds. I say how many rows would land and which column "
     "becomes which field before anything is written, and a column your "
     "records have no field for is reported rather than guessed at. It goes "
     "out the same way: ask for a spreadsheet of any kind of record, or for a "
     "backup of everything, and you get the file.",
     frozenset({"import_data", "export_data"})),
    ("A design somebody gave you",
     "Build the screens from a Figma or UX Pilot file, or unhook it and "
     "compose them from the component library instead.",
     frozenset({"connect_figma", "connect_uxpilot", "disconnect_design"})),
    ("Asks I answer but cannot serve",
     "Moving things around on a screen that is laid out from a tree. I say "
     "why, and offer the nearest thing that does work.",
     frozenset({"reorder"})),
    ("When it goes wrong in front of somebody",
     "Tell me it crashed or that it is slow, and I will tell you what the "
     "running application reported — what failed, where, how often, and what "
     "it said — and offer the repair where the failure names one.",
     frozenset({"explain_crash", "explain_slowness"})),
    ("Keeping a copy",
     "A backup: every record the application holds together with the "
     "definition they belong to, in one archive you keep. Taken when you ask; "
     "nothing is scheduled and nothing puts them back for you.",
     frozenset({"back_up"})),
    ("Reusing it as a template",
     "Save the whole application — screens, records, processes, rules, roles "
     "and look — to Templates, so a new app can start from it: the exact same "
     "app again, or one like it for another purpose — send it to Tentoro for review "
     "for the Templates Gallery, and tell you where each template stands.",
     frozenset({"save_as_template", "template_status", "submit_template"})),
    ("Putting it back",
     "Undo the last change — the application returns to how it stood before "
     "it, and saying it again goes back another. Nothing is deleted: the undo "
     "is recorded too, so it can itself be undone.",
     frozenset({"revert"})),
    ("Something to hand your staff",
     "Write the one-page guide the people who will use this need on their "
     "first morning — what each kind of person sees, and what they do with "
     "it. Written from the screens that actually built, and saved in the "
     "application so you can print it or pass the file on.",
     frozenset({"write_guide"})),
    ("The whole application",
     "Regenerate it from its definition, or — when it shows something other "
     "than what it says — write it out again so the two agree.",
     frozenset({"rebuild", "sync_app"})),
    ("The sample records",
     "Rewrite the records a kind of data starts with when they are wrong or "
     "out of scope; the rows people entered are left as they are.",
     frozenset({"refresh_sample_data"})),
    ("What it has cost to run",
     "Ask what building it spent and what the changes since have spent. The "
     "figure is what the models cost to run, never a bill.",
     frozenset({"spend"})),
)

#: The things Smith does WITH an application rather than TO it. Not verbs:
#: they are commands and one of them is a refusal, which is why they were
#: missing from a list built out of the verb table.
COMMANDS: tuple[tuple[str, str], ...] = (
    ("`status`", "where this application is up to, and what is still open."),
    ("`preview`", "where to look at it, once it is built."),
    ("`verify & fix`",
     "after a build, I read every page as it renders — is it laid out well, "
     "does it match what you asked for, do the buttons and links work — and "
     "re-compose anything that is off."),
    # SAID APART FROM THE RECORDS, because `export` has meant the SOURCE here
    # since before there were records to confuse it with — and an owner who
    # types "export" means their data. The two are one line apart in this
    # list so nobody has to discover the difference by getting the wrong file.
    ("`export`", "take the SOURCE away as a zip, or push it to a repository — "
                 "the application itself, not what it holds. For the records, "
                 "ask for a spreadsheet or a backup."),
)


#: Said last, because both are things a person asks for and does not get here.
LIMITS = (
    "Building runs from the **Approve and build** card above, not from a "
    "typed sentence — that card is what approves the definition it builds.",
    "Publishing is never done from this box: it puts the application on the "
    "internet under your account and needs credentials and a deliberate "
    "go-ahead.",
)


def summary() -> str:
    """Everything Smith can do, as markdown for the chat bubble."""
    lines = ["I can change any part of this application, and run it through "
             "its lifecycle."]
    for heading, said, _verbs in GROUPS:
        lines += ["", f"**{heading}**", said]
    lines += ["", "**Getting it built, looked at and out**"]
    lines += [f"- {name} — {said}" for name, said in COMMANDS]
    lines += [""] + [f"- {limit}" for limit in LIMITS]
    return "\n".join(lines)


#: An example is only useful as a chip if clicking it SAYS something Smith can
#: route — so the chip labels are the quoted examples inside `VERB_HELP`,
#: which are written in a user's words and classify back to their own verb.
_EXAMPLE = __import__("re").compile(r"[\"“]([^\"“”]{8,70})[\"”]")


def verbs_covered() -> frozenset[str]:
    """Every verb the groups account for — compared against the verb table."""
    out: set[str] = set()
    for _heading, _said, verbs in GROUPS:
        out |= verbs
    return frozenset(out)


def unaccounted() -> frozenset[str]:
    """Verbs no group mentions. Empty, or the list is lying by omission."""
    return frozenset(REQUIRED_BY_VERB) - verbs_covered()


__all__ = ["GROUPS", "COMMANDS", "LIMITS", "summary", "verbs_covered", "unaccounted"]
