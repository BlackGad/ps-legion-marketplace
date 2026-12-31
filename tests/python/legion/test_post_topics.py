import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from threading import Barrier, Event

import pytest
from legion.core._home import settings_path
from legion.services.post.channels import (
    Capabilities,
    Channel,
    ChannelChange,
    Command,
    Message,
    OutsideMessage,
    OutsideReceipt,
    ProgramGrant,
    Result,
    SendReceipt,
    Topic,
)
from legion.services.post.letters import (
    Mailbox,
    Manifest,
    Part,
    PostError,
    PostServices,
    Reader,
    Upload,
)
from post_fixtures import (
    TEST_BINDING,
    channel_setup,
    dropped_messages,
    open_test_post,
    set_test_channel,
    set_test_topic,
    skill_source,
)


def test_design_routing_example(tmp_path: Path) -> None:
    shop, blog = tmp_path / "shop", tmp_path / "blog"
    shop.mkdir()
    blog.mkdir()
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        topics = post.topic_post
        set_test_channel(
            post,
            Channel(
                id="example",
                name="Example",
                capabilities=Capabilities(
                    incoming=frozenset({"text"}),
                    outgoing=frozenset({"text"}),
                    modes=frozenset({"topics"}),
                ),
                mode="topics",
            ),
        )
        set_test_topic(post, "example", Topic(id="main", name="main", purpose="talk", guardians=frozenset({"river"})))
        set_test_topic(post, "example", Topic(id="shop", name="shop", purpose="follow", repositories=frozenset({shop})))
        set_test_topic(post, "example", Topic(id="releases", name="releases", purpose="follow", what_to_send="releases and anything that is broken"))
        set_test_topic(post, "example", Topic(id="reviews", name="reviews", purpose="talk", guardians=frozenset({"stone"})))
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
            assert sent.receipt.current is not None
            assert sent.receipt.current.model_dump() == topics.filters(river, shop).model_dump(exclude={"failures"})


_DAY = 24 * 60 * 60
_RIVER = Reader("river", "river-session", "river-chat")
_STONE = Reader("stone", "stone-session", "stone-chat")


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class TestChannel:
    __test__ = False

    def __init__(self, post: PostServices, channel: str) -> None:
        self.post = post
        self.id = channel
        self.grant: ProgramGrant | None = None

    def bring(self, message: OutsideMessage, manifest: Manifest | None = None) -> OutsideReceipt:
        with self.post.channel.bring(self.grant or skill_source(self.post, self.id), message, manifest or Manifest(text="Can you look?")) as submission:
            pass
        assert submission.receipt is not None
        return submission.receipt

    def establish_topics(self) -> None:
        for entry in self.post.queue.ready(self.id):
            assert entry.command is not None
            assert entry.command.kind == "topic_add"
            self.post.delivery.record(self.id, entry.id, Result(status="done", topic_id=f"remote-{entry.topic}"))


def add_channel(post: PostServices, channel: str, *, writer: str = "owner", own_program: bool = False) -> Channel:
    config = Channel(
        id=channel,
        name=channel,
        binding=None if own_program else TEST_BINDING,
        own_program=own_program,
        mode="topics",
        writer=writer,
        place="paired",
        capabilities=Capabilities(incoming=frozenset({"text", "files"}), outgoing=frozenset({"text", "files"}), modes=frozenset({"simple", "topics"})),
    )
    set_test_channel(post, config)
    return config


def submit(
    post: PostServices,
    reader: Reader,
    message_id: str,
    repository: Path | None = None,
    *,
    reply_to: str | None = None,
    manifest: Manifest | None = None,
    data: bytes | None = None,
) -> SendReceipt:
    version = post.topic_post.filters(reader, repository).version if reply_to is None else None
    message = Message(id=message_id, repository=repository, version=version, reply_to=reply_to)
    with post.topic_post.send(reader, message, manifest or Manifest(text="Work")) as submitted:
        if data is not None:
            write_part(submitted.upload, data)
    assert submitted.receipt is not None
    return submitted.receipt


def write_part(upload: Upload, data: bytes) -> None:
    upload.start("file")
    upload.write(data)
    upload.end()


