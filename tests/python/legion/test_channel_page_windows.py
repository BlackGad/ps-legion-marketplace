# Two windows at once, and what goes wrong around an open channel page.

import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from legion.host._program_data import NewProgram
from legion.host._channel_client import ChannelClient
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.channels import (
    Capabilities,
    Channel,
    ChannelChange,
    Pick,
    Topic,
    TopicChange,
)
from legion.services.post.letters import PostError, PostServices
from post_fixtures import mailbox, set_test_topic
from test_channel_pages import (
    DOWN,
    ENTER,
    ESC,
    UP,
    Screen,
    add,
    answer_commands,
    app,
    channels,
    client,
    drive,
    found,
    notices,
    play,
    program,
    service,
    state,
    store,
)

__all__ = ["answer_commands", "app", "channels", "client", "notices", "service", "state", "store"]

_FILTERED = {"purpose": "follow", "guardians": frozenset({"stone"}), "what_to_send": "only releases"}
# Name, all messages, then the settings of the channel.
_TOPIC = DOWN + ENTER


def config(store: PostServices) -> Channel:
    return store.channels.configuration("fern")


def topics(store: PostServices) -> dict[str | None, Topic]:
    return {topic.id: topic for topic in store.topics.saved_topics("fern")}


def queued(store: PostServices) -> list[str | None]:
    return [entry.topic for entry in store.queue.pending("fern") if entry.kind == "message"]


@pytest.mark.parametrize("saved", [_FILTERED, {"purpose": "talk", "guardians": frozenset()}], ids=["filtered", "stopped-any-repository"])
def test_the_same_purpose_again_changes_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices, saved: dict) -> None:
    add(channels, client)
    set_test_topic(store, "fern", Topic(name="Fern", **saved))
    before = topics(store)
    # The list starts on the present purpose.
    play(monkeypatch, tmp_path, _TOPIC + ENTER + ENTER + ESC + ESC + ESC)
    assert topics(store) == before


def test_a_new_purpose_left_unfinished_keeps_the_old_one(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices) -> None:
    add(channels, client)
    set_test_topic(store, "fern", Topic(name="Fern", **_FILTERED))
    before = topics(store)

    def act(screen: Screen) -> None:
        screen.step(_TOPIC, "What to send")
        screen.step(ENTER, "What is it for?")
        screen.step(UP + ENTER, "Which Guardian?")
        screen.step(ESC, "What to send")
        screen.step(ENTER, "What is it for?")
        screen.step(DOWN + ENTER, "Tab completes it")
        screen.step(ESC, "What to send")
        screen.press(ESC + ESC + ESC)

    drive(monkeypatch, tmp_path, act)
    assert topics(store) == before


def test_leaving_the_first_purpose_changes_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices) -> None:
    add(channels, client)
    saved = Topic(name="Fern", **_FILTERED)

    def act(screen: Screen) -> None:
        screen.step(_TOPIC, "not used yet")
        screen.step(ENTER, "What is it for?")
        screen.step(ENTER, "Which Guardian?")
        set_test_topic(store, "fern", saved)
        screen.step(ESC, "What to send")
        screen.press(ESC + ESC + ESC)

    drive(monkeypatch, tmp_path, act)
    assert topics(store) == {None: saved}


def test_an_old_single_choice_does_not_replace_the_lists_of_a_new_purpose(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices) -> None:
    add(channels, client)
    set_test_topic(store, "fern", Topic(name="Fern", purpose="talk", guardians=frozenset({"stone"})))
    saved = Topic(name="Fern", **_FILTERED)

    def act(screen: Screen) -> None:
        screen.step(_TOPIC, "Talk with a Guardian")
        screen.step(DOWN + ENTER, "Which Guardian?")
        set_test_topic(store, "fern", saved)
        screen.step(ENTER, "This topic is used for something else now.")
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, act)
    assert topics(store) == {None: saved}


