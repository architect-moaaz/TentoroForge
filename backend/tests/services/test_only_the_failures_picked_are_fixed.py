"""Fix some of what broke: "Fix these" opens a list, "Fix only: web:move-a-task; page:/boards" fixes just those, the cost is shown first,
a name that is not in the last check fixes nothing, and what was not picked stays on the list."""
from __future__ import annotations

import inspect

from services.blueprint import journey_fix as jf

FAILED = [
    {"target": "web", "slug": "move-a-task", "name": "Move a task", "step": "click Move", "failure": "Timeout 5000ms exceeded"},
    {"target": "phone", "slug": "move-a-task", "name": "Move a task", "step": "tap Move", "failure": "no such button"},
    {"target": "page", "slug": "/boards", "name": "/boards", "step": "500", "failure": "500 on /boards"},
]


def test_each_failure_has_a_key_and_the_cost_is_shown():
    c = jf.choices(FAILED)
    assert [f["key"] for f in c["failures"]] == ["web:move-a-task", "phone:move-a-task", "page:/boards"]
    assert c["each_usd"] == jf.FIRST_CALL_ESTIMATE_USD and c["most_each_usd"] == round(jf.FIRST_CALL_ESTIMATE_USD * jf.MAX_TRIES, 2)


def test_the_picked_failures_are_the_ones_chosen():
    chosen, unknown = jf.parse_choice("Fix only: web:move-a-task; page:/boards", FAILED)
    assert [jf.key_of(f) for f in chosen] == ["web:move-a-task", "page:/boards"] and unknown == []


def test_a_key_not_in_the_last_check_is_returned_and_not_guessed():
    chosen, unknown = jf.parse_choice("Fix only: web:fly-a-kite; phone:move-a-task.", FAILED)
    assert unknown == ["web:fly-a-kite"] and [jf.key_of(f) for f in chosen] == ["phone:move-a-task"]


def test_a_message_that_is_not_fix_only_is_not_read_as_one():
    assert jf.parse_choice("Fix these", FAILED) is None


def test_the_chat_takes_fix_only_as_a_consent_and_keeps_what_was_not_picked():
    from routers import blueprint_generate as bg
    assert bg._is_fix_consent("Fix these") and bg._is_fix_consent("Fix only: web:move-a-task")
    assert not bg._is_fix_consent("Fix my life")
    src = inspect.getsource(bg)
    assert "skipped" in inspect.getsource(bg._run_fix_review_locked) and "/verify-failures" in src
    assert "list(outcome[\"left\"]) + list(skipped or [])" in src
    assert "message=req.message" in src


def test_nothing_is_fixed_when_a_name_is_unknown(tmp_path):
    from routers import blueprint_generate as bg
    jf.save(str(tmp_path), FAILED)
    said: list[tuple[str, dict]] = []
    bg._run_fix_review(str(tmp_path), str(tmp_path), emit=lambda k, d: said.append((k, d)), message="Fix only: web:nope")
    assert len(said) == 1 and "fixed nothing" in said[0][1]["text"] and "web:nope" in said[0][1]["text"]
    assert jf.load(str(tmp_path)) == FAILED                   # the list is untouched


def test_a_check_of_one_path_keeps_what_the_last_check_found_elsewhere():
    now = []                                                   # the one path passed
    kept = jf.merge(FAILED, now, journeys=True, only=["update-profile"], pages=False)
    assert kept == FAILED                                      # nothing was looked at again, nothing is forgotten


def test_a_failure_is_replaced_only_by_a_check_that_ran_it_again():
    still = [FAILED[0]]
    out = jf.merge(FAILED, still, journeys=True, only=["move-a-task"], pages=False)
    assert [jf.key_of(f) for f in out] == ["web:move-a-task", "page:/boards"]    # the phone one ran again and passed; the page was not run
    gone = jf.merge(FAILED, [], journeys=True, only=["move-a-task"], pages=False)       # both journeys ran, both passed
    assert [jf.key_of(f) for f in gone] == ["page:/boards"]
    page = jf.merge(FAILED, [], journeys=False, pages=True, routes=["/boards"])
    assert [jf.key_of(f) for f in page] == ["web:move-a-task", "phone:move-a-task"]


def test_a_full_check_replaces_the_whole_list():
    assert jf.merge(FAILED, [], journeys=True, only=None, pages=True, routes=None) == []


def test_the_chat_saves_the_merged_list():
    import inspect
    from routers import blueprint_generate as bg
    assert "journey_fix.merge(journey_fix.load(output_dir)" in inspect.getsource(bg._run_smith_review)
