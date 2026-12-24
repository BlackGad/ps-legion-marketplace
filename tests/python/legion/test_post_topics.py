from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Barrier

import pytest

from legion.services.post import (
    Capabilities,
    Channel,
    ChannelPost,
    Command,
    Mailbox,
    MailStore,
    Manifest,
    Message,
    OutsideMessage,
    OutsideReceipt,
    Part,
    PostError,
    Reader,
    Result,
    SendReceipt,
    Topic,
    Upload,
)


def test_design_routing_example(tmp_path: Path) -> None:
    shop, blog = tmp_path / "shop", tmp_path / "blog"
    shop.mkdir()
    blog.mkdir()
    with MailStore(tmp_path, session_exists=lambda _: True) as post:
        topics = post.topics
        topics.catalog.save_channel(
            Channel(
                id="example",
                name="Example",
                capabilities=Capabilities(
                    incoming=frozenset({"text"}),
                    outgoing=frozenset({"text"}),
                    modes=frozenset({"topics"}),
                ),
                mode="topics",
            )
        )
        topics.catalog.save_topic("example", Topic(id="main", name="main", purpose="talk", guardians=frozenset({"river"})))
        topics.catalog.save_topic("example", Topic(id="shop", name="shop", purpose="follow", repositories=frozenset({shop})))
        topics.catalog.save_topic("example", Topic(id="releases", name="releases", purpose="follow", what_to_send="releases and anything that is broken"))
        topics.catalog.save_topic("example", Topic(id="reviews", name="reviews", purpose="talk", guardians=frozenset({"stone"})))
        rows = (
            ("river", shop, "Version 2.1 is out", True, ("main", "shop", "releases")),
            ("river", shop, "I started the login page", False, ("main", "shop")),
            ("stone", None, "The plan is ready", False, ("reviews",)),
            ("stone", shop, "The build failed", True, ("shop", "releases", "reviews")),
            ("fern", blog, "Texts are corrected", False, ()),
        )
        for index, (guardian, place, text, matches, expected) in enumerate(rows):
            reader = Reader(guardian, "session", "chat")
            filters = topics.filters(reader, place)
            ids = frozenset(item.id for item in filters.texts) if matches else frozenset()
            with topics.send(reader, Message(id=str(index), repository=place, version=filters.version, text_ids=ids), Manifest(text=text)) as sent:
                pass
            assert sent.receipt is not None
            assert tuple(topic.name for topic in sent.receipt.topics) == expected
            assert sent.receipt.status == ("accepted" if expected else "nobody")
        river = Reader("river", "session", "chat")
        for index, ids in enumerate((frozenset({"9a2e"}), frozenset())):
            with topics.send(river, Message(id=f"stale-{index}", repository=shop, version="old", text_ids=ids), Manifest(text="Work")) as sent:
                pass
            assert sent.receipt is not None
            assert sent.receipt.status == "current"
            assert sent.receipt.current == topics.filters(river, shop)


_DAY = 24 * 60 * 60
_RIVER = Reader("river", "river-session", "river-chat")
_STONE = Reader("stone", "stone-session", "stone-chat")


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class TestChannel:
    __test__ = False

    def __init__(self, post: ChannelPost, channel: str) -> None:
        self.post = post
        self.id = channel

    def bring(self, message: OutsideMessage, manifest: Manifest | None = None) -> OutsideReceipt:
        with self.post.bring(self.id, message, manifest or Manifest(text="Can you look?")) as submission:
            pass
        assert submission.receipt is not None
        return submission.receipt

    def establish_topics(self) -> None:
        for entry in self.post.outgoing.ready(self.id):
            assert entry.command is not None
            assert entry.command.kind == "topic_add"
            self.post.outgoing.record(self.id, entry.id, Result(status="done", topic_id=f"remote-{entry.topic}"))


def add_channel(post: MailStore, channel: str, *, writer: str = "owner") -> Channel:
    config = Channel(
        id=channel,
        name=channel,
        mode="topics",
        writer=writer,
        place="paired",
        capabilities=Capabilities(incoming=frozenset({"text", "files"}), outgoing=frozenset({"text", "files"}), modes=frozenset({"simple", "topics"})),
    )
    post.catalog.save_channel(config)
    return config