def test_letter_and_topic_message_keep_separate_receipts(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        add_channel(post, "chat")
        set_test_topic(post, "chat", Topic(id="main", name="Main", purpose="talk", guardians=frozenset({"river"})))
        letter = Manifest(text="A letter")
        with post.letters.upload(_RIVER, Mailbox(guardian="stone"), "same-id", letter) as first:
            pass
        sent = submit(post, _RIVER, "same-id")
        assert sent.status == "accepted"
        with post.letters.upload(_RIVER, Mailbox(guardian="stone"), "same-id", letter) as repeat:
            pass
        assert repeat.letter_id == first.letter_id
        assert submit(post, _RIVER, "same-id") == sent
        with closing(sqlite3.connect(tmp_path / ".legion/service/post/index.sqlite3")) as db:
            assert {row[0] for row in db.execute("SELECT kind FROM receipts WHERE message_id = 'same-id'")} == {"letter", "topic"}


def test_entry_kinds_and_outcomes_round_trip(tmp_path: Path) -> None:
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        channel = Channel(
            id="chat",
            name="Chat",
            binding=TEST_BINDING,
            mode="topics",
            writer="owner",
            place="paired",
            capabilities=Capabilities(incoming=frozenset({"text", "menu"}), outgoing=frozenset({"text", "emojis"}), modes=frozenset({"topics"})),
        )
        set_test_channel(post, channel)
        set_test_topic(post, "chat", Topic(id="main", name="Main", purpose="talk", guardians=frozenset({"river"})))
        command = next(entry for entry in post.queue.ready("chat") if entry.topic == "main")
        post.delivery.record("chat", command.id, Result(status="done", topic_id="remote-main"))

        channel_mail = TestChannel(post, "chat")
        incoming = OutsideMessage(id="incoming", topic="main", writer="owner", place="paired", written_at=clock.now)
        receipt = channel_mail.bring(incoming)
        assert receipt.letter_id is not None
        post.letters.take(_RIVER, receipt.letter_id)
        post.letters.react(_RIVER, receipt.letter_id, "👍")
        [reaction] = [entry for entry in post.queue.pending("chat") if entry.kind == "reaction"]
        post.delivery.record("chat", reaction.id, Result(status="retry", retry_at=clock.now + 10))
        post.letters.react(_RIVER, receipt.letter_id, "🎉")
        [replacement] = [entry for entry in post.queue.pending("chat") if entry.kind == "reaction"]
        post.delivery.record("chat", replacement.id, Result(status="failed", reason="rejected"))

        submit(post, _RIVER, "message")
        [message] = [entry for entry in post.queue.pending("chat") if entry.kind == "message"]
        post.delivery.record("chat", message.id, Result(status="retry", retry_at=clock.now + 10))
        retry = post.queue.entry("chat", message.id)
        assert retry is not None
        assert retry.result == Result(status="retry", retry_at=clock.now + 10)
        assert submit(post, _RIVER, "reply", reply_to=receipt.letter_id).status == "accepted"
        [reply] = [entry for entry in post.queue.ready("chat") if entry.kind == "message"]
        post.delivery.record("chat", reply.id, Result(status="unconfirmed"))
        post.queue.send_test("chat", "main", "topics")
        [test] = [entry for entry in post.queue.ready("chat") if entry.kind == "message"]
        post.delivery.record("chat", test.id, Result(status="arrived", message_ids=["remote-test"]))
        choice = channel_mail.bring(incoming.model_copy(update={"id": "menu", "menu": "status"}))
        assert choice.status == "accepted"
        assert choice.epoch is not None
        post.queue.send_answer("chat", "main", choice.epoch, "Menu answer")
        # Read the pending answer through the same queue used by channels.
        [answer] = [entry for entry in post.queue.ready("chat") if entry.kind == "message"]

        history = {entry.id: entry for entry in post.history.settled("chat")}
        assert history[command.id].result == Result(status="done", topic_id="remote-main")
        assert history[replacement.id].result == Result(status="failed", reason="rejected")
        assert history[replacement.id].failure == "The channel rejected the entry"
        assert history[reply.id].result == Result(status="unconfirmed")
        assert history[test.id].result == Result(status="arrived", message_ids=["remote-test"])
        assert reaction.id not in history
        assert answer.result is None
        filters = post.topic_post.filters(_RIVER, None)
        assert filters.earlier_failed == filters.earlier_unconfirmed == 1
        with closing(sqlite3.connect(tmp_path / ".legion/service/post/index.sqlite3")) as db:
            saved = {entry: (kind, outcome, superseded) for entry, kind, outcome, superseded in db.execute("SELECT id, kind, outcome, superseded FROM entries")}
        assert saved[command.id] == ("command", "done", None)
        assert saved[reaction.id] == ("reaction", "failed", "replaced")
        assert saved[replacement.id] == ("reaction", "failed", None)
        assert saved[message.id] == ("message", "retry", None)
        assert saved[reply.id] == ("reply", "unconfirmed", None)
        assert saved[test.id] == ("test", "arrived", None)
        assert saved[answer.id] == ("answer", "pending", None)


def test_test_channel_routes_letters_and_replies_by_topic_and_message_id(tmp_path: Path) -> None:
    clock = Clock()
    shop, blog = tmp_path / "shop", tmp_path / "blog"
    shop.mkdir()
    blog.mkdir()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        talk = Topic(id="talk", name="talk", purpose="talk", guardians=frozenset({"river"}), repositories=frozenset({shop}))
        set_test_topic(post, "example", talk)
        set_test_topic(post, "example", Topic(id="notes", name="notes", purpose="leave", repositories=frozenset({shop}), what_comes_in="code issues"))
        set_test_topic(post, "example", Topic(id="follow", name="follow", purpose="follow"))
        channel = TestChannel(post, "example")
        channel.establish_topics()
        assert submit(post, _RIVER, "question", shop).status == "accepted"
        question = next(e for e in channel.post.queue.ready(channel.id) if e.topic == "talk")
        assert question.provider_topic == "remote-talk"
        assert question.sender_session == _RIVER.session
        channel.post.delivery.record(channel.id, question.id, Result(status="arrived", message_ids=["one", "two"]))

        original = OutsideMessage(id="answer", topic="talk", writer="owner", place="paired", written_at=clock.now, answers="two")
        assert channel.bring(original.model_copy(update={"writer": "someone"})).status == "dropped"
        assert dropped_messages(post, "example") == 1
        unknown = channel.bring(original.model_copy(update={"id": "unknown", "topic": "notes"}))
        assert unknown.letter_id is not None
        notes_reader = Reader(_STONE.guardian, _STONE.session, _STONE.conversation, frozenset({shop}))
        assert post.letters.fetch(notes_reader, unknown.letter_id).envelope.answer_missing
        assert channel.bring(original.model_copy(update={"id": "missing", "topic": "missing"})).answer == "Nobody reads this topic."
        assert channel.bring(original.model_copy(update={"id": "follow", "topic": "follow", "answers": None})).status == "unread"

        incoming = channel.bring(original)
        assert incoming == channel.bring(original)
        assert incoming.letter_id is not None
        envelope = post.letters.take(_RIVER, incoming.letter_id).envelope
        assert envelope.authority == "owner_word"
        assert envelope.destination.repository == shop
        assert envelope.reply_to == "question"
        assert envelope.reply_session == _RIVER.session
        assert [t.id for t in submit(post, _RIVER, "reply", blog, reply_to=incoming.letter_id).topics] == ["talk"]
        clock.now += 1
        set_test_topic(post, "example", talk.model_copy(update={"guardians": frozenset({"stone"})}))
        assert submit(post, _RIVER, "again", blog, reply_to=incoming.letter_id).status == "no_way_back"
        assert channel.bring(original.model_copy(update={"id": "old-text", "answers": None})).status == "changed"
        assert channel.bring(original.model_copy(update={"id": "old-question", "written_at": clock.now})).status == "changed"
        assert channel.bring(original.model_copy(update={"id": "fast-clock", "answers": None, "written_at": clock.now + 120})).status == "accepted"

        notes = channel.bring(original.model_copy(update={"id": "for-shop", "topic": "notes", "answers": None, "written_at": clock.now}))
        assert notes.letter_id is not None
        shop_reader = Reader(_STONE.guardian, _STONE.session, _STONE.conversation, frozenset({shop}))
        letter = post.letters.take(shop_reader, notes.letter_id)
        assert letter.envelope.authority == "information"
        assert letter.envelope.what_comes_in == "code issues"
        assert letter.envelope.destination.repository == shop
        assert submit(post, shop_reader, "no-reply", shop, reply_to=notes.letter_id).status == "no_way_back"


def test_a_finished_channel_letter_is_answered_through_its_topic(tmp_path: Path) -> None:
    clock = Clock()
    later = Reader(_RIVER.guardian, "later-session", "later-chat")
    settings_path(tmp_path).parent.mkdir(parents=True)
    settings_path(tmp_path).write_text('{"schemaVersion":1,"agents":[]}', encoding="utf-8")
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "chat")
        set_test_topic(post, "chat", Topic(id="main", name="Main", purpose="talk", guardians=frozenset({"river"})))
        channel = TestChannel(post, "chat")
        channel.establish_topics()
        letter = channel.bring(OutsideMessage(id="question", topic="main", writer="owner", place="paired", written_at=clock.now)).letter_id
        assert letter is not None
        post.letters.take(_RIVER, letter)
        post.letters.finish(_RIVER, letter, "I will write when it is ready")
        with pytest.raises(PostError, match="Letter not found"):
            submit(post, _STONE, "not-mine", reply_to=letter)
        sent = submit(post, later, "news", reply_to=letter)
        assert [topic.id for topic in sent.topics] == ["main"]
        assert submit(post, _RIVER, "news", reply_to=letter) == sent
        assert post.letters.fetch(later, letter).envelope.state == "done"
        clock.now += 3 * _DAY
        with pytest.raises(PostError, match="deleted or its kept time has ended"):
            submit(post, later, "too-late", reply_to=letter)


