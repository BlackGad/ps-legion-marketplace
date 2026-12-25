from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from legion.services.post import (
    Capabilities,
    CapabilitySwitch,
    ChannelChange,
    MailStore,
    Manifest,
    MenuChange,
    OrderTarget,
    OutsideMessage,
    Pick,
    PostError,
    Reader,
    Topic,
    TopicChange,
)
from legion.services.post._inbox_models import InboxSelection
from test_post_topics import (
    Clock,
    TestChannel,
    add_channel,
)

_DAY = 24 * 60 * 60
_RIVER = Reader("river", "river-session", "river-chat")
_OTHER = Reader("river", "other-session", "other-chat")


class Orders:
    # A talk topic of River in one channel, and what the owner writes there.

    def __init__(self, post: MailStore, clock: Clock, *, repositories: frozenset[Path] | None = None, channel: str = "example") -> None:
        self.post = post
        self.clock = clock
        self.id = channel
        add_channel(post, channel)
        post.catalog.save_topic(channel, Topic(id="talk", name="Build chat", purpose="talk", guardians=frozenset({"river"}), repositories=repositories))
        self.channel = TestChannel(post.channel, channel)
        self.channel.establish_topics()
        self.sent = 0

    def target(self) -> OrderTarget:
        [topic] = [item for item in self.post.catalog.saved_topics(self.id) if item.id == "talk"]
        return OrderTarget.of(topic)

    def allow(self) -> None:
        self.post.orders.allow(self.id, "talk", self.target())

    def write(self, text: str = "Merge it", *, age: float = 0, **fields: object) -> str:
        self.sent += 1
        message = OutsideMessage.model_validate({"id": f"m{self.sent}", "topic": "talk", "writer": "owner", "place": "paired", "written_at": self.clock.now - age, **fields})
        receipt = self.channel.bring(message, Manifest(text=text))
        assert receipt.letter_id is not None, receipt
        return receipt.letter_id

    def level(self, letter_id: str) -> str:
        return self.post.inbox_letter(letter_id).envelope.authority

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
def post(tmp_path: Path, clock: Clock, guardians: set[str]) -> Iterator[MailStore]:
    with MailStore(tmp_path, session_exists=lambda _: True, clock=clock, guardian_exists=lambda name: name in guardians) as store:
        yield store