def test_a_test_message_is_not_sent_when_its_place_became_the_whole_channel(client: TestClient, channels: ChannelClient, store: PostServices) -> None:
    add(channels, client, mode="topics", both=True)
    set_test_topic(store, "fern", Topic(name="Fern", purpose="follow"))
    store.channels.change_channel("fern", ChannelChange(mode="simple", ends=frozenset(topic.id for topic in store.topics.saved_topics("fern"))))
    with pytest.raises(PostError, match="cannot receive a message any more"):
        channels.send_test("fern", None, "topics")
    assert queued(store) == []


def test_two_windows_keep_each_others_changes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices) -> None:
    add(channels, client, mode="topics")
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Ship"]), "# River")
    shop, blog = mailbox(tmp_path, "shop", "stone"), mailbox(tmp_path, "blog", "stone")
    set_test_topic(store, "fern", Topic(id="shop", name="shop", purpose="follow", guardians=frozenset()))

    def elsewhere(**change: object) -> None:
        set_test_topic(store, "fern", topics(store)["shop"].model_copy(update=change))

    def switch_on(value: str) -> None:
        current = config(store)
        outgoing = current.capabilities.outgoing | {value}
        store.channels.update_capabilities(current.id, current.capabilities.model_copy(update={"outgoing": outgoing}))

    def act(screen: Screen) -> None:
        screen.step(ENTER, "Capabilities")
        screen.step(ENTER, "Channel name")
        switch_on("emojis")
        screen.step("-two" + ENTER, "Delete this channel")
        # The other window switches files on while this one still shows them off: the owner asked for on.
        switch_on("files")
        screen.step(UP * 7 + ENTER, "✓ files")
        screen.press(ESC)
        screen.see("Connect a channel")
        # Name, outside topics, then shop.
        screen.step(DOWN * 2 + ENTER, "Fern-two / shop")
        screen.step(ENTER, "Topic name")
        elsewhere(what_to_send="only releases")
        screen.step("-news" + ENTER, "Fern-two / shop-news")
        screen.step(DOWN * 2 + ENTER, "Which repositories?")
        elsewhere(repositories=frozenset({blog}))
        screen.step(DOWN + ENTER, "Tab completes it")
        screen.step(str(shop) + ENTER, "Use this repository")
        screen.step(ENTER, "Which repositories?")
        screen.step(ESC, "Fern-two / shop-news")
        screen.step(DOWN + ENTER, "Which Guardians?")
        elsewhere(guardians=frozenset({"river"}))
        # Any Guardian, River, Stone.
        screen.step(DOWN * 2 + ENTER, "✓ Stone")
        screen.press(ESC + ESC + ESC)

    drive(monkeypatch, tmp_path, act)
    topic = topics(store)["shop"]
    assert (topic.name, topic.what_to_send) == ("shop-news", "only releases")
    assert topic.repositories == frozenset({shop.resolve(), blog.resolve()})
    assert topic.guardians == frozenset({"river", "stone"})
    assert config(store).name == "Fern-two"
    assert {"files", "emojis"} <= config(store).capabilities.outgoing


@pytest.mark.parametrize("resting", [False, True])
def test_delete_names_all_topics_even_when_another_window_adds_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices, resting: bool
) -> None:
    add(channels, client, mode="topics", both=True)
    set_test_topic(store, "fern", Topic(id="shop", name="shop", purpose="follow"))

    def act(screen: Screen) -> None:
        screen.step(ENTER + UP * 2 + ENTER, "Delete this channel?")
        set_test_topic(store, "fern", Topic(id="late", name="added-later", purpose="follow"))
        if resting:
            store.channels.change_channel("fern", ChannelChange(mode="simple"))
        screen.step("yes" + ENTER, "added-later")
        screen.see("Another window added to what this ends.")
        assert set(topics(store)) == {"shop", "late"}
        screen.step("yes" + ENTER, "Deleted the channel")
        screen.press(ESC)

    drive(monkeypatch, tmp_path, act)
    assert channels.channels() == []


def test_a_test_message_goes_to_the_one_chosen_place(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices) -> None:
    add(channels, client, mode="topics")
    for topic in ("shop", "news"):
        set_test_topic(store, "fern", Topic(id=topic, name=topic, purpose="follow"))

    def act(screen: Screen) -> None:
        screen.step(ENTER, "Capabilities")
        screen.step(UP * 4 + ENTER, "Send the test message to")
        screen.step(DOWN + ENTER, "Queued a test message for news.")
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, act)
    assert queued(store) == ["news"]