def test_queue_retries_independently_and_retains_one_pack_until_last_result(tmp_path: Path) -> None:
    clock = Clock()
    payload = b"attachment"
    manifest = Manifest(text="Work", parts=[Part(part_id="file", display_name="work.txt", size=len(payload), digest=sha256(payload).hexdigest())])
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        for name in ("slow", "fast"):
            set_test_topic(post, "example", Topic(id=name, name=name, purpose="follow"))
        channel = TestChannel(post, "example")
        assert submit(post, _RIVER, "first", manifest=manifest, data=payload).status == "accepted"
        channel.establish_topics()
        slow, fast = post.queue.ready(channel.id)
        post.delivery.record(channel.id, slow.id, Result(status="retry", retry_at=clock.now + 30))
        assert [entry.id for entry in post.queue.ready(channel.id)] == [fast.id]
        assert post.queue.entry("other", fast.id) is None
        assert post.delivery.manifest(channel.id, fast.id) == manifest
        with post.delivery.attachment(channel.id, fast.id, "file").stream as stream:
            assert stream.read() == payload
        post.delivery.record(channel.id, fast.id, Result(status="unconfirmed", message_ids=["maybe"]))
        assert post.queue.ready(channel.id) == []
        assert post.topic_post.filters(_RIVER, None).earlier_unconfirmed == 1
        post.delivery.record(channel.id, fast.id, Result(status="arrived", message_ids=["maybe"]))
        post.delivery.record(channel.id, fast.id, Result(status="failed"))
        assert next(e.result for e in post.history.settled(channel.id) if e.id == fast.id) == Result(status="arrived", message_ids=["maybe"])
        clock.now += 30
        assert [entry.id for entry in post.queue.ready(channel.id)] == [slow.id]
        post.delivery.record(channel.id, slow.id, Result(status="retry", retry_at=clock.now + 4 * _DAY))

    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        packs = tmp_path / ".legion/service/post"
        assert len(list(packs.glob("pack-*"))) == 1
        clock.now += 3 * _DAY - 30
        post.maintain()
        assert post.queue.ready("example") == []
        assert post.history.settled("example")[0].failure == "Delivery time expired"
        assert len(list(packs.glob("pack-*"))) == 1
        clock.now += 3 * _DAY
        post.maintain()
        assert post.history.settled("example") == []
        assert not list(packs.glob("pack-*"))


