from pathlib import Path

import pytest
from legion.core._home import settings_path
from legion.host._post_notices import PostNotices
from legion.services.post.channels import (
    OutsideMessage,
    OutsideReceipt,
    Result,
    Topic,
)
from legion.services.post.letters import (
    InboxSelection,
    Mailbox,
    Manifest,
    PostError,
    Reader,
)
from legion.services.sessions._session_store import SessionStore
from post_fixtures import (
    caller,
    mailbox,
    open_test_post,
    set_test_topic,
)
from test_post import send
from test_post_topics import (
    Clock,
    TestChannel,
    add_channel,
    submit,
)


def test_a_message_for_a_guardian_without_an_open_session_says_that_it_waits(tmp_path: Path) -> None:
    clock = Clock()
    repository = mailbox(tmp_path, "repo", "river")
    notices = PostNotices(SessionStore(tmp_path), lambda *_: True, lambda _: True)
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock, letter_notice=notices.start) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="talk", name="Talk", purpose="talk", guardians=frozenset({"river"})))
        set_test_topic(post, "example", Topic(name="Example", purpose="talk", guardians=frozenset({"river"})))
        set_test_topic(post, "example", Topic(id="leave", name="Leave", purpose="leave", repositories=frozenset({repository})))
        channel = TestChannel(post, "example")
        channel.establish_topics()

        def bring(topic: str | None) -> OutsideReceipt:
            return channel.bring(OutsideMessage(id=f"{topic}-{clock.now}", topic=topic, writer="owner", place="paired", written_at=clock.now))

        waiting = bring("talk")
        assert (waiting.status, waiting.answer) == ("accepted", "River is not open. Your message waits.")
        assert waiting.letter_id is not None
        assert bring("leave").answer is None

        caller(tmp_path, repository, guardian="river")
        clock.now += 1
        assert bring("talk").answer is None
        outside = bring(None)
        assert outside.letter_id is not None
        river = Reader("river", "river-session", "river-chat")
        for letter in (
            next(letter for letter in post.letters.waiting(river) if letter.letter_id == outside.letter_id),
            post.letters.fetch(river, outside.letter_id).envelope,
            post.letters.take(river, outside.letter_id).envelope,
        ):
            assert letter.topic_name == f"{post.channels.configuration('example').name}, outside topics"


def test_inbox_replies_use_letter_ids_even_when_a_topic_message_has_the_same_id(tmp_path: Path) -> None:
    river = Reader("river", "river-session", "river-chat")
    stone = Reader("stone", "stone-session", "stone-chat")
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="talk", name="Build chat", purpose="talk", guardians=frozenset({"river"})))
        channel = TestChannel(post, "example")
        channel.establish_topics()
        letter_id = send(post, sender=stone, destination=Mailbox(guardian="river"))
        post.letters.take(river, letter_id)
        reply_id = send(post, sender=river, destination=Mailbox(guardian="stone"), reply_to=letter_id)

        assert submit(post, river, letter_id).status == "accepted"
        [entry] = post.queue.ready("example")
        post.delivery.record("example", entry.id, Result(status="arrived", message_ids=["remote-message"]))
        quote = channel.bring(OutsideMessage(id="quote", topic="talk", writer="owner", place="paired", written_at=clock.now, answers="remote-message"))
        assert quote.letter_id is not None
        assert post.inbox.letter(quote.letter_id).envelope.reply_to == letter_id

        assert [reply.letter_id for reply in post.inbox.envelopes(reply_to=letter_id)] == [reply_id]


@pytest.mark.parametrize("gone", ["deleted", "time over"])
def test_giving_topic_letters_preserves_the_original_topic_without_passing_owner_word(tmp_path: Path, gone: str) -> None:
    river = Reader("river", "river-session", "river-chat")
    stone = Reader("stone", "stone-session", "stone-chat")
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="talk", name="Build chat", purpose="talk", guardians=frozenset({"river"})))
        channel = TestChannel(post, "example")
        channel.establish_topics()
        message = OutsideMessage(id="from-outside", topic="talk", writer="owner", place="paired", written_at=clock.now)
        manifest = Manifest(text="Fixture private incoming text")
        for number in range(18):
            channel.bring(message.model_copy(update={"id": f"other-{number}", "sender": "Another sender"}), Manifest(text=f"Another letter {number}"))
        original = channel.bring(message, manifest)
        letter_id = original.letter_id
        assert letter_id
        first = post.inbox.letter(letter_id).envelope
        assert first.authority == "owner_word"

        assert post.inbox.change(InboxSelection(letter_id=letter_id, revision=first.revision), "give", "stone")
        moved = post.letters.take(stone, letter_id).envelope
        assert moved.authority == "information"
        assert (moved.source, moved.source_name, moved.topic_name) == (None, first.source_name, "Build chat")
        assert submit(post, stone, "reply-from-stone", reply_to=letter_id).status == "no_way_back"

        assert post.inbox.change(InboxSelection(letter_id=letter_id, revision=moved.revision), "give", "river")
        returned = post.letters.take(river, letter_id).envelope
        assert returned.authority == "information"
        reply = submit(post, river, "reply-from-river", reply_to=letter_id)
        assert [topic.name for topic in reply.topics] == ["Build chat"]

        if gone == "deleted":
            clock.now += 2 * 86400
            assert post.inbox.change(InboxSelection(letter_id=letter_id, revision=returned.revision), "delete")
        else:
            settings_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
            settings_path(tmp_path).write_text('{"schemaVersion":1,"agents":[],"finished_letter_days":1}', encoding="utf-8")
            post.letters.finish(river, letter_id)
            clock.now += 2 * 86400
        post.maintain()
        assert channel.bring(message, manifest) == original
        with pytest.raises(PostError, match="Letter not found"):
            post.inbox.letter(letter_id)
        assert len(post.inbox.envelopes()) == 18
        folder = tmp_path / ".legion/service/post"
        assert not (folder / f"pack-{letter_id}").exists()
        index = (folder / "index.sqlite3").read_bytes()
        assert manifest.text.encode() not in index
        assert b"Named sender" not in index
