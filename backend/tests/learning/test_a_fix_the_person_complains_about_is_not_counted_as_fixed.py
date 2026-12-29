"""Smith's fix rate: a change the person then says is still wrong is not a fix."""
from datetime import datetime, timedelta, timezone

from services.learning.measures import App, BuildRun, Message, baseline, smith_turns

T0 = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)


def at(m: int) -> datetime:
    return T0 + timedelta(minutes=m)


def test_fixed_unless_the_next_message_complains():
    edited = {"intent": "FIX", "edited_paths": ["src/a.tsx"]}
    app = App(key="a", runs=[BuildRun(at(-10), at(0))], messages=[
        Message(at(1), "user", "The total is wrong"),
        Message(at(2), "assistant", "Fixed", edited),
        Message(at(3), "user", "It is still wrong"),
        Message(at(4), "assistant", "Fixed now", edited),
        Message(at(5), "user", "Thanks, all good"),
        Message(at(6), "assistant", "Glad to help", {"intent": "SMITH"}),
    ])
    outcomes = [fixed for _t, fixed in smith_turns(app, at(-100), at(100))]
    assert outcomes == [False, True]
    assert baseline([app], [], since=at(-100), until=at(100)).smith_fix_rate == 0.5


def test_a_turn_that_changed_nothing_after_asking_for_a_fix_is_not_fixed():
    app = App(key="a", runs=[BuildRun(at(-10), at(0))], messages=[
        Message(at(1), "user", "The save button does nothing"),
        Message(at(2), "assistant", "Which save button?", {"intent": "SMITH", "question": "Which?"}),
    ])
    assert [f for _t, f in smith_turns(app, at(-100), at(100))] == [False]


def test_a_blueprint_commit_counts_as_a_change():
    app = App(key="a", runs=[BuildRun(at(-10), at(0))], commits=[at(2)], messages=[
        Message(at(1), "user", "Rename Users to Members"),
        Message(at(3), "assistant", "Renamed", {"intent": "SMITH"}),
    ])
    assert [f for _t, f in smith_turns(app, at(-100), at(100))] == [True]


def test_smiths_own_status_decides_and_an_open_question_waits():
    app = App(key="a", runs=[BuildRun(at(-10), at(0))], messages=[
        Message(at(1), "user", "The cart shows empty"),
        Message(at(2), "assistant", "Which cart?", {"status": "asked"}),
        Message(at(3), "user", "The one on the shop page"),
        Message(at(4), "assistant", "Fixed", {"status": "resolved"}),
        Message(at(5), "user", "The total is wrong"),
        Message(at(6), "assistant", "I could not", {"status": "failed"}),
    ])
    assert [f for _t, f in smith_turns(app, at(-100), at(100))] == [True, False]


def test_epoch_timestamps_are_read():
    from services.learning.measures import parse_at

    assert parse_at(1796245534.97).year == 2026