def test_edit_replaces_waiting_topic_command_and_rechecks_messages(tmp_path: Path) -> None:
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        topic = Topic(id="one", name="First", purpose="follow", what_to_send="Builds")
        set_test_topic(post, "example", topic)
        first = post.queue.ready("example")[0]
        set_test_topic(post, "example", topic.model_copy(update={"name": "Renamed"}))
        newer = post.queue.ready("example")[0]
        assert newer.id != first.id
        assert newer.command == Command(kind="topic_add", topic="one", name="Renamed")
        post.delivery.record("example", first.id, Result(status="done", topic_id="remote-one"))
        renamed = post.queue.ready("example")[0]
        assert renamed.command == Command(kind="topic_update", topic="one", name="Renamed")
        assert renamed.provider_topic == "remote-one"
        post.delivery.record("example", renamed.id, Result(status="done"))
        filters = post.topic_post.filters(_RIVER, None)
        message = Message(id="first", version=filters.version, text_ids=frozenset({filters.texts[0].id}))
        with post.topic_post.send(_RIVER, message, Manifest(text="Build failed")) as sent:
            pass
        assert sent.receipt is not None
        assert sent.receipt.status == "accepted"
        entry = post.queue.ready("example")[0]
        set_test_topic(post, "example", topic.model_copy(update={"name": "Renamed", "what_to_send": "Releases"}))
        current = post.topic_post.filters(_RIVER, None)
        assert current.version != filters.version
        assert current.texts[0].id != filters.texts[0].id
        assert post.queue.entry("example", entry.id) is None
        assert any(item.failure == "The topic changed" for item in post.history.settled("example"))
        with post.topic_post.send(_RIVER, message.model_copy(update={"version": "old"}), Manifest(text="Build failed")) as repeat:
            pass
        assert repeat.receipt == sent.receipt
        with pytest.raises(PostError, match="different message"), post.topic_post.send(_RIVER, message, Manifest(text="Build succeeded")):
            pass


def test_empty_selections_and_lost_capability_stop_topics(tmp_path: Path) -> None:
    shop = tmp_path / "shop"
    shop.mkdir()
    guardians = {"river"}
    with open_test_post(tmp_path, session_exists=lambda _: True, guardian_exists=guardians.__contains__) as post:
        config = add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="any", name="Any", purpose="follow"))
        set_test_topic(post, "example", Topic(id="empty", name="None", purpose="follow", guardians=frozenset()))
        set_test_topic(post, "example", Topic(id="chosen", name="Chosen", purpose="follow", guardians=frozenset({"river"}), repositories=frozenset({shop})))
        TestChannel(post, "example").establish_topics()
        first = submit(post, _RIVER, "first", shop)
        assert [t.id for t in first.topics] == ["any", "chosen"]
        guardians.clear()
        shop.rmdir()
        assert [t.id for t in submit(post, _RIVER, "next").topics] == ["any"]
        post.channels.update_capabilities(config.id, Capabilities(incoming=frozenset({"text"}), modes=frozenset({"topics"})))
        assert post.queue.ready("example") == []
        assert post.topic_post.filters(_RIVER, None).earlier_failed == 3


