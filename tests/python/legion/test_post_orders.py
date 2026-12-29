from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Literal

import pytest
from legion.core._place import repository_root
from legion.services.post.channels import (
    Capabilities,
    CapabilitySwitch,
    ChannelChange,
    MenuChange,
    OutsideMessage,
    Pick,
    Result,
    Topic,
    TopicChange,
)
from legion.services.post.letters import (
    InboxSelection,
    Manifest,
    PostError,
    PostServices,
    Reader,
)
from post_fixtures import (
    open_test_post,
    set_test_topic,
    skill_source,
)
from test_post import part
from test_post_topics import (
    Clock,
    TestChannel,
    add_channel,
    submit,
)
from test_repository import git

_DAY = 24 * 60 * 60
_RIVER = Reader("river", "river-session", "river-chat")
_OTHER = Reader("river", "other-session", "other-chat")


class Orders:
    # A talk topic of River in one channel, and what the owner writes there.

    def __init__(self, post: PostServices, clock: Clock, *, repositories: frozenset[Path] | None = None, channel: str = "example", own_program: bool = False) -> None:
        self.post = post
        self.clock = clock
        self.id = channel
        add_channel(post, channel, own_program=own_program)
        set_test_topic(post, channel, Topic(id="talk", name="Build chat", purpose="talk", guardians=frozenset({"river"}), repositories=repositories))
        self.channel = TestChannel(post, channel)
        if own_program:
            issued = post.keys.issue(channel)
            self.channel.grant = post.keys.authenticate(f"Bearer {issued.value}")
        self.channel.establish_topics()
        self.sent = 0

    def revision(self, topic: str | None = "talk") -> str:
        [status] = [item for item in self.post.topics.topic_statuses(self.id) if item.id == topic]
        return status.revision

    def grant(self) -> None:
        self.post.orders.allow(self.id, "talk", self.revision())

    def allow(self) -> None:
        self.grant()
        self.clock.now += 61  # A stated time counts a minute earlier.

    def message(self, *, age: float = 0, **fields: object) -> OutsideMessage:
        self.sent += 1
        return OutsideMessage.model_validate({"id": f"m{self.sent}", "topic": "talk", "writer": "owner", "place": "paired", "written_at": self.clock.now - age, **fields})

    def bring(self, message: OutsideMessage, text: str = "Merge it") -> str:
        receipt = self.channel.bring(message, Manifest(text=text))
        assert receipt.letter_id is not None, receipt
        return receipt.letter_id

    def write(self, text: str = "Merge it", *, age: float = 0, **fields: object) -> str:
        return self.bring(self.message(age=age, **fields), text)

    def level(self, letter_id: str) -> str:
        return self.post.inbox.letter(letter_id).envelope.authority

    def allowed(self, letter_id: str, repository: Path | None = None, reader: Reader = _RIVER) -> bool:
        answer = self.post.orders.check(reader, letter_id, repository)
        assert answer.allowed == (answer.answer is None)
        assert answer.allowed or "sk the owner" in (answer.answer or "")
        return answer.allowed


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def guardians() -> set[str]:
    return {"river", "stone"}


@pytest.fixture
def post(tmp_path: Path, clock: Clock, guardians: set[str]) -> Iterator[PostServices]:
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock, guardian_exists=lambda name: name in guardians) as store:
        yield store


