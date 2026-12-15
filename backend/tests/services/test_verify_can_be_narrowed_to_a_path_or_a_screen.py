"""Verify & fix on PART of an app: "Verify only the paths: Move a task" walks that one journey, "Verify only the screens: /boards" opens that
page and walks the paths through it, and a name that matches nothing runs nothing and says so."""
from __future__ import annotations

from services.blueprint import verify_choices
from services.blueprint.verify_choices import choices, parse

DOC = {
    "roles": [{"id": "ROLE-001", "name": "Owner"}],
    "pages": [
        {"id": "PAGE-001", "route": "/boards", "name": "Boards"},
        {"id": "PAGE-002", "route": "/boards/new", "name": "New board"},
        {"id": "PAGE-003", "route": "/account", "name": "Account", "status": "ACTIVE"},
        {"id": "PAGE-004", "route": "/old", "name": "Old", "status": "DEPRECATED"},
    ],
    "flows": [
        {"id": "J-1", "name": "Create a board", "role": "ROLE-001", "steps": [
            {"page": "PAGE-001"}, {"page": "PAGE-002"}]},
        {"id": "J-2", "name": "Move a task", "role": "ROLE-001", "steps": [{"page": "PAGE-001"}]},
        {"id": "J-3", "name": "Update profile", "role": "ROLE-001", "steps": [{"page": "PAGE-003"}]},
    ],
}


def test_what_can_be_picked_is_every_path_and_every_live_screen():
    c = choices(DOC)
    assert [p["slug"] for p in c["paths"]] == ["create-a-board", "move-a-task", "update-profile"]
    assert c["paths"][0]["screens"] == ["/boards", "/boards/new"] and c["paths"][0]["role"] == "Owner"
    assert [s["route"] for s in c["screens"]] == ["/boards", "/boards/new", "/account"]        # the deprecated one is not offered


def test_a_path_is_walked_by_its_journey_and_the_pages_are_not_opened():
    s = parse("Verify only the paths: Move a task", DOC)
    assert s.only == ["move-a-task"] and s.routes == [] and s.pages is False and s.unknown == []


def test_more_than_one_path_may_be_named():
    s = parse("Verify only the paths: Move a task; Update profile.", DOC)
    assert s.only == ["move-a-task", "update-profile"] and s.paths == ["Move a task", "Update profile"]


def test_a_screen_is_opened_and_the_paths_through_it_are_walked():
    s = parse("Verify only the screens: /boards", DOC)
    assert s.routes == ["/boards"] and s.pages is True
    assert s.only == ["create-a-board", "move-a-task"]          # the two paths that pass through it


def test_a_screen_may_be_named_by_its_name_and_a_path_by_its_slug():
    s = parse("Verify only the screens: Account. Verify only the paths: move-a-task", DOC)
    assert s.routes == ["/account"] and set(s.only) == {"update-profile", "move-a-task"}


def test_a_name_that_matches_nothing_is_said_and_nothing_is_guessed():
    s = parse("Verify only the paths: Fly a kite; Move a task", DOC)
    assert s.unknown == ["Fly a kite"]
    assert parse("Verify only the screens: /nowhere", DOC).unknown == ["/nowhere"]


def test_a_message_that_names_nothing_is_not_a_narrowed_verify():
    assert parse("Verify", DOC) is None
    assert parse("Verify only the current page: /boards", DOC) is None            # that one has its own reading


def test_the_runner_hands_the_slugs_to_both_journey_walkers():
    import inspect
    from services.blueprint import verify_run
    src = inspect.getsource(verify_run.verify_app)
    assert "only=only" in src and src.count("only=only") == 2
    assert "only" in inspect.signature(verify_run.verify_app).parameters


def test_the_chat_runs_a_narrowed_verify_and_refuses_an_unknown_name():
    import inspect
    from routers import blueprint_generate as bg
    src = inspect.getsource(bg)
    assert "verify_choices.parse(req.message, svc.doc)" in src and "so I ran nothing" in src
    assert "/verify-choices" in src
    assert bg._is_verify_consent("Verify only the paths: Move a task")
    assert bg._is_verify_consent("Verify only the screens: /boards")


def test_the_module_reads_nothing_from_a_model():
    assert "anthropic" not in open(verify_choices.__file__, encoding="utf-8").read().lower()


def test_the_picker_is_offered_after_every_check_not_only_after_a_build():
    from routers import blueprint_generate as bg
    for options in (bg._VERIFY_OFFER_OPTIONS, bg._LOOK_OPTIONS, bg._FIX_OPTIONS):
        assert bg.VERIFY_PICK_OPTION in options and options[-1] == "Not now"


def test_a_typo_is_offered_back_as_the_closest_name_and_not_run():
    s = parse("Verify only the paths: Update Profil", DOC)
    assert s.unknown == ["Update Profil"] and s.only == []
    assert s.suggest == ["Verify only the paths: Update profile"] or s.suggest == ["Verify only the paths: Update Profile"]
    s2 = parse("Verify only the screens: /acount", DOC)
    assert s2.suggest and s2.suggest[0].startswith("Verify only the screens:") and "/account" in s2.suggest[0]
    assert parse("Verify only the paths: Fly a kite", DOC).suggest == []              # nothing close: no guess


def test_a_suggestion_is_itself_a_message_that_runs():
    s = parse("Verify only the paths: Update Profil", DOC)
    again = parse(s.suggest[0], DOC)
    assert again.unknown == [] and again.only == ["update-profile"]


def test_asking_for_part_without_naming_it_opens_the_list():
    from services.blueprint.verify_choices import wants_list
    for m in ("verify only", "Verify only.", "test one flow", "verify a single path", "check only the screens:",
              "Verify only the paths", "pick what to verify", "test just one screen"):
        assert wants_list(m), m
    for m in ("verify", "Verify & fix", "Verify only the critical journeys.", "Verify only the current page: /boards",
              "Verify only the paths: Move a task", "Verify the whole application — every page"):
        assert not wants_list(m), m


def test_the_chat_answers_with_the_list_button_and_the_close_names():
    import inspect
    from routers import blueprint_generate as bg
    src = inspect.getsource(bg)
    assert "verify_choices.wants_list(req.message)" in src and 'part.suggest[:3] + [VERIFY_PICK_OPTION]' in src


def test_a_screen_no_path_passes_through_walks_no_journey():
    """`only=None` means every journey: a screen with no path through it must say journeys=False (code review, 2026-12-15)."""
    import inspect
    from routers import blueprint_generate as bg
    doc = {**DOC, "pages": DOC["pages"] + [{"id": "PAGE-009", "route": "/help", "name": "Help"}]}
    part = parse("Verify only the screens: /help", doc)
    assert part.routes == ["/help"] and part.only == [] and part.pages
    assert "journeys=bool(part.only)" in inspect.getsource(bg)