def test_concurrent_repeats_save_one_receipt_and_all_destinations(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post, ThreadPoolExecutor(2) as workers:
        add_channel(post, "example")
        for name in ("one", "two"):
            set_test_topic(post, "example", Topic(id=name, name=name, purpose="follow"))
        TestChannel(post, "example").establish_topics()
        current = post.topic_post.filters(_RIVER, None)
        message = Message(id="repeat", version=current.version)
        both_staged = Barrier(2, timeout=10)

        def send_once() -> SendReceipt | None:
            with post.topic_post.send(_RIVER, message, Manifest(text="Work")) as submitted:
                both_staged.wait()
            return submitted.receipt

        first, repeated = (workers.submit(send_once) for _ in range(2))
        one, two = first.result(), repeated.result()
        assert one is not None
        assert one == two
        assert [topic.name for topic in one.topics] == ["one", "two"]
        assert [entry.topic for entry in post.queue.ready("example")] == ["one", "two"]
        assert len(list((tmp_path / ".legion/service/post").glob("pack-*"))) == 1


def test_guardian_reply_uses_letters_without_routed_id_conflict(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        with post.letters.upload(_STONE, Mailbox(guardian="river"), "letter", Manifest(text="How is the build?")) as sent:
            pass
        assert sent.letter_id is not None
        post.letters.take(_RIVER, sent.letter_id)
        assert submit(post, _RIVER, "reply", reply_to=sent.letter_id).status == "no_way_back"
        assert submit(post, _RIVER, "reply").status == "nobody"
        with post.letters.upload(_RIVER, Mailbox(guardian="stone"), "reply", Manifest(text="It passed"), reply_to=sent.letter_id) as answer:
            pass
        assert answer.letter_id is not None
        assert post.letters.fetch(_STONE, answer.letter_id).envelope.reply_session == _STONE.session


def test_late_delivery_result_replaces_post_expiry(tmp_path: Path) -> None:
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="one", name="One", purpose="follow"))
        TestChannel(post, "example").establish_topics()
        submit(post, _RIVER, "question")
        entry = post.queue.ready("example")[0]
        clock.now += 3 * _DAY
        post.maintain()
        post.delivery.record("example", entry.id, Result(status="arrived"))
        saved = next(row for row in post.history.settled("example") if row.id == entry.id)
        assert saved.result == Result(status="arrived")
        assert saved.failure is None


def test_only_channels_that_can_carry_the_manifest_get_an_entry(tmp_path: Path) -> None:
    clock = Clock()
    payload = b"recording"
    manifest = Manifest(
        text="Work",
        parts=[
            Part(part_id="file", display_name="work.ogg", size=len(payload), digest=sha256(payload).hexdigest(), type="audio/ogg", voice=True),
        ],
    )
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "files")
        config = add_channel(post, "text")
        post.channels.update_capabilities(config.id, Capabilities(incoming=frozenset({"text"}), outgoing=frozenset({"text"}), modes=frozenset({"topics"})))
        set_test_topic(post, "files", Topic(id="follow", name="Files", purpose="follow"))
        set_test_topic(post, "text", Topic(id="talk", name="Text", purpose="talk", guardians=frozenset({"river"})))
        for name in ("files", "text"):
            TestChannel(post, name).establish_topics()
        receipt = submit(post, _RIVER, "files", manifest=manifest, data=payload)
        assert [topic.name for topic in receipt.topics] == ["Files"]
        assert [(topic.name, topic.reason) for topic in receipt.skipped] == [("Text", "The channel cannot carry this message.")]
        outgoing = post.queue.ready("files")[0]
        assert post.delivery.manifest("files", outgoing.id) == manifest
        assert post.queue.ready("text") == []
        question = TestChannel(post, "text").bring(OutsideMessage(id="q", writer="owner", place="paired", topic="talk", written_at=clock.now))
        assert question.letter_id
        post.letters.take(_RIVER, question.letter_id)
        answer = submit(post, _RIVER, "answer", reply_to=question.letter_id, manifest=manifest, data=payload)
        assert answer.status == "no_way_back"
        assert answer.answer == "The reply topic cannot carry this message."
        post.topics.remove_topic("files", "follow")
        nobody = submit(post, _RIVER, "skip-everything", manifest=manifest, data=payload)
        assert nobody.status == "nobody"
        assert [item.name for item in nobody.skipped] == ["Text"]
        assert submit(post, _RIVER, "skip-everything").status == "accepted"