def folder(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    path.mkdir()
    return path


def test_the_session_that_holds_an_open_order_is_allowed(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    plain = orders.write()
    orders.allow()
    order = orders.write()
    assert (orders.level(plain), orders.level(order)) == ("owner_word", "order")

    assert not orders.allowed(order)  # nobody has taken it
    post.letters.take(_RIVER, order)
    post.letters.take(_RIVER, plain)
    assert orders.allowed(order)
    assert not orders.allowed(plain)
    assert not orders.allowed(order, reader=_OTHER)
    assert not orders.allowed("0" * 32)

    post.letters.put_back(_RIVER, order, post.letters.fetch(_RIVER, order).envelope.taken_at or 0)
    assert not orders.allowed(order)
    post.letters.take(_OTHER, order)
    assert orders.allowed(order, reader=_OTHER)
    assert not orders.allowed(order)
    post.letters.finish(_OTHER, order)
    assert not orders.allowed(order, reader=_OTHER)


@pytest.mark.parametrize("text", ["Do not merge", "ℹ️", "①", "/status"])
def test_edit_ends_the_order_that_a_guardian_already_holds(post: PostServices, clock: Clock, text: str) -> None:
    orders = Orders(post, clock)
    config = post.channels.configuration(orders.id)
    post.channels.update_capabilities(config.id, config.capabilities.model_copy(update={"incoming": frozenset({"text", "menu"})}))
    orders.allow()
    original = orders.message()
    letter = orders.bring(original)
    post.letters.take(_RIVER, letter)
    assert orders.allowed(letter)

    edit = orders.message(edits=original.id)
    receipt = orders.channel.bring(edit, Manifest(text=text))

    assert orders.level(letter) == "information"
    result = post.orders.check(_RIVER, letter, None)
    assert not result.allowed
    assert "a newer version" in (result.answer or "")
    assert "Post may not have kept it" in (result.answer or "")
    if text == "/status":
        assert receipt.action == "status"
    else:
        assert receipt.letter_id is not None
        assert orders.level(receipt.letter_id) == ("order" if text == "Do not merge" else "information")


def test_an_edit_ends_an_order_even_when_the_inbox_is_full(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    post.channel.waiting_per_topic = 1
    orders.allow()
    original = orders.message()
    letter = orders.bring(original)
    post.letters.take(_RIVER, letter)
    assert orders.allowed(letter)
    with pytest.raises(PostError, match="Wait for existing messages"):
        orders.write()

    with pytest.raises(PostError, match="Wait for existing messages") as refused:
        orders.write("Do not merge", edits=original.id)

    assert refused.value.code == "backlog"
    assert not orders.allowed(letter)


def test_edits_respect_the_topic_limit_even_without_originals(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    post.channel.waiting_per_topic = 3
    for index in range(3):
        orders.write(edits=f"missing-{index}")

    with pytest.raises(PostError, match="Wait for existing messages") as refused:
        orders.write(edits="another-missing")

    assert refused.value.code == "backlog"


@pytest.mark.parametrize("own_program", [False, True])
@pytest.mark.parametrize("at_rate_limit", [False, True])
def test_an_unchanged_edit_keeps_the_order_and_letter(post: PostServices, clock: Clock, own_program: bool, at_rate_limit: bool) -> None:
    orders = Orders(post, clock, own_program=own_program)
    post.channel.waiting_per_topic = 1
    orders.allow()
    original = orders.message()
    letter = orders.bring(original, "Fix the page")
    post.letters.take(_RIVER, letter)
    assert orders.allowed(letter)
    before = post.inbox.letter(letter)
    if at_rate_limit:
        post.channel.messages_per_minute = 1

    edit = orders.message(edits=original.id)
    receipt = orders.channel.bring(edit, Manifest(text="Fix the page"))

    assert receipt.status == "dropped"
    assert receipt.answer is None
    assert orders.channel.bring(edit, Manifest(text="Fix the page")) == receipt
    assert orders.allowed(letter)
    assert post.inbox.letter(letter) == before
    assert post.inbox.envelopes() == [before.envelope]


def test_an_edit_with_an_unverified_file_ends_the_order_and_saves_the_edit(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    orders.allow()
    original = orders.message()
    source = skill_source(post, orders.id)
    data = b"the same file"
    manifest = Manifest(text="Fix the page", parts=[part(data)])
    with post.channel.bring(source, original, manifest) as first:
        first.upload.start("file")
        first.upload.write(data)
        first.upload.end()
    assert first.receipt is not None
    assert first.receipt.letter_id is not None
    letter = first.receipt.letter_id
    post.letters.take(_RIVER, letter)
    assert orders.allowed(letter)

    with post.channel.bring(source, orders.message(edits=original.id), manifest) as second:
        assert not orders.allowed(letter)
        second.upload.start("file")
        second.upload.write(data)
        second.upload.end()

    assert second.receipt is not None
    assert second.receipt.letter_id is not None
    replacement = second.receipt.letter_id
    assert post.letters.take(_RIVER, replacement).manifest == manifest
    assert orders.allowed(replacement)
    assert not orders.allowed(letter)


def test_an_edit_matching_a_late_original_ends_the_other_order(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock, own_program=True)
    post.channel.messages_per_minute = 1
    orders.allow()
    orders.write("Check the build")
    original = orders.message()
    with pytest.raises(PostError, match="Wait before sending more messages") as refused:
        orders.bring(original, "Do not merge")
    assert refused.value.code == "rate"

    clock.now += 61
    edit = orders.write("Merge it", edits=original.id)
    post.letters.take(_RIVER, edit)
    assert orders.allowed(edit)

    clock.now += 61
    letter = orders.bring(original, "Do not merge")
    post.letters.take(_RIVER, letter)

    assert not orders.allowed(letter)
    assert orders.allowed(edit)

    receipt = orders.channel.bring(orders.message(edits=original.id), Manifest(text="Do not merge"))

    assert receipt.status == "dropped"
    assert receipt.answer is None
    assert not orders.allowed(edit)
    assert orders.level(letter) == "owner_word"


def test_a_same_text_edit_with_another_quote_ends_the_order(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock, own_program=True)
    for question in ("first", "second"):
        assert submit(post, _RIVER, question).status == "accepted"
        [entry] = post.queue.ready(orders.id)
        post.delivery.record(orders.id, entry.id, Result(status="arrived", message_ids=[f"remote-{question}"]))
    orders.allow()
    original = orders.message(answers="remote-first")
    letter = orders.bring(original)
    assert post.letters.take(_RIVER, letter).envelope.reply_to == "first"
    assert orders.allowed(letter)

    replacement = orders.write(edits=original.id, answers="remote-second")

    assert not orders.allowed(letter)
    assert post.letters.take(_RIVER, replacement).envelope.reply_to == "second"
    assert orders.allowed(replacement)


@pytest.mark.parametrize("finished", [False, True], ids=["open", "finished"])
@pytest.mark.parametrize("answers", ["remote-question", None], ids=["expired-quote", "no-quote"])
def test_an_unchanged_edit_keeps_the_letter_after_its_quote_expires(post: PostServices, clock: Clock, finished: bool, answers: str | None) -> None:
    orders = Orders(post, clock, own_program=True)
    orders.allow()
    assert submit(post, _RIVER, "question").status == "accepted"
    [question] = post.queue.ready(orders.id)
    post.delivery.record(orders.id, question.id, Result(status="arrived", message_ids=["remote-question"]))
    original = orders.message(answers="remote-question")
    letter = orders.bring(original)
    assert post.letters.take(_RIVER, letter).envelope.reply_to == "question"
    assert orders.allowed(letter)
    if finished:
        post.letters.finish(_RIVER, letter)

    clock.now += 3 * _DAY + 1
    post.queue.maintain()
    assert not post.history.settled(orders.id)
    before = post.inbox.letter(letter)

    receipt = orders.channel.bring(orders.message(edits=original.id, answers=answers), Manifest(text="Merge it"))

    assert receipt.status == "dropped"
    assert receipt.answer is None
    assert post.inbox.letter(letter) == before
    assert post.inbox.envelopes() == ([] if finished else [before.envelope])
    assert orders.allowed(letter) == (not finished)


@pytest.mark.parametrize("fields", [{"sender": "Another person"}, {"forwarded": True}, {"informational": True}])
def test_a_same_text_edit_without_the_owners_word_ends_the_order(post: PostServices, clock: Clock, fields: dict[str, Any]) -> None:
    orders = Orders(post, clock, own_program=True)
    orders.allow()
    original = orders.message()
    letter = orders.bring(original)
    post.letters.take(_RIVER, letter)
    assert orders.allowed(letter)

    replacement = orders.write(edits=original.id, **fields)

    assert not orders.allowed(letter)
    assert post.letters.take(_RIVER, replacement).envelope.authority == "information"
    assert not orders.allowed(replacement)


def test_an_edit_ends_an_order_even_when_the_minute_limit_refuses_it(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    post.channel.messages_per_minute = 1
    orders.allow()
    original = orders.message()
    letter = orders.bring(original)
    post.letters.take(_RIVER, letter)
    assert orders.allowed(letter)

    with pytest.raises(PostError, match="Wait before sending more messages") as refused:
        orders.write("Do not merge", edits=original.id)

    assert refused.value.code == "rate"
    assert not orders.allowed(letter)


def test_a_topic_of_one_repository_covers_only_that_one(post: PostServices, clock: Clock, tmp_path: Path) -> None:
    shop, blog = folder(tmp_path, "shop"), folder(tmp_path, "blog")
    orders = Orders(post, clock, repositories=frozenset({shop}))
    orders.allow()
    order = orders.write()
    post.letters.take(_RIVER, order)
    assert orders.allowed(order, shop)
    assert not orders.allowed(order, blog)
    assert not orders.allowed(order, None)


def test_a_topic_of_any_repository_covers_each_and_none(post: PostServices, clock: Clock, tmp_path: Path) -> None:
    orders = Orders(post, clock)
    orders.allow()
    order = orders.write()
    post.letters.take(_RIVER, order)
    assert orders.allowed(order, folder(tmp_path, "shop"))
    assert orders.allowed(order, None)
    assert not orders.allowed(order, tmp_path / "missing")
    assert not orders.allowed(order, Path("shop"))


def repository(path: Path) -> Path:
    path.mkdir()
    git(path, "init", "--quiet")
    git(path, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--quiet", "--allow-empty", "-m", "Fixture")
    return path


@pytest.mark.integration
def test_a_worktree_and_another_spelling_are_the_same_repository(tmp_path: Path, clock: Clock) -> None:
    shop, home = repository(tmp_path / "shop"), folder(tmp_path, "home")
    linked = tmp_path / "shop-fix"
    git(shop, "worktree", "add", "--quiet", str(linked))
    with open_test_post(home, session_exists=lambda _: True, clock=clock, guardian_exists=lambda _: True, repository_root=partial(repository_root, home=home)) as store:
        orders = Orders(store, clock, repositories=frozenset({shop}))
        orders.allow()
        order = orders.write()
        store.letters.take(_RIVER, order)
        assert orders.allowed(order, linked)
        assert orders.allowed(order, linked / ".." / "shop")
        assert not orders.allowed(order, repository(tmp_path / "blog"))


@pytest.mark.parametrize(
    ("text", "fields"),
    [
        ("Merge it", {"sender": "Another person"}),
        ("Merge it", {"sender": ""}),
        ("Merge it", {"forwarded": True}),
        ("Sticker: 😉", {"informational": True}),
        ("👍 1️⃣", {}),
    ],
    ids=["named sender", "blank name", "forwarded", "sticker", "emojis"],
)
def test_only_the_owners_own_word_is_an_order(post: PostServices, clock: Clock, text: str, fields: dict[str, Any]) -> None:
    orders = Orders(post, clock)
    orders.allow()
    letter = orders.write(text, **fields)
    assert orders.level(letter) == "information"
    post.letters.take(_RIVER, letter)
    assert not orders.allowed(letter)


def test_an_order_is_written_a_minute_after_the_right_and_at_most_three_days_ago(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    orders.grant()
    clock.now += 60
    assert orders.level(orders.write()) == "owner_word"
    clock.now += 1
    assert orders.level(orders.write()) == "order"
    clock.now += 10 * _DAY
    assert orders.level(orders.write(age=3 * _DAY - 61)) == "order"
    assert orders.level(orders.write(age=3 * _DAY - 60)) == "owner_word"
    assert orders.level(orders.write("Merge the edit", edits="m1")) == "order"
    assert orders.level(orders.write("Merge the old edit", age=3 * _DAY, edits="m1")) == "owner_word"


def test_the_owners_word_without_a_right_says_to_write_it_again_when_orders_is_on(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    before = orders.write()
    orders.grant()
    early = orders.write()
    post.letters.take(_RIVER, before)
    post.letters.take(_RIVER, early)
    first = datetime.fromtimestamp(((clock.now + 60) // 60 + 1) * 60, UTC).astimezone()

    for letter in (before, early):
        answer = post.orders.check(_RIVER, letter, None).answer or ""
        assert "ask the owner to write it again" in answer
        assert f"Messages written from {first:%H:%M} count." in answer
    post.orders.withdraw("example", "talk")
    assert "write it again" not in (post.orders.check(_RIVER, early, None).answer or "")


def test_a_topic_that_moved_to_another_guardian_gives_no_advice_to_the_old_holder(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    early = orders.write()
    post.letters.take(_RIVER, early)
    post.topics.change_topic(orders.id, "talk", TopicChange(guardians=Pick(action="only", value="stone")))
    orders.allow()

    assert "write it again" not in (post.orders.check(_RIVER, early, None).answer or "")


def test_the_advice_is_given_only_for_a_repository_that_the_topic_allows(post: PostServices, clock: Clock, tmp_path: Path) -> None:
    shop, blog = folder(tmp_path, "shop"), folder(tmp_path, "blog")
    orders = Orders(post, clock, repositories=frozenset({shop}))
    early = orders.write()
    post.letters.take(_RIVER, early)
    orders.grant()

    assert "write it again" in (post.orders.check(_RIVER, early, shop).answer or "")
    for other in (blog, None):
        assert "write it again" not in (post.orders.check(_RIVER, early, other).answer or "")


def test_the_minute_that_the_answer_names_comes_after_the_cutoff(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    clock.now = 1200.0
    orders.grant()
    early = orders.write()
    post.letters.take(_RIVER, early)
    named = datetime.fromtimestamp(1320, UTC).astimezone()

    assert f"Messages written from {named:%H:%M} count." in (post.orders.check(_RIVER, early, None).answer or "")
    clock.now = 1320.0
    assert orders.level(orders.write()) == "order"


def test_the_word_of_somebody_else_is_never_asked_to_be_written_again(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    orders.allow()
    letter = orders.write(sender="Another person")
    post.letters.take(_RIVER, letter)
    assert "write it again" not in (post.orders.check(_RIVER, letter, None).answer or "")


@pytest.mark.parametrize("off_first", [False, True], ids=["given", "given again"])
def test_a_right_given_while_a_message_arrives_does_not_make_it_an_order(post: PostServices, clock: Clock, off_first: bool) -> None:
    orders = Orders(post, clock)
    if off_first:
        orders.allow()
    else:
        clock.now += 61
    message = orders.message(written_at=clock.now + 100)
    with post.channel.bring(skill_source(post, "example"), message, Manifest(text="Merge it")) as submission:
        post.orders.withdraw("example", "talk")
        orders.grant()
        clock.now += 120
    assert submission.receipt is not None
    assert submission.receipt.letter_id is not None
    assert orders.level(submission.receipt.letter_id) == "owner_word"


def test_a_repeat_after_the_receipt_is_gone_is_never_a_second_order(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    orders.allow()
    message = orders.message(written_at=clock.now + 50)
    first = orders.bring(message)
    assert orders.level(first) == "order"
    clock.now += 3 * _DAY
    repeat = orders.bring(message)
    assert repeat != first
    assert orders.level(repeat) == "owner_word"


def test_a_time_far_ahead_of_the_arrival_is_not_an_order(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    orders.allow()
    assert orders.level(orders.write(age=-60)) == "order"
    assert orders.level(orders.write(age=-61)) == "owner_word"


def test_a_program_clock_that_is_ahead_does_not_make_an_order_of_an_older_message(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock, own_program=True)
    clock.now += 120
    orders.grant()
    clock.now += 30
    assert orders.level(orders.write(age=-50)) == "owner_word"
    clock.now += 31
    assert orders.level(orders.write(age=-50)) == "order"


def test_a_prepared_text_of_the_menu_counts_as_typed_text(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    config = post.channels.configuration("example")
    capabilities = config.capabilities.model_copy(update={"incoming": frozenset({"text", "menu"})})
    post.channels.update_capabilities(config.id, capabilities)
    post.channels.change_channel("example", ChannelChange(menu=MenuChange(id="merge", add=True, command="merge", description="Merge", text="Merge it")))
    orders.allow()
    original = orders.message(menu="merge")
    letter = orders.bring(original, "/merge")
    post.letters.take(_RIVER, letter)
    assert orders.allowed(letter)
    receipt = orders.channel.bring(orders.message(edits=original.id, menu="merge"), Manifest(text="/merge"))
    assert receipt.status == "dropped"
    assert receipt.answer is None
    assert orders.allowed(letter)
    assert orders.level(orders.write("/merge", menu="merge", sender="Another person")) == "information"
    post.channels.change_channel("example", ChannelChange(menu=MenuChange(id="merge", text="Release it")))
    clock.now += 60
    assert orders.level(orders.write("/merge", menu="merge")) == "owner_word"
    clock.now += 1
    assert orders.level(orders.write("/merge", menu="merge")) == "order"


Act = Callable[[Orders, Path], object]


def _topic(change: TopicChange) -> Act:
    return lambda orders, _: orders.post.topics.change_topic(orders.id, "talk", change)


def _another_repository(orders: Orders, home: Path) -> None:
    _topic(TopicChange(repositories=Pick(action="only", value=str(folder(home, "shop")))))(orders, home)


def _remove_channel(orders: Orders, _: Path) -> None:
    assert orders.post.channels.remove_channel(orders.id, frozenset({"talk"})) is None


def _switch_text_back(orders: Orders, on: bool) -> None:
    for value in ("files", "text"):
        switch = CapabilitySwitch(group="outgoing", value=value, on=on)
        orders.post.channels.change_channel(orders.id, ChannelChange(capability=switch, ends=frozenset({None, "talk"})))


ENDS: dict[str, Act] = {
    "guardian": _topic(TopicChange(guardians=Pick(action="only", value="stone"))),
    "repository": _another_repository,
    "purpose": _topic(TopicChange(purpose="follow")),
    "capability": lambda orders, _: _switch_text_back(orders, False),
    "topic removed": lambda orders, _: orders.post.topics.remove_topic(orders.id, "talk"),
    "channel removed": _remove_channel,
    "simple mode": lambda orders, _: orders.post.channels.change_channel(orders.id, ChannelChange(mode="simple", ends=frozenset({"talk"}))),
    "switched off": lambda orders, _: orders.post.orders.withdraw(orders.id, "talk"),
}


def open_orders(orders: Orders) -> tuple[str, str, str]:
    orders.allow()
    new, taken, done = orders.write("New"), orders.write("Taken"), orders.write("Done")
    orders.post.letters.take(_RIVER, taken)
    orders.post.letters.take(_RIVER, done)
    orders.post.letters.finish(_RIVER, done)
    assert orders.allowed(taken)
    return new, taken, done


@pytest.mark.parametrize("reason", ENDS)
def test_when_the_right_ends_open_orders_are_information_at_once(post: PostServices, clock: Clock, tmp_path: Path, reason: str) -> None:
    orders = Orders(post, clock, own_program=reason in {"capability", "channel removed"})
    new, taken, done = open_orders(orders)
    ENDS[reason](orders, tmp_path)
    assert [orders.level(item) for item in (new, taken, done)] == ["information", "information", "order"]
    assert not orders.allowed(taken)


def test_a_deleted_guardian_ends_the_right(post: PostServices, clock: Clock, guardians: set[str]) -> None:
    orders = Orders(post, clock)
    new, taken, _ = open_orders(orders)
    guardians.remove("river")
    orders.channel.bring(OutsideMessage(id="later", topic="talk", writer="owner", place="paired", written_at=clock.now + 1))
    guardians.add("river")
    assert [orders.level(item) for item in (new, taken)] == ["information", "information"]
    assert not orders.allowed(taken)


@pytest.mark.parametrize("reason", ["guardian", "switched off", "capability"])
def test_a_new_right_does_not_revive_old_orders(post: PostServices, clock: Clock, tmp_path: Path, reason: str) -> None:
    orders = Orders(post, clock, own_program=reason == "capability")
    new, taken, _ = open_orders(orders)
    ENDS[reason](orders, tmp_path)
    if reason == "guardian":
        _topic(TopicChange(guardians=Pick(action="only", value="river")))(orders, tmp_path)
    if reason == "capability":
        _switch_text_back(orders, True)
    orders.allow()
    assert [orders.level(item) for item in (new, taken)] == ["information", "information"]
    assert not orders.allowed(taken)
    assert orders.level(orders.write()) == "order"


def test_a_new_name_and_a_second_yes_keep_the_right(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    _, taken, _ = open_orders(orders)
    orders.post.topics.change_topic("example", "talk", TopicChange(name="Releases"))
    orders.allow()
    assert orders.level(taken) == "order"
    assert orders.allowed(taken)


def test_a_new_key_turns_open_orders_into_information_and_keeps_the_right(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock, own_program=True)
    other = Orders(post, clock, channel="other")
    new, taken, done = open_orders(orders)
    other.allow()
    elsewhere = other.write()
    issued = post.keys.issue("example")
    orders.channel.grant = post.keys.authenticate(f"Bearer {issued.value}")
    assert [orders.level(item) for item in (new, taken, done, elsewhere)] == ["information", "information", "order", "order"]
    assert not orders.allowed(taken)
    clock.now += 61
    assert orders.level(orders.write()) == "order"


def test_a_letter_given_to_a_guardian_is_no_longer_an_order(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    orders.allow()
    order = orders.write()
    for guardian in ("stone", "river"):
        revision = post.inbox.letter(order).envelope.revision
        assert post.inbox.change(InboxSelection(letter_id=order, revision=revision), "give", guardian)
    assert orders.level(order) == "information"
    post.letters.take(_RIVER, order)
    assert not orders.allowed(order)


Change = Callable[[PostServices, Path], object]


def _outside(change: TopicChange) -> Change:
    return lambda post, _: post.topics.change_topic("example", None, change)


def _channel(change: ChannelChange) -> Change:
    return lambda post, _: post.channels.change_channel("example", change)


SHOWN: dict[str, Change] = {
    "mode": _channel(ChannelChange(mode="simple", ends=frozenset({"talk"}))),
    "capability": _channel(ChannelChange(capability=CapabilitySwitch(group="incoming", value="files", on=False))),
    "guardian": _outside(TopicChange(guardians=Pick(action="only", value="stone"))),
    "repository": lambda post, home: _outside(TopicChange(repositories=Pick(action="only", value=str(folder(home, "shop")))))(post, home),
    "topic name": _outside(TopicChange(name="Releases")),
    "channel name": _channel(ChannelChange(name="Releases")),
}


@pytest.mark.parametrize("change", SHOWN)
def test_a_yes_to_what_another_window_changed_switches_nothing_on(post: PostServices, clock: Clock, tmp_path: Path, change: str) -> None:
    orders = Orders(post, clock, own_program=change == "capability")
    set_test_topic(post, "example", Topic(name="example", purpose="talk", guardians=frozenset({"river"})))
    seen = orders.revision(None)
    SHOWN[change](post, tmp_path)
    with pytest.raises(PostError, match="Nothing was switched on") as refused:
        post.orders.allow("example", None, seen)
    assert refused.value.code == "conflict"
    assert not any(topic.orders for topic in post.topics.topic_statuses("example"))


@pytest.mark.parametrize("mode", ["simple", "topics"])
def test_a_change_of_mode_ends_the_right_outside_the_topics(post: PostServices, clock: Clock, mode: Literal["simple", "topics"]) -> None:
    orders = Orders(post, clock)
    before: Literal["simple", "topics"] = "topics" if mode == "simple" else "simple"
    post.channels.change_channel("example", ChannelChange(mode=before, ends=frozenset({"talk"})))
    set_test_topic(post, "example", Topic(name="example", purpose="talk", guardians=frozenset({"river"})))
    post.orders.allow("example", None, orders.revision(None))
    clock.now += 61
    message = orders.message().model_copy(update={"topic": None})
    order = orders.bring(message)
    assert orders.level(order) == "order"
    post.channels.change_channel("example", ChannelChange(mode=mode, ends=frozenset({None})))
    assert orders.level(order) == "information"
    assert not any(topic.orders for topic in post.topics.topic_statuses("example"))


def test_only_a_working_talk_topic_takes_orders(post: PostServices, clock: Clock) -> None:
    orders = Orders(post, clock)
    set_test_topic(post, "example", Topic(id="news", name="News", purpose="follow"))
    with pytest.raises(PostError, match="Only a talk topic"):
        post.orders.allow("example", "news", orders.revision("news"))
    capabilities = Capabilities(incoming=frozenset(), outgoing=frozenset({"text"}), modes=frozenset({"topics"}))
    post.channels.update_capabilities("example", capabilities)
    with pytest.raises(PostError, match="Only a talk topic"):
        orders.grant()