def test_the_only_place_is_named_and_one_that_stopped_says_so(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices) -> None:
    add(channels, client)
    set_test_topic(store, "fern", Topic(name="Fern", purpose="follow"))

    def act(screen: Screen) -> None:
        screen.step(ENTER, "to all messages")
        set_test_topic(store, "fern", Topic(name="Fern", purpose="talk", guardians=frozenset()))
        screen.step(UP * 4 + ENTER, "This place cannot receive a message any more.")
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, act)
    assert queued(store) == []


@pytest.mark.parametrize("keys", [DOWN + ENTER, ENTER], ids=["any", "named"])
def test_a_guardian_named_any_is_one_guardian(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices, keys: str) -> None:
    add(channels, client)
    guardians = GuardianStore(tmp_path)
    guardians.create_guardian(Guardian("any", "Aaa", ["Help"]), "# Any")
    set_test_topic(store, "fern", Topic(name="Fern", purpose="follow", guardians=frozenset({"stone"})))
    # All messages, Repository, then Guardians: Any Guardian, Aaa, Stone.
    play(monkeypatch, tmp_path, _TOPIC + DOWN * 2 + ENTER + keys + ESC + ESC + ESC + ESC)
    assert topics(store)[None].guardians == (frozenset({"any", "stone"}) if keys == DOWN + ENTER else None)


def test_a_service_that_stops_is_one_line_and_the_start_page(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, service: Callable[[], None]) -> None:
    add(channels, client, mode="topics", both=True)

    def act(screen: Screen) -> None:
        screen.step(ENTER, "Capabilities")
        service()
        # Name, outside topics, add, then mode.
        screen.step(DOWN * 3 + ENTER, "Post needs the Legion service.")
        screen.press(ESC)

    output = drive(monkeypatch, tmp_path, act)
    assert "The channel is now" not in output


def test_a_name_that_could_not_be_saved_stays_in_the_field(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, service: Callable[[], None]) -> None:
    add(channels, client)

    def act(screen: Screen) -> None:
        screen.step(ENTER, "Capabilities")
        screen.step(ENTER, "Channel name")
        service()
        screen.step("-kept" + ENTER, "Post needs the Legion service.")
        screen.step("!", "!")
        screen.press(ESC + ESC)

    output = drive(monkeypatch, tmp_path, act)
    assert "Fern-kept" in output


def test_text_of_a_deleted_topic_stays_in_the_editor(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices) -> None:
    add(channels, client, mode="topics")
    set_test_topic(store, "fern", Topic(id="shop", name="shop", purpose="follow"))

    def act(screen: Screen) -> None:
        screen.step(DOWN * 2 + ENTER, "Fern / shop")
        # Name, purpose, repository, guardians, what to send.
        screen.step(DOWN * 4 + ENTER, "Only messages that fit")
        store.topics.remove_topic("fern", "shop")
        screen.step("only releases" + ESC, "Save the changes?")
        screen.step(ENTER, "This topic was deleted.")
        screen.step(ENTER, "Save the changes?")
        # Discard, then the topic page says what is gone.
        screen.step(DOWN + ENTER, "This topic was deleted.")
        screen.press(ESC)

    drive(monkeypatch, tmp_path, act)
    assert topics(store) == {}


@pytest.mark.usefixtures("channels")
def test_a_channel_that_goes_during_its_first_purpose_is_not_connected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient) -> None:
    def act(screen: Screen) -> None:
        screen.press(ENTER + ENTER + "fern" + ENTER + DOWN * 10 + ENTER)
        assert client.get("/channel", headers=program(screen.key())).status_code == 200
        screen.see("What is it for?")
        deleted = client.request("DELETE", "/post/owner/channels/fern", json={"ends": []}).status_code
        assert deleted == 204
        screen.step(ENTER, "This channel was deleted.")
        screen.press(ESC)

    output = drive(monkeypatch, tmp_path, act)
    assert "Connected fern" not in output