def test_delivery_results_after_edits_and_reused_ids_keep_the_latest_question(tmp_path: Path) -> None:
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        follow = Topic(id="follow", name="Follow", purpose="follow")
        set_test_topic(post, "example", follow)
        set_test_topic(post, "example", Topic(id="talk", name="Talk", purpose="talk", guardians=frozenset({"river"})))
        channel = TestChannel(post, "example")
        channel.establish_topics()
        submit(post, _RIVER, "first")
        old = {entry.topic: entry for entry in post.queue.ready("example")}
        set_test_topic(post, "example", follow.model_copy(update={"what_to_send": "Other work"}))
        post.maintain()
        post.delivery.record("example", old["follow"].id, Result(status="unconfirmed"))
        assert post.topic_post.filters(_RIVER, None).earlier_unconfirmed == 1
        post.delivery.record("example", old["talk"].id, Result(status="arrived", message_ids=["same"]))
        submit(post, _RIVER, "second")
        new = post.queue.ready("example")[0]
        post.delivery.record("example", new.id, Result(status="arrived", message_ids=["same"]))
        assert post.queue.ready("example") == []
        incoming = OutsideMessage(id="reply", topic="talk", writer="owner", place="paired", written_at=clock.now, answers="same")
        receipt = channel.bring(incoming)
        assert receipt.letter_id
        assert post.letters.fetch(_RIVER, receipt.letter_id).envelope.reply_to == "second"
        clock.now += 3 * _DAY
        post.maintain()
        receipt = channel.bring(incoming.model_copy(update={"id": "after-retention"}))
        assert receipt.letter_id
        assert post.letters.fetch(_RIVER, receipt.letter_id).envelope.answer_missing
        assert submit(post, _RIVER, "second", manifest=Manifest(text="New content")).status == "accepted"


def test_folder_returns_and_uncheckable_guardian_does_not_block_other_mail(tmp_path: Path) -> None:
    clock = Clock()
    shop = tmp_path / "shop"
    shop.mkdir()
    damaged = False

    def guardian_exists(guardian: str) -> bool:
        if guardian == "river" and damaged:
            raise ValueError("linked profile")
        return True

    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock, guardian_exists=guardian_exists) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="repo", name="Repo", purpose="follow", repositories=frozenset({shop}), guardians=frozenset({"river"})))
        set_test_topic(post, "example", Topic(id="any", name="Any", purpose="follow"))
        TestChannel(post, "example").establish_topics()
        submit(post, _RIVER, "waiting", shop)
        shop.rmdir()
        damaged = True
        post.maintain()
        assert [row.topic for row in post.queue.ready("example")] == ["any"]
        assert [item.id for item in submit(post, _STONE, "other").topics] == ["any"]
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock, guardian_exists=guardian_exists) as post:
        shop.mkdir()
        damaged = False
        assert [row.topic for row in post.queue.ready("example")] == ["repo", "any", "any"]
        assert [item.id for item in submit(post, _RIVER, "again", shop).topics] == ["repo", "any"]


def test_topic_lines_of_a_busy_store_wait_no_longer_than_asked(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post, closing(sqlite3.connect(tmp_path / ".legion/service/post/index.sqlite3")) as other:
        other.execute("BEGIN EXCLUSIVE")
        started = time.monotonic()
        with pytest.raises(PostError):
            post.topic_post.preview(_RIVER, None, 0.05)
        assert time.monotonic() - started < 2


def test_a_slow_guardian_check_leaves_the_letter_transaction_free(tmp_path: Path) -> None:
    checking, resume = Event(), Event()

    def guardian_exists(_guardian: str) -> bool:
        checking.set()
        assert resume.wait(5)
        return True

    with open_test_post(tmp_path, session_exists=lambda _: True, guardian_exists=guardian_exists) as post, ThreadPoolExecutor(2) as workers:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="talk", name="Talk", purpose="talk", guardians=frozenset({"river"})))
        filters = workers.submit(post.topic_post.filters, _RIVER, None)
        try:
            assert checking.wait(5)
            with post.letters.upload(_STONE, Mailbox(guardian="river"), "letter", Manifest(text="Work")) as sent:
                pass
            assert sent.letter_id
        finally:
            resume.set()
        filters.result(timeout=5)


def test_topic_deleted_during_add_and_another_topic_rests_in_simple_mode(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="one", name="One", purpose="follow"))
        add = post.queue.ready("example")[0]
        post.topics.remove_topic("example", "one")
        post.delivery.record("example", add.id, Result(status="done", topic_id="remote-one"))
        delete = post.queue.ready("example")[0]
        assert delete.command == Command(kind="topic_delete", topic="one")
        assert delete.provider_topic == "remote-one"
        post.delivery.record("example", delete.id, Result(status="done"))
        with pytest.raises(PostError, match="was deleted"):
            set_test_topic(post, "example", Topic(id="one", name="One", purpose="follow"))

        set_test_topic(post, "example", Topic(id="two", name="Two", purpose="follow"))
        old = post.queue.ready("example")[0]
        post.delivery.record("example", old.id, Result(status="done", topic_id="remote-two"))
        set_test_topic(post, "example", Topic(name="Outer", purpose="follow"))
        post.channels.change_channel("example", ChannelChange(mode="simple"))
        receipt = submit(post, _RIVER, "outer")
        assert [item.name for item in receipt.topics] == ["Outer"]
        assert [(item.name, item.reason) for item in receipt.skipped] == [("Two", "This topic rests in simple mode.")]
        assert all(entry.topic is None for entry in post.queue.ready("example"))
        post.channels.change_channel("example", ChannelChange(mode="topics"))
        restored = next(entry for entry in post.queue.ready("example") if entry.topic == "two")
        assert restored.provider_topic == "remote-two"
        assert [item.name for item in submit(post, _RIVER, "both").topics] == ["Two", "Outer"]
        paired = post.channels.configuration("example")
        post.channels.remove_channel("example", frozenset(topic.id for topic in post.topics.saved_topics("example")))
        assert post.queue.ready("example") == []
        assert submit(post, _RIVER, "nobody").status == "nobody"
        assert post.channels.connect(channel_setup(paired)).id == "example-2"


