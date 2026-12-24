from pathlib import Path

import pytest
from legion.core._home import settings_path
from legion.services.post import (
    MailStore,
    Manifest,
    OutsideMessage,
    PostError,
    Reader,
    Topic,
)
from legion.services.post._inbox_models import InboxSelection
from test_post_topics import (
    Clock,
    TestChannel,
    add_channel,
    submit,
)


@pytest.mark.parametrize("gone", ["deleted", "time over"])
def test_giving_topic_letters_preserves_the_original_topic_without_passing_owner_word(tmp_path: Path, gone: str) -> None:
    river = Reader("river", "river-session", "river-chat")
    stone = Reader("stone", "stone-session", "stone-chat")
    clock = Clock()
    with MailStore(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        post.catalog.save_topic("example", Topic(id="talk", name="Build chat", purpose="talk", guardians=frozenset({"river"})))
        channel = TestChannel(post.channel, "example")
        channel.establish_topics()
        message = OutsideMessage(id="from-outside", topic="talk", writer="owner", place="paired", sender="Named sender", written_at=clock.now)
        manifest = Manifest(text="Fixture private incoming text")
        for number in range(18):
            channel.bring(message.model_copy(update={"id": f"other-{number}", "sender": "Another sender"}), Manifest(text=f"Another letter {number}"))
        original = channel.bring(message, manifest)
        letter_id = original.letter_id
        assert letter_id
        first = post.inbox_letter(letter_id).envelope
        assert first.authority == "owner_word"

        assert post.inbox_change(InboxSelection(letter_id=letter_id, revision=first.revision), "give", "stone")
        moved = post.take(stone, letter_id).envelope
        assert moved.authority == "information"
        assert (moved.source, moved.source_name, moved.topic_name) == (None, "Named sender", "Build chat")
        assert submit(post, stone, "reply-from-stone", reply_to=letter_id).status == "no_way_back"

        assert post.inbox_change(InboxSelection(letter_id=letter_id, revision=moved.revision), "give", "river")
        returned = post.take(river, letter_id).envelope
        assert returned.authority == "information"
        reply = submit(post, river, "reply-from-river", reply_to=letter_id)
        assert [topic.name for topic in reply.topics] == ["Build chat"]

        if gone == "deleted":
            clock.now += 4 * 86400
            assert post.inbox_change(InboxSelection(letter_id=letter_id, revision=returned.revision), "delete")
        else:
            settings_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
            settings_path(tmp_path).write_text('{"schemaVersion":1,"agents":[],"channels":[],"finished_letter_days":1}', encoding="utf-8")
            post.finish(river, letter_id)
            clock.now += 2 * 86400
        post.maintain()
        assert channel.bring(message, manifest) == original
        with pytest.raises(PostError, match="Letter not found"):
            post.inbox_letter(letter_id)
        assert len(post.inbox_envelopes()) == 18
        folder = tmp_path / ".legion/service/post"
        assert not (folder / f"pack-{letter_id}").exists()
        index = (folder / "index.sqlite3").read_bytes()
        assert manifest.text.encode() not in index
        assert b"Named sender" not in index
