"""Iterations to yes counts what Forge got wrong, not what the person changed their mind about."""
from datetime import datetime, timedelta, timezone

from services.learning.iteration_kinds import is_complaint, sort_iteration
from services.learning.measures import App, BuildRun, Message, baseline, iterations

T0 = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)


def at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def test_each_kind_is_told_apart():
    assert sort_iteration("I said managers approve, not admins") == "misread"
    assert sort_iteration("The save button does nothing") == "misread"
    assert sort_iteration("Where do customers cancel a booking?") == "unsaid"
    assert sort_iteration("Too much colour on the dashboard") == "taste"
    assert sort_iteration("Also add invoicing") == "changed_mind"
    assert sort_iteration("ok") == "unsorted"


def test_a_complaint_is_heard():
    assert is_complaint("It still doesn't show the total")
    assert not is_complaint("Thanks, that's right")


def _app() -> App:
    edited = {"intent": "SMITH", "edited_paths": ["app/page.tsx"]}
    msgs = [
        Message(at(-60), "user", "Build me a booking app"),  # before the build: not an iteration
        Message(at(10), "user", "I said managers approve, not admins"),
        Message(at(11), "assistant", "Done", edited),
        Message(at(20), "user", "Too much colour"),
        Message(at(21), "assistant", "Done", edited),
        Message(at(30), "user", "Also add invoicing"),
        Message(at(31), "assistant", "Done", edited),
        Message(at(40), "user", "Where do customers cancel?"),
        Message(at(41), "assistant", "Here is how", {"intent": "SMITH"}),
        Message(at(50), "user", "What does this page do?"),  # a question, no change
        Message(at(51), "assistant", "It lists bookings", {"intent": "SMITH"}),
    ]
    return App(key="a1", messages=msgs, runs=[BuildRun(started=at(-30), ended=at(0))])


def test_iterations_are_after_the_first_build_and_sorted():
    found = iterations(_app(), at(-1000), at(1000))
    assert [k for _t, k in found] == ["misread", "taste", "changed_mind", "unsaid"]


def test_iterations_to_yes_counts_misread_and_unsaid_only():
    b = baseline([_app()], [], since=at(-1000), until=at(1000))
    assert b.apps_built == 1
    assert b.iterations_to_yes == 2
    assert b.iterations_by_kind == {"changed_mind": 1, "misread": 1, "taste": 1, "unsaid": 1}


def test_build_commands_are_not_changes():
    from services.learning.iteration_kinds import is_control

    for text in ("Approve requirements", "Build app", "Build the whole app", "Build it again anyway",
                 "Carry on with the definition", "yes please"):
        assert is_control(text), text
    assert not is_control("Build a page that lists every order")
    app = _app()
    app.messages.append(Message(at(60), "user", "Build app"))
    assert len(iterations(app, at(-1000), at(1000))) == 4


def test_an_empty_result_reads_as_a_misread():
    assert sort_iteration("even after adding the item, cart shows empty") == "misread"
    assert sort_iteration("Those rules are written as prose that enforces nothing") == "misread"
    assert sort_iteration("make it a sleeker calculator") == "taste"
