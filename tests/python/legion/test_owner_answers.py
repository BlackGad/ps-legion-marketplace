from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock

import pytest
from legion.core._launch_record import GuardianLaunch
from legion.host._post_notices import LETTER_POINTER, PostNotices
from legion.host._post_summary import mail_summary
from legion.services.dashboard._models import DashboardNeed
from legion.services.post.letters import InboxSelection, Mailbox, Reader
from legion.services.sessions._session_store import SessionStore
from post_fixtures import caller, mailbox, open_test_post
from test_post import send
from test_post_orders import Orders
from test_post_topics import Clock
from waiting import eventually

ASKING = Reader("river", "asking", "asking-chat")
SIBLING = Reader("river", "sibling", "sibling-chat")


def question(session: str = ASKING.session, confirmed: float = 90) -> DashboardNeed:
    return DashboardNeed(
        id=f"{session}:question",
        session=session,
        guardian="river",
        project="shop",
        text="Merge the card form",
        details="Tests passed.\nReview is complete.",
        link="https://example.com/shop/pull/612",
        confirmed=datetime.fromtimestamp(confirmed, UTC),
        chat_closed=False,
        older=False,
        answers=["Done", "Not now"],
    )


def test_dashboard_answer_carries_the_question_and_its_holder_can_use_it(tmp_path: Path) -> None:
    need = question()
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        assert post.owner_answers.sent([need.id]) == {}
        result = post.owner_answers.send(need, "Done")
        assert (result.answer, result.state, result.done_at) == ("Done", "new", None)
        assert post.owner_answers.send(need, "Done") == result
        [letter] = post.letters.waiting(ASKING)
        opened = post.inbox.open(letter.letter_id)
        assert opened.row.source is None
        assert opened.row.source_name == "Dashboard"
        assert letter.source_channel is None
        assert letter.authority == "order"
        assert opened.manifest.text == ("Done\n\nMerge the card form\nTests passed.\nReview is complete.\nhttps://example.com/shop/pull/612\nAnswers: Done | Not now")
        summary = mail_summary(post.letters, post.channels, SessionStore(tmp_path), SIBLING, None)
        assert "owner, on the dashboard" in summary
        assert "answer for session asking" in summary
        assert not post.orders.check(ASKING, letter.letter_id, None).allowed
        post.letters.take(ASKING, letter.letter_id)
        assert post.owner_answers.sent([need.id])[need.id].state == "taken"
        assert not post.orders.check(SIBLING, letter.letter_id, None).allowed
        check = post.orders.check(ASKING, letter.letter_id, tmp_path / "unregistered")
        assert check.allowed
        assert check.answer == "This approves only the answer to its question, never deleting, spending, installing or giving access."
        current = post.inbox.open(letter.letter_id).row
        assert post.inbox.change(InboxSelection(letter_id=letter.letter_id, revision=current.revision), "give", "stone")
        moved = post.letters.take(Reader("stone", "stone-session", "stone-chat"), letter.letter_id)
        assert moved.envelope.authority == "information"
        assert moved.envelope.reply_session is None
        assert not post.orders.check(Reader("stone", "stone-session", "stone-chat"), letter.letter_id, None).allowed
        assert post.owner_answers.sent([need.id]) == {}
        replacement = post.owner_answers.send(need, "Not now")
        assert replacement.answer == "Not now"
        assert post.owner_answers.sent([need.id]) == {need.id: replacement}
        [new_letter] = post.letters.waiting(ASKING)
        assert new_letter.letter_id != letter.letter_id
        assert new_letter.authority == "order"


def test_guardian_and_channel_letters_cannot_claim_dashboard_authority(tmp_path: Path) -> None:
    need = question()
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        destination = Mailbox(guardian=ASKING.guardian)
        guardian = send(post, need.id, destination=destination)
        orders = Orders(post, clock)
        channel = orders.bring(orders.message(id=need.id, sender="Dashboard"), "Done")
        for letter_id in (guardian, channel):
            post.letters.take(ASKING, letter_id)
            assert not post.orders.check(ASKING, letter_id, None).allowed
        orders.allow()
        channel_order = orders.write("Done")
        post.letters.take(ASKING, channel_order)
        assert post.orders.check(ASKING, channel_order, None).answer is None
        assert not post.orders.check(ASKING, channel_order, tmp_path / "unregistered").allowed
        assert post.owner_answers.sent([need.id]) == {}


def test_two_answers_at_once_leave_only_the_first(tmp_path: Path) -> None:
    need = question()
    ready = Barrier(2)
    with open_test_post(tmp_path, session_exists=lambda _: True) as post, ThreadPoolExecutor(2) as workers:

        def answer(choice: str) -> str:
            ready.wait()
            return post.owner_answers.send(need, choice).answer

        first, second = workers.map(answer, need.answers)
        assert first == second
        [letter] = post.letters.waiting(ASKING)
        assert letter.first_line == first
        sent = post.owner_answers.sent(["missing", need.id])
        assert list(sent) == [need.id]
        assert (sent[need.id].answer, sent[need.id].state) == (first, "new")


def test_a_later_handoff_can_ask_the_same_question_after_done(tmp_path: Path) -> None:
    need = question()
    clock = Clock()
    clock.now = 100
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        post.owner_answers.send(need, "Not now")
        [letter] = post.letters.waiting(ASKING)
        post.letters.take(ASKING, letter.letter_id)
        assert post.owner_answers.send(question(confirmed=101), "Done").answer == "Not now"
        post.letters.finish(ASKING, letter.letter_id)
        assert not post.orders.check(ASKING, letter.letter_id, None).allowed
        assert post.owner_answers.send(question(confirmed=100), "Done").answer == "Not now"
        previous = post.owner_answers.sent([need.id])[need.id]
        assert (previous.state, previous.done_at) == ("done", 100)
        clock.now = 102
        result = post.owner_answers.send(question(confirmed=101), "Done")
        assert (result.answer, result.state) == ("Done", "new")
        assert post.owner_answers.send(question(confirmed=101), "Not now") == result
        assert post.owner_answers.sent([need.id]) == {need.id: result}


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_only_the_asking_session_is_woken(tmp_path: Path, tool: str) -> None:
    sessions = SessionStore(tmp_path)
    repo = mailbox(tmp_path, "shop", guardian="river")
    asking = caller(tmp_path, repo, guardian="river", session=sessions.create_session("river", tool, "fixture-account", repo))
    sibling = caller(tmp_path, repo, guardian="river")
    tried: list[tuple[GuardianLaunch, str]] = []

    def wake(launch: GuardianLaunch, pointer: str, *_: object) -> bool:
        tried.append((launch, pointer))
        return True

    notices = PostNotices(sessions, wake, lambda _: True)
    notify = Mock(side_effect=notices.answer)
    with open_test_post(tmp_path, session_exists=sessions.session_exists, answer_notice=notify) as post:
        need = question(asking.session_id)
        first = post.owner_answers.send(need, "Done")
        assert post.owner_answers.send(need, "Not now") == first
        assert notify.call_count == 2
        eventually(lambda: len(tried) >= 2, "the asking session wakes for each press")
        assert tried == [(asking, LETTER_POINTER)] * 2
        reader = Reader("river", asking.session_id, asking.conversation_id)
        [letter] = post.letters.waiting(reader)
        post.letters.take(reader, letter.letter_id)
        assert post.owner_answers.send(need, "Done").state == "taken"
        assert notify.call_count == 2
        closed = PostNotices(sessions, wake, lambda launch: launch.launch_id == sibling.launch_id)
        assert not closed.answer(Mailbox(guardian="river"), asking.session_id)