def submit(
    post: MailStore,
    reader: Reader,
    message_id: str,
    repository: Path | None = None,
    *,
    reply_to: str | None = None,
    manifest: Manifest | None = None,
    data: bytes | None = None,
) -> SendReceipt:
    current = post.topics.filters(reader, repository)
    message = Message(id=message_id, repository=repository, version=current.version, reply_to=reply_to)
    with post.topics.send(reader, message, manifest or Manifest(text="Work")) as submitted:
        if data is not None:
            write_part(submitted.upload, data)
    assert submitted.receipt is not None
    return submitted.receipt


def write_part(upload: Upload, data: bytes) -> None:
    upload.start("file")
    upload.write(data)
    upload.end()


def test_test_channel_routes_letters_and_replies_by_topic_and_message_id(tmp_path: Path) -> None:
    clock = Clock()
    shop, blog = tmp_path / "shop", tmp_path / "blog"
    shop.mkdir()
    blog.mkdir()
    with MailStore(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        talk = Topic(id="talk", name="talk", purpose="talk", guardians=frozenset({"river"}), repositories=frozenset({shop}))
        post.catalog.save_topic("example", talk)
        post.catalog.save_topic("example", Topic(id="notes", name="notes", purpose="leave", repositories=frozenset({shop}), what_comes_in="code issues"))
        post.catalog.save_topic("example", Topic(id="follow", name="follow", purpose="follow"))
        channel = TestChannel(post.channel, "example")
        channel.establish_topics()
        assert submit(post, _RIVER, "question", shop).status == "accepted"
        question = next(e for e in channel.post.outgoing.ready(channel.id) if e.topic == "talk")
        assert question.provider_topic == "remote-talk"
        assert question.sender_session == _RIVER.session
        channel.post.outgoing.record(channel.id, question.id, Result(status="arrived", message_ids=["one", "two"]))

        original = OutsideMessage(id="answer", topic="talk", writer="owner", place="paired", written_at=clock.now, answers="two")
        assert channel.bring(original.model_copy(update={"writer": "someone"})).status == "dropped"
        assert post.channel.dropped("example") == 1
        for topic, answer in (("notes", "This topic changed. Please send it again."), ("missing", "Nobody reads this topic.")):
            denied = channel.bring(original.model_copy(update={"id": topic, "topic": topic}))
            assert denied.answer == answer
        assert channel.bring(original.model_copy(update={"id": "follow", "topic": "follow", "answers": None})).status == "unread"

        incoming = channel.bring(original)
        assert incoming == channel.bring(original)
        assert incoming.letter_id is not None
        envelope = post.take(_RIVER, incoming.letter_id).envelope
        assert envelope.authority == "owner_word"
        assert envelope.destination.repository == shop
        assert envelope.reply_to is not None
        assert envelope.notice_session == _RIVER.session
        assert [t.id for t in submit(post, _RIVER, "reply", blog, reply_to=incoming.letter_id).topics] == ["talk"]
        clock.now += 1
        post.catalog.save_topic("example", talk.model_copy(update={"guardians": frozenset({"stone"})}))
        assert submit(post, _RIVER, "again", blog, reply_to=incoming.letter_id).status == "no_way_back"
        assert channel.bring(original.model_copy(update={"id": "old-text", "answers": None})).status == "changed"
        assert channel.bring(original.model_copy(update={"id": "old-question", "written_at": clock.now})).status == "changed"
        assert channel.bring(original.model_copy(update={"id": "fast-clock", "answers": None, "written_at": clock.now + 15})).status == "changed"

        notes = channel.bring(original.model_copy(update={"id": "for-shop", "topic": "notes", "answers": None, "written_at": clock.now}))
        assert notes.letter_id is not None
        shop_reader = Reader(_STONE.guardian, _STONE.session, _STONE.conversation, frozenset({shop}))
        letter = post.take(shop_reader, notes.letter_id)
        assert letter.envelope.authority == "information"
        assert letter.envelope.what_comes_in == "code issues"
        assert letter.envelope.destination.repository == shop
        assert submit(post, shop_reader, "no-reply", shop, reply_to=notes.letter_id).status == "no_way_back"


def test_queue_retries_independently_and_retains_one_pack_until_last_result(tmp_path: Path) -> None:
    clock = Clock()
    payload = b"attachment"
    manifest = Manifest(text="Work", parts=[Part(part_id="file", display_name="work.txt", size=len(payload), digest=sha256(payload).hexdigest())])
    with MailStore(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        for name in ("slow", "fast"):
            post.catalog.save_topic("example", Topic(id=name, name=name, purpose="follow"))
        channel = TestChannel(post.channel, "example")
        assert submit(post, _RIVER, "first", manifest=manifest, data=payload).status == "accepted"
        channel.establish_topics()
        slow, fast = post.outgoing.ready(channel.id)
        post.outgoing.record(channel.id, slow.id, Result(status="retry", retry_at=clock.now + 30))
        assert [entry.id for entry in post.outgoing.ready(channel.id)] == [fast.id]
        assert post.outgoing.entry("other", fast.id) is None
        assert post.outgoing.manifest(channel.id, fast.id) == manifest
        with post.outgoing.file(channel.id, fast.id, "file") as stream:
            assert stream.read() == payload
        post.outgoing.record(channel.id, fast.id, Result(status="unconfirmed", message_ids=["maybe"]))
        assert post.outgoing.ready(channel.id) == []
        assert post.topics.filters(_RIVER, None).unconfirmed == 1
        post.outgoing.record(channel.id, fast.id, Result(status="arrived", message_ids=["maybe"]))
        post.outgoing.record(channel.id, fast.id, Result(status="failed"))
        assert next(e.result for e in post.outgoing.history(channel.id) if e.id == fast.id) == Result(status="arrived", message_ids=["maybe"])
        clock.now += 30
        assert [entry.id for entry in post.outgoing.ready(channel.id)] == [slow.id]
        post.outgoing.record(channel.id, slow.id, Result(status="retry", retry_at=clock.now + 4 * _DAY))

    with MailStore(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        packs = tmp_path / ".legion/service/post"
        assert len(list(packs.glob("pack-*"))) == 1
        clock.now += 3 * _DAY - 30
        post.maintain()
        assert post.outgoing.ready("example") == []
        assert post.outgoing.history("example")[0].failure == "Delivery time expired"
        assert len(list(packs.glob("pack-*"))) == 1
        clock.now += 3 * _DAY
        post.maintain()
        assert post.outgoing.history("example") == []
        assert not list(packs.glob("pack-*"))


def test_edit_replaces_waiting_topic_command_and_rechecks_messages(tmp_path: Path) -> None:
    clock = Clock()
    with MailStore(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        topic = Topic(id="one", name="First", purpose="follow", what_to_send="Builds")
        post.catalog.save_topic("example", topic)
        first = post.outgoing.ready("example")[0]
        post.catalog.save_topic("example", topic.model_copy(update={"name": "Renamed"}))
        newer = post.outgoing.ready("example")[0]
        assert newer.id != first.id
        assert newer.command == Command(kind="topic_add", topic="one", name="Renamed")
        post.outgoing.record("example", first.id, Result(status="done"))
        channel = TestChannel(post.channel, "example")
        channel.establish_topics()
        filters = post.topics.filters(_RIVER, None)
        message = Message(id="first", version=filters.version, text_ids=frozenset({filters.texts[0].id}))
        with post.topics.send(_RIVER, message, Manifest(text="Build failed")) as sent:
            pass
        assert sent.receipt is not None
        assert sent.receipt.status == "accepted"
        entry = post.outgoing.ready("example")[0]
        post.catalog.save_topic("example", topic.model_copy(update={"name": "Renamed", "what_to_send": "Releases"}))
        current = post.topics.filters(_RIVER, None)
        assert current.version != filters.version
        assert current.texts[0].id != filters.texts[0].id
        assert post.outgoing.entry("example", entry.id) is None
        assert any(item.failure == "The topic changed" for item in post.outgoing.history("example"))
        with post.topics.send(_RIVER, message.model_copy(update={"version": "old"}), Manifest(text="Build failed")) as repeat:
            pass
        assert repeat.receipt == sent.receipt
        with pytest.raises(PostError, match="different message"), post.topics.send(_RIVER, message, Manifest(text="Build succeeded")):
            pass


def test_empty_selections_and_lost_capability_stop_topics(tmp_path: Path) -> None:
    shop = tmp_path / "shop"
    shop.mkdir()
    guardians = {"river"}
    with MailStore(tmp_path, session_exists=lambda _: True, guardian_exists=guardians.__contains__) as post:
        config = add_channel(post, "example")
        post.catalog.save_topic("example", Topic(id="any", name="Any", purpose="follow"))
        post.catalog.save_topic("example", Topic(id="empty", name="None", purpose="follow", guardians=frozenset()))
        post.catalog.save_topic("example", Topic(id="chosen", name="Chosen", purpose="follow", guardians=frozenset({"river"}), repositories=frozenset({shop})))
        TestChannel(post.channel, "example").establish_topics()
        first = submit(post, _RIVER, "first", shop)
        assert [t.id for t in first.topics] == ["any", "chosen"]
        guardians.clear()
        shop.rmdir()
        assert [t.id for t in submit(post, _RIVER, "next").topics] == ["any"]
        post.catalog.save_channel(config.model_copy(update={"capabilities": Capabilities(incoming=frozenset({"text"}), modes=frozenset({"topics"}))}))
        assert post.outgoing.ready("example") == []
        assert post.topics.filters(_RIVER, None).failed == 3


def test_concurrent_repeats_save_one_receipt_and_all_destinations(tmp_path: Path) -> None:
    with MailStore(tmp_path, session_exists=lambda _: True) as post, ThreadPoolExecutor(2) as workers:
        add_channel(post, "example")
        for name in ("one", "two"):
            post.catalog.save_topic("example", Topic(id=name, name=name, purpose="follow"))
        TestChannel(post.channel, "example").establish_topics()
        current = post.topics.filters(_RIVER, None)
        message = Message(id="repeat", version=current.version)
        both_staged = Barrier(2, timeout=10)

        def send_once() -> SendReceipt | None:
            with post.topics.send(_RIVER, message, Manifest(text="Work")) as submitted:
                both_staged.wait()
            return submitted.receipt

        first, repeated = (workers.submit(send_once) for _ in range(2))
        one, two = first.result(), repeated.result()
        assert one is not None
        assert one == two
        assert [topic.name for topic in one.topics] == ["one", "two"]
        assert [entry.topic for entry in post.outgoing.ready("example")] == ["one", "two"]
        assert len(list((tmp_path / ".legion/service/post").glob("pack-*"))) == 1


def test_guardian_reply_shares_its_pack_with_topics_named_by_text_id(tmp_path: Path) -> None:
    clock = Clock()
    with MailStore(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        post.catalog.save_topic("example", Topic(id="named", name="Named", purpose="follow", what_to_send="Builds"))
        post.catalog.save_topic("example", Topic(id="everything", name="Everything", purpose="follow"))
        TestChannel(post.channel, "example").establish_topics()
        with post.upload(_STONE, Mailbox(guardian="river"), "letter", Manifest(text="How is the build?")) as sent:
            pass
        assert sent.letter_id is not None
        post.take(_RIVER, sent.letter_id)
        current = post.topics.filters(_RIVER, None)
        message = Message(id="reply", version=current.version, reply_to=sent.letter_id, text_ids=frozenset({current.texts[0].id}))
        with post.topics.send(_RIVER, message, Manifest(text="The build passed")) as replied:
            pass
        assert replied.receipt is not None
        letter = replied.receipt.letter_id
        assert letter is not None
        assert [topic.id for topic in replied.receipt.topics] == ["named"]
        assert post.fetch(_STONE, letter).envelope.message_id == message.id
        assert post.fetch(_STONE, letter).envelope.notice_session == _STONE.session
        with (
            pytest.raises(PostError, match="already names a routed message"),
            post.upload(_RIVER, Mailbox(guardian="stone"), message.id, Manifest(text="The build passed"), reply_to=sent.letter_id),
        ):
            pass
        outgoing = post.outgoing.ready("example")[0]
        assert post.outgoing.manifest("example", outgoing.id) == post.fetch(_STONE, letter).manifest
        post.outgoing.record("example", outgoing.id, Result(status="arrived", message_ids=["build"]))
        clock.now += 3 * _DAY
        post.maintain()
        assert post.fetch(_STONE, letter).manifest.text == "The build passed"