@pytest.mark.parametrize("delete_while_resting", [False, True])
def test_a_topic_deletion_waits_through_simple_mode(tmp_path: Path, delete_while_resting: bool) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="shop", name="Shop", purpose="follow"))
        TestChannel(post, "example").establish_topics()
        if delete_while_resting:
            post.channels.change_channel("example", ChannelChange(mode="simple"))
        command = post.topics.remove_topic("example", "shop")
        if not delete_while_resting:
            post.channels.change_channel("example", ChannelChange(mode="simple"))

        assert command is not None
        assert all(entry.id != command for entry in post.queue.ready("example"))
        assert any(entry.id == command for entry in post.queue.pending("example"))
        post.channels.change_channel("example", ChannelChange(mode="topics"))
        [delete] = [entry for entry in post.queue.ready("example") if entry.topic == "shop"]
        assert delete.id == command
        assert delete.command == Command(kind="topic_delete", topic="shop")
        assert delete.provider_topic == "remote-shop"


@pytest.mark.parametrize("stale_choice", [False, True])
def test_news_leaves_out_a_resting_topic_with_its_own_text(tmp_path: Path, stale_choice: bool) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="shop", name="Shop", purpose="follow", what_to_send="Only releases"))
        set_test_topic(post, "example", Topic(name="Outer", purpose="follow"))
        TestChannel(post, "example").establish_topics()
        [shop] = post.topic_post.filters(_RIVER, None).texts
        post.channels.change_channel("example", ChannelChange(mode="simple"))

        filters = post.topic_post.filters(_RIVER, None)
        news = Message(id="news", version=filters.version, text_ids=frozenset({shop.id} if stale_choice else ()))
        with post.topic_post.send(_RIVER, news, Manifest(text="Work")) as sent:
            pass

        assert sent.receipt is not None
        assert sent.receipt.status == ("current" if stale_choice else "accepted")
        assert sent.receipt.skipped == []


def test_old_messages_stay_out_of_a_changed_topic(tmp_path: Path) -> None:
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        talk = Topic(id="talk", name="Talk", purpose="talk", guardians=frozenset({"river"}))
        set_test_topic(post, "example", talk)
        channel = TestChannel(post, "example")
        channel.establish_topics()
        late = OutsideMessage(id="late", topic="talk", writer="owner", place="paired", written_at=clock.now, answers="unknown")
        clock.now += 10
        set_test_topic(post, "example", talk.model_copy(update={"guardians": frozenset({"stone"})}))
        assert channel.bring(late).status == "changed"


def test_an_outdated_guardian_check_keeps_the_new_choice(tmp_path: Path) -> None:
    talk = Topic(id="talk", name="Talk", purpose="talk", guardians=frozenset({"river"}))
    known = True

    def guardian_exists(_guardian: str) -> bool:
        nonlocal known
        if known:
            return True
        known = True
        set_test_topic(post, "example", talk.model_copy(update={"name": "Chosen again"}))
        return False

    with open_test_post(tmp_path, session_exists=lambda _: True, guardian_exists=guardian_exists) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", talk)
        TestChannel(post, "example").establish_topics()
        known = False
        post.maintain()
        assert submit(post, _RIVER, "work").status == "accepted"


def test_outside_repeat_precedes_capability_checks_and_forwarded_text_is_information(tmp_path: Path) -> None:
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        config = add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="talk", name="Talk", purpose="talk", guardians=frozenset({"river"})))
        channel = TestChannel(post, "example")
        message = OutsideMessage(id="forward", topic="talk", writer="owner", place="paired", written_at=clock.now + 120, forwarded=True, sender="Reader")
        receipt = channel.bring(message)
        assert receipt.letter_id
        letter = post.letters.fetch(_RIVER, receipt.letter_id).envelope
        assert (letter.source_name, letter.authority) == ("Reader", "information")
        set_test_channel(post, config.model_copy(update={"own_program": True}))
        post.channels.update_capabilities(config.id, Capabilities(outgoing=frozenset({"text"}), modes=frozenset({"topics"})))
        assert channel.bring(message) == receipt
        with pytest.raises(PostError, match="time or topic"):
            channel.bring(message.model_copy(update={"id": "new"}))