def folder(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    path.mkdir()
    return path


def test_the_session_that_holds_an_open_order_is_allowed(post: MailStore, clock: Clock) -> None:
    orders = Orders(post, clock)
    plain = orders.write()
    orders.allow()
    order = orders.write()
    assert (orders.level(plain), orders.level(order)) == ("owner_word", "order")

    assert not orders.allowed(order)  # nobody has taken it
    post.take(_RIVER, order)
    post.take(_RIVER, plain)
    assert orders.allowed(order)
    assert not orders.allowed(plain)
    assert not orders.allowed(order, reader=_OTHER)
    assert not orders.allowed("0" * 32)

    post.put_back(_RIVER, order, post.fetch(_RIVER, order).envelope.taken_at or 0)
    assert not orders.allowed(order)
    post.take(_OTHER, order)
    assert orders.allowed(order, reader=_OTHER)
    assert not orders.allowed(order)
    post.finish(_OTHER, order)
    assert not orders.allowed(order, reader=_OTHER)


def test_a_topic_of_one_repository_covers_only_that_one(post: MailStore, clock: Clock, tmp_path: Path) -> None:
    shop, blog = folder(tmp_path, "shop"), folder(tmp_path, "blog")
    orders = Orders(post, clock, repositories=frozenset({shop}))
    orders.allow()
    order = orders.write()
    post.take(_RIVER, order)
    assert orders.allowed(order, shop)
    assert not orders.allowed(order, blog)
    assert not orders.allowed(order, None)


def test_a_topic_of_any_repository_covers_each_and_none(post: MailStore, clock: Clock, tmp_path: Path) -> None:
    orders = Orders(post, clock)
    orders.allow()
    order = orders.write()
    post.take(_RIVER, order)
    assert orders.allowed(order, folder(tmp_path, "shop"))
    assert orders.allowed(order, None)
    with pytest.raises(PostError, match="known repository"):
        orders.allowed(order, tmp_path / "missing")


@pytest.mark.parametrize(
    "fields",
    [{"sender": "Another person"}, {"sender": ""}, {"forwarded": True}],
    ids=["named sender", "blank name", "forwarded"],
)
def test_only_the_owners_own_word_is_an_order(post: MailStore, clock: Clock, fields: dict[str, Any]) -> None:
    orders = Orders(post, clock)
    orders.allow()
    assert orders.level(orders.write(**fields)) == "information"


def test_an_order_is_written_after_the_right_and_at_most_three_days_ago(post: MailStore, clock: Clock) -> None:
    orders = Orders(post, clock)
    clock.now += 10 * _DAY
    orders.allow()
    clock.now += 1
    assert orders.level(orders.write(age=2)) == "owner_word"
    assert orders.level(orders.write(age=1)) == "order"
    clock.now += 10 * _DAY
    assert orders.level(orders.write(age=3 * _DAY)) == "order"
    assert orders.level(orders.write(age=3 * _DAY + 1)) == "owner_word"


def test_a_program_clock_that_is_ahead_does_not_make_an_order_of_an_older_message(post: MailStore, clock: Clock) -> None:
    orders = Orders(post, clock)
    config = post.catalog.configuration("example")
    post.catalog.save_channel(config.model_copy(update={"own_program": True}))
    clock.now += 120
    orders.allow()
    clock.now += 30
    assert orders.level(orders.write(age=-50)) == "owner_word"
    clock.now += 31
    assert orders.level(orders.write(age=-50)) == "order"


def test_a_prepared_text_of_the_menu_counts_as_typed_text(post: MailStore, clock: Clock) -> None:
    orders = Orders(post, clock)
    config = post.catalog.configuration("example")
    capabilities = config.capabilities.model_copy(update={"incoming": frozenset({"text", "menu"})})
    post.catalog.save_channel(config.model_copy(update={"capabilities": capabilities}))
    post.catalog.change_channel("example", ChannelChange(menu=MenuChange(id="merge", add=True, command="merge", description="Merge", text="Merge it")))
    orders.allow()
    clock.now += 1
    assert orders.level(orders.write("/merge", menu="merge")) == "order"
    assert orders.level(orders.write("/merge", menu="merge", sender="Another person")) == "information"


Act = Callable[[Orders, Path], None]


def _topic(change: TopicChange) -> Act:
    return lambda orders, _: orders.post.catalog.change_topic(orders.id, "talk", change)


def _another_repository(orders: Orders, home: Path) -> None:
    _topic(TopicChange(repositories=Pick(action="only", value=str(folder(home, "shop")))))(orders, home)


def _pair_again(orders: Orders, _: Path) -> None:
    config = orders.post.catalog.configuration(orders.id)
    orders.post.catalog.save_channel(config.model_copy(update={"writer": "another"}))


def _switch_text_back(orders: Orders, on: bool) -> None:
    for value in ("files", "text"):
        switch = CapabilitySwitch(group="outgoing", value=value, on=on)
        orders.post.catalog.change_channel(orders.id, ChannelChange(capability=switch, ends=frozenset({None, "talk"})))


ENDS: dict[str, Act] = {
    "guardian": _topic(TopicChange(guardians=Pick(action="only", value="stone"))),
    "repository": _another_repository,
    "purpose": _topic(TopicChange(purpose="follow")),
    "pairing": _pair_again,
    "capability": lambda orders, _: _switch_text_back(orders, False),
    "topic removed": lambda orders, _: orders.post.catalog.remove_topic(orders.id, "talk"),
    "channel removed": lambda orders, _: orders.post.catalog.remove_channel(orders.id, frozenset({"talk"})),
    "simple mode": lambda orders, _: orders.post.catalog.change_channel(orders.id, ChannelChange(mode="simple", ends=frozenset({"talk"}))),
    "switched off": lambda orders, _: orders.post.orders.withdraw(orders.id, "talk"),
}


def open_orders(orders: Orders) -> tuple[str, str, str]:
    orders.allow()
    new, taken, done = orders.write("New"), orders.write("Taken"), orders.write("Done")
    orders.post.take(_RIVER, taken)
    orders.post.take(_RIVER, done)
    orders.post.finish(_RIVER, done)
    assert orders.allowed(taken)
    return new, taken, done


@pytest.mark.parametrize("reason", ENDS)
def test_when_the_right_ends_open_orders_are_information_at_once(post: MailStore, clock: Clock, tmp_path: Path, reason: str) -> None:
    orders = Orders(post, clock)
    new, taken, done = open_orders(orders)
    ENDS[reason](orders, tmp_path)
    assert [orders.level(item) for item in (new, taken, done)] == ["information", "information", "order"]
    assert not orders.allowed(taken)


def test_a_deleted_guardian_ends_the_right(post: MailStore, clock: Clock, guardians: set[str]) -> None:
    orders = Orders(post, clock)
    new, taken, _ = open_orders(orders)
    guardians.remove("river")
    orders.channel.bring(OutsideMessage(id="later", topic="talk", writer="owner", place="paired", written_at=clock.now + 1))
    guardians.add("river")
    assert [orders.level(item) for item in (new, taken)] == ["information", "information"]
    assert not orders.allowed(taken)


@pytest.mark.parametrize("reason", ["guardian", "switched off", "capability"])
def test_a_new_right_does_not_revive_old_orders(post: MailStore, clock: Clock, tmp_path: Path, reason: str) -> None:
    orders = Orders(post, clock)
    new, taken, _ = open_orders(orders)
    ENDS[reason](orders, tmp_path)
    if reason == "guardian":
        _topic(TopicChange(guardians=Pick(action="only", value="river")))(orders, tmp_path)
    if reason == "capability":
        _switch_text_back(orders, True)
    orders.allow()
    assert [orders.level(item) for item in (new, taken)] == ["information", "information"]
    assert not orders.allowed(taken)
    clock.now += 1
    assert orders.level(orders.write()) == "order"


def test_a_new_name_and_a_second_yes_keep_the_right(post: MailStore, clock: Clock) -> None:
    orders = Orders(post, clock)
    _, taken, _ = open_orders(orders)
    orders.post.catalog.change_topic("example", "talk", TopicChange(name="Releases"))
    orders.allow()
    assert orders.level(taken) == "order"
    assert orders.allowed(taken)


def test_a_new_key_turns_open_orders_into_information_and_keeps_the_right(post: MailStore, clock: Clock) -> None:
    orders = Orders(post, clock)
    other = Orders(post, clock, channel="other")
    config = post.catalog.configuration("example")
    post.catalog.save_channel(config.model_copy(update={"own_program": True}))
    new, taken, done = open_orders(orders)
    other.allow()
    elsewhere = other.write()
    post.keys.issue("example")
    assert [orders.level(item) for item in (new, taken, done, elsewhere)] == ["information", "information", "order", "order"]
    assert not orders.allowed(taken)
    clock.now += 1
    assert orders.level(orders.write()) == "order"


def test_a_letter_given_to_a_guardian_is_no_longer_an_order(post: MailStore, clock: Clock) -> None:
    orders = Orders(post, clock)
    orders.allow()
    order = orders.write()
    for guardian in ("stone", "river"):
        revision = post.inbox_letter(order).envelope.revision
        assert post.inbox_change(InboxSelection(letter_id=order, revision=revision), "give", guardian)
    assert orders.level(order) == "information"
    post.take(_RIVER, order)
    assert not orders.allowed(order)


@pytest.mark.parametrize(
    "change",
    [
        TopicChange(guardians=Pick(action="only", value="stone")),
        TopicChange(name="Releases"),
        TopicChange(purpose="follow"),
    ],
    ids=["guardian", "name", "purpose"],
)
def test_a_yes_to_what_another_window_changed_switches_nothing_on(post: MailStore, clock: Clock, change: TopicChange) -> None:
    orders = Orders(post, clock)
    seen = orders.target()
    post.catalog.change_topic("example", "talk", change)
    with pytest.raises(PostError, match=r"Nothing was switched on|Only a talk topic"):
        post.orders.allow("example", "talk", seen)
    assert [topic.orders for topic in post.catalog.topic_statuses("example")] == [False]


def test_only_a_working_talk_topic_takes_orders(post: MailStore, clock: Clock) -> None:
    orders = Orders(post, clock)
    post.catalog.save_topic("example", Topic(id="news", name="News", purpose="follow"))
    with pytest.raises(PostError, match="Only a talk topic"):
        post.orders.allow("example", "news", OrderTarget(name="News", guardians=None, repositories=None))
    capabilities = Capabilities(incoming=frozenset(), outgoing=frozenset({"text"}), modes=frozenset({"topics"}))
    post.catalog.save_channel(post.catalog.configuration("example").model_copy(update={"capabilities": capabilities}))
    with pytest.raises(PostError, match="Only a talk topic"):
        orders.allow()
