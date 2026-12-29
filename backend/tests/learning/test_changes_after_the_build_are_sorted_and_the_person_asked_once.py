"""Changes after the build are sorted by rules, then a small model, then the
person once; the sort agrees with a hand-labelled sample."""
from datetime import datetime, timedelta, timezone

import pytest

from services.learning import events, iterations

#: Neutral, hand-labelled: what each message is, as a person would say it.
LABELLED = [
    ("The save button does nothing", "misread"),
    ("This should show the due date, not the created date", "misread"),
    ("The list is empty even after I add one", "misread"),
    ("I get an error when I open the report", "misread"),
    ("It still doesn't work", "misread"),
    ("You removed the filter I asked for", "misread"),
    ("There is no way to cancel a booking", "unsaid"),
    ("How do I export this list?", "unsaid"),
    ("Users should be able to edit their own profile", "unsaid"),
    ("There's no button to go back", "unsaid"),
    ("I can't delete a record", "unsaid"),
    ("Make the header darker", "taste"),
    ("The font is too small", "taste"),
    ("Rename Customers to Clients", "taste"),
    ("Use a bigger icon for the menu", "taste"),
    ("Too much spacing between the cards", "taste"),
    ("Also add a page for suppliers", "changed_mind"),
    ("Let's add a loyalty points feature", "changed_mind"),
    ("Can you also add a weekly report?", "changed_mind"),
    ("I'd like to add a new section for events", "changed_mind"),
]


def test_the_rules_agree_with_the_hand_labels():
    agree = sum(iterations.by_rules(words).kind == kind for words, kind in LABELLED)
    assert agree / len(LABELLED) >= 0.85, agree


def test_unsure_rules_ask_the_model_and_agreement_is_surer(monkeypatch):
    monkeypatch.setattr(iterations, "by_model", lambda words: iterations.Sorted("unsaid", 0.85, "model"))
    got = iterations.sort("Hmm, what about the archive")
    assert (got.kind, got.by) == ("unsaid", "model")
    assert iterations.sort("The save button does nothing").by == "rules"


def test_the_person_is_asked_once_a_day_and_their_tap_is_final(tmp_path):
    app = tmp_path / "app"
    now = datetime(2026, 12, 28, tzinfo=timezone.utc)
    assert iterations.should_ask(app, "Hmm, what about the archive", "resolved", now=now)
    assert not iterations.should_ask(app, "The save button does nothing", "resolved", now=now)
    assert not iterations.should_ask(app, "Hmm, what about the archive", "asked", now=now)
    iterations.asked(app, turn_event="t1", words="Hmm, what about the archive", now=now)
    assert not iterations.should_ask(app, "Another vague one", "resolved", now=now + timedelta(hours=3))

    history = [("user", "Hmm, what about the archive"), ("assistant", iterations.ASK_TEXT)]
    assert iterations.answer_in(iterations.ANSWER_NEW, history) == iterations.ANSWER_NEW
    assert iterations.answer_in(iterations.ANSWER_NEW, [("assistant", "Done.")]) is None
    got = iterations.take_answer(app, iterations.ANSWER_NEW)
    assert (got.kind, got.by) == ("changed_mind", "person")
    [e] = events.spooled()
    assert e["kind"] == "iteration" and e["payload"]["turn"] == "t1" and e["payload"]["counted"] is False
    assert iterations.take_answer(app, iterations.ANSWER_FIX) is None  # once


@pytest.mark.asyncio
async def test_the_background_sort_waits_for_the_person_then_labels(test_db, monkeypatch):
    from database import async_session
    from models.learning import LearningEvent

    monkeypatch.setattr(iterations, "by_model", lambda words: iterations.Sorted("unsaid", 0.85, "model"))
    now = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
    async with async_session() as db:
        db.add(LearningEvent(at=now - timedelta(hours=2), kind="smith.turn", app="a",
                             payload={"asked": "The save button does nothing"}))
        db.add(LearningEvent(at=now - timedelta(hours=2), kind="smith.turn", app="a",
                             payload={"asked": "Hmm, what about the archive"}))
        db.add(LearningEvent(at=now - timedelta(hours=30), kind="smith.turn", app="a",
                             payload={"asked": "Hmm, and the old ones"}))
        await db.commit()
        assert await iterations.label_pending(db, now=now) == 2
    kinds = sorted((e["payload"]["kind"], e["payload"]["by"]) for e in events.spooled())
    assert kinds == [("misread", "rules"), ("unsaid", "model")]