def test_following_for_the_first_time_shows_what_can_narrow_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    def act(screen: Screen) -> None:
        screen.press(ENTER + ENTER + "fern" + ENTER + DOWN * 10 + ENTER)
        assert client.get("/channel", headers=program(screen.key())).status_code == 200
        screen.see("What is it for?")
        screen.step(DOWN + ENTER, "What to send")
        screen.step(ESC, "Connected fern")
        screen.press(ESC)

    drive(monkeypatch, tmp_path, act)
    assert [topic.purpose for topic in found(channels).topics] == ["follow"]


def test_the_folder_field_comes_back_filled(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices) -> None:
    add(channels, client)
    blog = mailbox(tmp_path, "blog", "stone")
    gone = mailbox(tmp_path, "gone", "stone")

    def act(screen: Screen) -> None:
        screen.step(_TOPIC, "Fern / all messages")
        screen.step(ENTER, "What is it for?")
        screen.step(DOWN * 2 + ENTER, "Tab completes it")
        screen.step("~no-such-user-here" + ENTER, "not in a repository")
        screen.step("\x15" + str(gone) + ENTER, "Use this repository")
        # A folder that goes before the owner agrees keeps what was typed and says why.
        shutil.rmtree(gone)
        screen.step(ENTER, "Post needs a known repository")
        screen.step("\x15" + str(blog) + ENTER, "Use this repository")
        screen.step(DOWN + ENTER, "Tab completes it")
        screen.step(ENTER, "Use this repository")
        screen.step(ENTER, "What comes in")
        screen.press(ESC + ESC + ESC)

    drive(monkeypatch, tmp_path, act)
    assert topics(store)[None].repositories == frozenset({blog.resolve()})


@pytest.mark.parametrize("answer_commands", [False])
def test_the_mode_row_and_failed_changes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices) -> None:
    key = add(channels, client, mode="topics")
    set_test_topic(store, "fern", Topic(id="shop", name="shop", purpose="follow"))
    [command] = client.get("/channel/entries", headers=program(key)).json()
    assert client.post(f"/channel/entries/{command['id']}/result", headers=program(key), json={"status": "done", "topic_id": "r1"}).status_code == 204
    store.topics.remove_topic("fern", "shop")
    [command] = client.get("/channel/entries", headers=program(key)).json()
    assert client.post(f"/channel/entries/{command['id']}/result", headers=program(key), json={"status": "failed"}).status_code == 204

    def act(screen: Screen) -> None:
        screen.step(ENTER, "delete topic shop")
        # Name, outside topics, add, then the failed change.
        screen.step(DOWN * 3 + ENTER, "Sent again")
        screen.press(ESC + ESC)

    output = drive(monkeypatch, tmp_path, act)
    assert re.search(r"Mode\b", output) is None
    [retry] = client.get("/channel/entries", headers=program(key)).json()
    assert retry["id"] != command["id"]


def test_open_channel_pages_show_changes_by_themselves(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    capabilities = Capabilities(incoming=frozenset({"text"}), outgoing=frozenset({"text"}), modes=frozenset({"simple"}))

    def act(screen: Screen) -> None:
        screen.see("Connect a channel")
        key = channels.add(NewProgram(name="Fern", mode="simple", capabilities=capabilities)).key.get_secret_value()
        screen.see("Waiting for the program")
        screen.step(UP * 2 + ENTER, "Connection")
        assert client.get("/channel", headers=program(key)).status_code == 200
        screen.see("Connected")
        channels.change_topic("fern", None, TopicChange(purpose="talk", guardians=Pick(action="only", value="stone")))
        screen.see("Stone")
        channels.remove("fern", frozenset({None}))
        screen.see("This channel was deleted.")
        screen.step(ESC, "No channels are connected yet.")
        screen.press(ESC)

    drive(monkeypatch, tmp_path, act)


def test_a_row_deleted_elsewhere_leaves_the_pointer_on_back(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    add(channels, client)

    def act(screen: Screen) -> None:
        screen.see("Fern")
        channels.remove("fern", frozenset({None}))
        screen.see("No channels are connected yet.")
        screen.press(ENTER)

    assert "How this channel is shown" not in drive(monkeypatch, tmp_path, act)