def test_entries_ready_callback_sees_committed_queue(tmp_path: Path) -> None:
    signals: list[list[Command | None]] = []

    def signal(channel: str) -> None:
        signals.append([entry.command for entry in post.queue.ready(channel)])

    with open_test_post(tmp_path, session_exists=lambda _: True, entries_ready=signal) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="one", name="One", purpose="follow"))
        assert signals == [[Command(kind="topic_add", topic="one", name="One")]]
        TestChannel(post, "example").establish_topics()
        submit(post, _RIVER, "send")
        assert signals[-1] == [None]
        count = len(signals)
        submit(post, _RIVER, "send")
        assert len(signals) == count


def test_maintenance_signals_only_queue_changes_and_due_retries(tmp_path: Path) -> None:
    clock = Clock()
    signals: list[str] = []
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock, entries_ready=signals.append) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="one", name="One", purpose="follow"))
        [entry] = post.queue.ready("example")
        post.maintain()
        signals.clear()
        for _ in range(3):
            post.maintain()
        assert not signals
        post.delivery.record("example", entry.id, Result(status="retry", retry_at=clock.now + 10))
        post.maintain()
        signals.clear()
        post.maintain()
        assert not signals
        clock.now += 10
        post.maintain()
        post.maintain()
        assert signals == ["example"]
        post.delivery.record("example", entry.id, Result(status="retry", retry_at=clock.now + 2))
        signals.clear()
        clock.now += 5
        post.maintain()
        assert signals == ["example"]


def test_only_a_message_that_the_program_never_took_fails_without_an_answer(tmp_path: Path) -> None:
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        for name in ("taken", "left"):
            set_test_topic(post, "example", Topic(id=name, name=name, purpose="follow"))
        TestChannel(post, "example").establish_topics()
        submit(post, _RIVER, "question")
        entries = {entry.topic: entry for entry in post.queue.ready("example")}
        post.delivery.manifest("example", entries["taken"].id)
        clock.now += 3 * _DAY
        post.maintain()
        history = {entry.topic: entry for entry in post.history.settled("example")}
        assert history["taken"].result == Result(status="unconfirmed")
        assert history["left"].result == Result(status="failed")
        assert (post.topic_post.filters(_RIVER, None).earlier_failed, post.topic_post.filters(_RIVER, None).earlier_unconfirmed) == (1, 1)
        with pytest.raises(PostError, match="Only a failed"):
            post.history.resend("example", entries["taken"].id)


def test_a_message_counts_as_taken_only_when_its_content_was_read(tmp_path: Path) -> None:
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="one", name="One", purpose="follow"))
        TestChannel(post, "example").establish_topics()
        submit(post, _RIVER, "question")
        [entry] = post.queue.ready("example")
        # Neither names a file that exists, nor reads the text.
        assert post.delivery.pack("example", entry.id).manifest.parts == []
        with pytest.raises(PostError, match="Choose a file"):
            post.delivery.attachment("example", entry.id, "missing")
        clock.now += 3 * _DAY
        post.maintain()
        [saved] = [item for item in post.history.settled("example") if item.kind == "message"]
        assert saved.result == Result(status="failed")


def test_a_message_taken_before_its_topic_changed_may_have_arrived(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        add_channel(post, "example")
        topic = Topic(id="one", name="One", purpose="follow")
        set_test_topic(post, "example", topic)
        TestChannel(post, "example").establish_topics()
        submit(post, _RIVER, "question")
        [entry] = post.queue.ready("example")
        post.delivery.manifest("example", entry.id)
        set_test_topic(post, "example", topic.model_copy(update={"what_to_send": "Other work"}))
        post.maintain()
        [saved] = [item for item in post.history.settled("example") if item.kind == "message"]
        assert saved.result == Result(status="unconfirmed")


def test_sent_again_stays_whatever_the_program_reports_late(tmp_path: Path) -> None:
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="one", name="One", purpose="follow"))
        TestChannel(post, "example").establish_topics()
        submit(post, _RIVER, "question")
        [original] = post.queue.ready("example")
        clock.now += 3 * _DAY
        post.maintain()
        post.history.resend("example", original.id)
        with closing(sqlite3.connect(tmp_path / ".legion/service/post/index.sqlite3")) as db:
            assert db.execute("SELECT failure_code FROM entries WHERE id = ?", [original.id]).fetchone() == ("expired",)
        post.delivery.record("example", original.id, Result(status="unconfirmed"))
        post.delivery.record("example", original.id, Result(status="failed"))
        assert [item for item in post.history.settled("example") if item.kind == "message"] == []
        with pytest.raises(PostError, match="Only a failed"):
            post.history.resend("example", original.id)
        with closing(sqlite3.connect(tmp_path / ".legion/service/post/index.sqlite3")) as db:
            assert db.execute("SELECT outcome, superseded FROM entries WHERE id = ?", [original.id]).fetchone() == ("failed", "resent")
