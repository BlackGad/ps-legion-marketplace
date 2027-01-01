import json
import logging
from collections.abc import Callable
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any, cast

import pytest
import test_program_door
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.core._home import settings_path
from legion.host._menu_answers import point
from legion.host._menu_replies import MenuQuestion, MenuReplies
from legion.services import limits as limit_service
from legion.services.post.channels import Channel, OutsideMessage, Queue
from legion.services.post.channels import Message as PostMessage
from legion.services.post.letters import (
    Envelope,
    Manifest,
    PostServices,
    Reader,
)
from post_fixtures import set_test_channel
from test_program_door import (
    _OWNER,
    _SETTINGS,
    _TALK,
    auth,
    create,
    save_topic,
    switch,
)
from waiting import eventually

clock = test_program_door.clock
door = test_program_door.door

_WITH_MENU = {**_SETTINGS, "capabilities": {"toLegion": ["text", "files", "menu"], "fromLegion": ["text", "files"], "modes": ["simple", "topics"]}}
_ENTRIES = "/channel/entries"
_DASHBOARD_MENU = {"name": "dashboard", "text": "Open the dashboard"}

Door = tuple[TestClient, FastAPI, PostServices]


def change_menu(owner: TestClient, item: str, **change: object) -> int:
    # An item added here has its first command as its ID.
    if change.get("add"):
        change = {"command": item, **change}
    return owner.patch(f"{_OWNER}/bridge", json={"menu": {"id": item, **change}}).status_code


def connect(owner: TestClient, config: dict[str, object] = _WITH_MENU) -> dict[str, str]:
    # A connected program with a talk, a follow and a leave topic, and no commands left to carry out.
    access = auth(create(owner, config))
    assert owner.get("/channel", headers=access).status_code == 200
    return access


def places(owner: TestClient, tmp_path: Path, access: dict[str, str]) -> Path:
    repository = tmp_path / "blog"
    repository.mkdir()
    assert save_topic(owner, "talk", "Talk", **_TALK) == 204
    assert save_topic(owner, "follow", "Follow", purpose="follow", repositories={"action": "add", "value": str(repository)}) == 204
    assert save_topic(owner, "leave", "Leave", purpose="leave", repositories={"action": "only", "value": str(repository)}) == 204
    settle(owner, access)
    return repository


def settle(owner: TestClient, access: dict[str, str]) -> None:
    for entry in owner.get(_ENTRIES, headers=access).json():
        assert owner.post(f"{_ENTRIES}/{entry['id']}/result", headers=access, json={"status": "done"}).status_code == 204


def send(owner: TestClient, access: dict[str, str], identifier: str, *, topic: str | None = None, text: str = "", **extra: object) -> dict[str, object]:
    fields = {"id": identifier, "topic": topic, "written_at": 1000, "manifest": {"text": text}, **extra}
    response = owner.post("/channel/letters", files={"metadata": (None, json.dumps(fields))}, headers=access)
    assert response.status_code == 200, response.text
    return response.json()


def answers(owner: TestClient, access: dict[str, str], count: int = 1) -> list[dict[str, object]]:
    def ready() -> list[dict[str, object]]:
        entries = owner.get(_ENTRIES, headers=access).json()
        return entries if len(entries) >= count else []

    entries = eventually(ready, "the menu answer", timeout=10)
    result = []
    for entry in entries:
        result.append(owner.get(f"{_ENTRIES}/{entry['id']}", headers=access).json())
        assert owner.post(f"{_ENTRIES}/{entry['id']}/result", headers=access, json={"status": "arrived"}).status_code == 204
    return result


def letters(store: PostServices) -> list[tuple[Envelope, str]]:
    return [(letter, store.inbox.letter(letter.letter_id).manifest.text) for letter in store.inbox.envelopes()]


@pytest.mark.parametrize("topic", ["talk", "follow", "leave", None])
@pytest.mark.parametrize(("action", "shown"), [("status", "**Legion"), ("limits", "**No accounts"), ("inbox", "**No letters")])
def test_a_tapped_or_typed_command_is_answered_in_its_place(door: Door, tmp_path: Path, topic: str | None, action: str, shown: str) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)

    choices = [("tapped", {"menu": action}), ("typed", {"text": f" /{action} "}), ("edited", {"text": f"/{action}", "edits": "typed"})]
    for identifier, extra in choices:
        receipt = send(owner, access, identifier, topic=topic, **extra)
        assert receipt == {"status": "accepted", "letter_id": None, "answer": None}
        [entry] = answers(owner, access)
        assert (entry["kind"], entry["topic"]) == ("message", topic) if topic else (entry["kind"], "topic" in entry) == ("message", False)
        assert str(entry["text"]).startswith(shown)
        assert "\x1b" not in str(entry["text"])
        assert max(len(line) for line in str(entry["text"]).splitlines()) <= 34

    assert letters(store) == []


def test_a_repeat_is_answered_once(door: Door) -> None:
    owner, _, _ = door
    access = connect(owner)

    first = send(owner, access, "same", menu="status")
    assert len(answers(owner, access)) == 1
    assert send(owner, access, "same", menu="status") == first
    send(owner, access, "next", menu="inbox")

    [entry] = answers(owner, access)
    assert entry["text"] == "**No letters need you**"


@pytest.mark.parametrize("topic", [None, "follow"])
def test_dashboard_answers_in_place_and_reads_the_saved_address(door: Door, tmp_path: Path, topic: str | None) -> None:
    owner, _, store = door
    access = connect(owner)
    assert save_topic(owner, "follow", "Follow", purpose="follow") == 204
    settle(owner, access)

    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for identifier, settings, reply in (
        ("missing", {}, "Set the address first: Legion, Options, Service, Address for other devices."),
        ("saved", {"dashboard_address": "https://pc.example.net"}, "Open the dashboard:\nhttps://pc.example.net/dashboard"),
    ):
        path.write_text(json.dumps({"schemaVersion": 1, "agents": [], **settings}), encoding="utf-8")
        extra = {"menu": "dashboard"} if topic else {"text": "/dashboard"}
        assert send(owner, access, identifier, topic=topic, **extra) == {"status": "accepted", "letter_id": None, "answer": None}
        [entry] = answers(owner, access)
        assert (entry["kind"], entry.get("topic"), entry["text"]) == ("message", topic, reply)
    assert letters(store) == []


@pytest.mark.parametrize("who", [{"sender": "Alex"}, {"sender": None}, {"sender": ""}, {"sender": " "}, {"forwarded": True}])
@pytest.mark.parametrize("action", ["status", "dashboard"])
def test_only_the_owners_own_choice_gets_a_legion_answer(door: Door, tmp_path: Path, who: dict[str, Any], action: str) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)
    assert change_menu(owner, "review", add=True, description="Review", text="Check the pull requests.") == 204
    settle(owner, access)

    send(owner, access, "report", topic="talk", menu=action, **who)
    send(owner, access, "message", topic="leave", menu="review", **who)

    assert owner.get(_ENTRIES, headers=access).json() == []
    assert sorted((letter.authority, text) for letter, text in letters(store)) == [("information", f"/{action}"), ("information", "Check the pull requests.")]


@pytest.mark.parametrize(("topic", "guardian", "repository", "authority"), [("talk", "keeper", None, "owner_word"), ("follow", None, "blog", "information"), ("leave", None, "blog", "information")])
def test_a_message_item_goes_where_the_text_of_its_place_goes(door: Door, tmp_path: Path, topic: str, guardian: str | None, repository: str | None, authority: str) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)
    assert change_menu(owner, "review", add=True, description="Review", text="Check the pull requests.") == 204
    settle(owner, access)

    send(owner, access, "tapped", topic=topic, menu="review")
    assert change_menu(owner, "review", text="Changed since.") == 204
    # The same choice again gets the first answer, whatever the owner prepared since.
    send(owner, access, "tapped", topic=topic, menu="review")

    [(letter, text)] = letters(store)
    assert text == "Check the pull requests."
    assert (letter.destination.guardian, letter.destination.repository.name if letter.destination.repository else None) == (guardian, repository)
    assert letter.authority == authority


def test_a_followed_place_without_one_repository_leaves_the_letter_in_the_inbox(door: Door) -> None:
    owner, _, store = door
    access = connect(owner)
    assert save_topic(owner, "all", "All", purpose="follow") == 204
    settle(owner, access)
    assert change_menu(owner, "review", add=True, description="Review", text="Check the pull requests.") == 204
    settle(owner, access)

    assert send(owner, access, "typed", topic="all", text="/review")["status"] == "accepted"
    assert send(owner, access, "outside", menu="review")["status"] == "unread"

    [(letter, _)] = letters(store)
    assert (letter.destination.guardian, letter.destination.repository, letter.authority) == (None, None, "information")


@pytest.mark.parametrize(("extra", "text"), [({"text": "/unknown"}, "/unknown"), ({"text": "/status now"}, "/status now")])
def test_an_unknown_command_is_an_ordinary_message(door: Door, tmp_path: Path, extra: dict[str, str], text: str) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)

    send(owner, access, "one", topic="talk", **extra)

    [(letter, saved)] = letters(store)
    assert (saved, letter.authority) == (text, "owner_word")


def test_a_choice_that_the_menu_no_longer_has_reaches_nobody(door: Door, tmp_path: Path) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)

    assert send(owner, access, "one", topic="talk", menu="gone")["status"] == "changed"
    assert letters(store) == []


def test_a_channel_without_a_menu_takes_no_choice_and_shows_none(door: Door, tmp_path: Path) -> None:
    owner, _, store = door
    access = connect(owner, _SETTINGS)
    assert "menu" not in owner.get("/channel", headers=access).json()
    fields = {"id": "one", "written_at": 1000, "menu": "status", "manifest": {"text": ""}}
    assert owner.post("/channel/letters", files={"metadata": (None, json.dumps(fields))}, headers=access).status_code == 403
    places(owner, tmp_path, access)

    send(owner, access, "two", topic="talk", text="/dashboard")

    assert [text for _, text in letters(store)] == ["/dashboard"]
    assert owner.get(_ENTRIES, headers=access).json() == []


def test_a_slow_read_does_not_hold_up_the_call(door: Door, monkeypatch: pytest.MonkeyPatch) -> None:
    owner, _, _ = door
    access = connect(owner)
    release = Event()

    def slow(*_args: object, **_kwargs: object) -> list[object]:
        assert release.wait(10)  # wait-ok: the test releases it
        return []

    monkeypatch.setattr(limit_service, "configured_accounts", lambda _home: [SimpleNamespace(id="codex-a")])
    monkeypatch.setattr(limit_service, "limits", slow)
    send(owner, access, "one", menu="limits")
    assert owner.get(_ENTRIES, headers=access).json() == []
    release.set()

    [entry] = answers(owner, access)
    assert "No accounts" in str(entry["text"])


def test_a_failing_read_is_one_sentence(door: Door, monkeypatch: pytest.MonkeyPatch) -> None:
    owner, _, _ = door
    access = connect(owner)

    def broken(_home: object) -> list[object]:
        raise RuntimeError("private detail")

    monkeypatch.setattr(limit_service, "configured_accounts", broken)
    send(owner, access, "one", menu="limits")

    [entry] = answers(owner, access)
    assert entry["text"] == "Legion could not read Limits. Try again."


def test_the_whole_menu_reaches_the_program_and_can_be_sent_again(door: Door) -> None:
    owner, _, _ = door
    access = connect(owner)
    assert owner.get("/channel", headers=access).json()["menu"] == [_DASHBOARD_MENU]
    assert change_menu(owner, "status", add=True) == 204
    assert change_menu(owner, "review", add=True) == 204
    assert change_menu(owner, "review", text="  Check the pull requests.\nThen close the old ones.  ") == 204

    [waiting] = owner.get(_ENTRIES, headers=access).json()
    items = [{"name": "status", "text": "How Legion is doing"}, {"name": "review", "text": "Check the pull requests. Then close the old ones."}, _DASHBOARD_MENU]
    assert (waiting["command"], waiting["items"]) == ("menu_update", items)
    assert owner.get("/channel", headers=access).json()["menu"] == items
    # A description that equals the default follows the prepared text.
    assert change_menu(owner, "review", description=items[1]["text"]) == 204
    assert change_menu(owner, "review", text="other") == 204
    [waiting] = owner.get(_ENTRIES, headers=access).json()
    assert waiting["items"][1]["text"] == "other"

    # A different description stays when the prepared text changes.
    assert change_menu(owner, "review", description="Review open requests") == 204
    [waiting] = owner.get(_ENTRIES, headers=access).json()
    items[1]["text"] = "Review open requests"
    assert change_menu(owner, "review", text="new text") == 204
    assert owner.get(_ENTRIES, headers=access).json() == [waiting]

    assert owner.post(f"{_ENTRIES}/{waiting['id']}/result", headers=access, json={"status": "failed", "reason": "rejected"}).status_code == 204
    [failed] = owner.get(_OWNER).json()[0]["failed"]
    assert failed["failure"] == "The channel rejected the entry"
    assert owner.post(f"{_OWNER}/bridge/entries/{failed['id']}/resend").status_code == 204
    [again] = owner.get(_ENTRIES, headers=access).json()
    assert (again["id"] != waiting["id"], again["items"]) == (True, items)

    assert change_menu(owner, "status", remove=True) == 204
    assert change_menu(owner, "review", remove=True) == 204
    [defaults] = owner.get(_ENTRIES, headers=access).json()
    assert defaults["items"] == [_DASHBOARD_MENU]


def test_a_menu_command_and_a_mode_command_do_not_replace_each_other(door: Door) -> None:
    owner, _, _ = door
    access = connect(owner)
    assert change_menu(owner, "status", add=True, description="Status") == 204
    assert owner.patch(f"{_OWNER}/bridge", json={"mode": "simple"}).status_code == 204

    assert sorted(entry["command"] for entry in owner.get(_ENTRIES, headers=access).json()) == ["menu_update", "mode_update"]


@pytest.mark.parametrize(
    "change",
    [
        {"id": "1", "command": "Bad name", "add": True, "description": "x"},
        {"id": "1", "command": "x" * 33, "add": True, "description": "x"},
        {"id": "1", "command": "review", "add": True, "description": " "},
        {"id": "1", "add": True, "description": "x"},
        {"id": "missing", "description": "x"},
        {"id": "missing", "remove": True},
    ],
)
def test_a_bad_menu_change_is_refused(door: Door, change: dict[str, object]) -> None:
    owner, _, _ = door
    connect(owner)

    assert owner.patch(f"{_OWNER}/bridge", json={"menu": change}).status_code in {400, 404}


def test_a_reserved_command_keeps_its_own_action(door: Door) -> None:
    owner, _, _ = door
    connect(owner)
    assert change_menu(owner, "status", add=True, description="Status") == 204
    assert change_menu(owner, "status", action="message") == 204

    [item] = owner.get(_OWNER).json()[0]["channel"]["menu"]
    assert item["action"] == "status"


def review(owner: TestClient, access: dict[str, str], **change: object) -> None:
    assert change_menu(owner, "review", add=True, description="Review", **change) == 204
    settle(owner, access)


@pytest.mark.parametrize("change", [{"text": "Approve."}, {"action": "inbox"}, {"command": "other"}])
def test_a_tap_written_before_the_item_changed_its_meaning_is_refused(door: Door, tmp_path: Path, clock: list[float], change: dict[str, str]) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)
    review(owner, access, text="Review.")
    clock[0] = 1010
    assert change_menu(owner, "review", **change) == 204
    settle(owner, access)
    command = change.get("command", "review")

    receipt = send(owner, access, "late", topic="talk", menu=command, written_at=1005)

    assert receipt["status"] == "changed"
    assert letters(store) == []
    assert owner.get(_ENTRIES, headers=access).json() == []
    assert send(owner, access, "new", topic="talk", menu=command, written_at=1010)["status"] == "accepted"


def test_a_new_description_does_not_change_what_a_tap_means(door: Door, tmp_path: Path, clock: list[float]) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)
    review(owner, access, text="Review.")
    clock[0] = 1010
    assert change_menu(owner, "review", description="Look again") == 204
    settle(owner, access)

    assert send(owner, access, "tap", topic="talk", menu="review", written_at=1005)["status"] == "accepted"

    assert [text for _, text in letters(store)] == ["Review."]


@pytest.mark.parametrize("change", [{"text": "Approve."}, {"remove": True}])
def test_an_item_that_changes_while_a_message_arrives_refuses_it(door: Door, tmp_path: Path, change: dict[str, object]) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)
    review(owner, access, text="Review.")
    message = OutsideMessage(id="slow", topic="talk", menu="review", written_at=1000)

    grant = store.keys.authenticate(access["Authorization"])
    with store.channel.bring(grant, message, Manifest(text="")) as submission:
        assert change_menu(owner, "review", **change) == 204

    assert submission.receipt is not None
    assert submission.receipt.status == "changed"
    assert letters(store) == []


@pytest.mark.parametrize("menu", ["two words", "line\nbreak", "Review", "x" * 33, ""])
def test_only_a_real_command_is_a_menu_choice(door: Door, menu: str) -> None:
    owner, _, _ = door
    access = connect(owner)
    fields = {"id": "one", "written_at": 1000, "menu": menu, "manifest": {"text": ""}}

    response = owner.post("/channel/letters", files={"metadata": (None, json.dumps(fields))}, headers=access)

    assert response.status_code == 400


def test_a_choice_that_goes_on_as_text_needs_text_to_legion(door: Door) -> None:
    owner, _, store = door
    access = connect(owner, {**_SETTINGS, "capabilities": {"toLegion": ["menu"], "fromLegion": ["text"], "modes": ["simple", "topics"]}})
    assert save_topic(owner, "talk", "Talk", **_TALK) == 204
    settle(owner, access)
    review(owner, access, text="Review.")

    fields = {"id": "one", "topic": "talk", "written_at": 1000, "menu": "review", "manifest": {"text": ""}}
    assert owner.post("/channel/letters", files={"metadata": (None, json.dumps(fields))}, headers=access).status_code == 403

    assert letters(store) == []
    assert send(owner, access, "report", topic="talk", menu="status")["status"] == "accepted"
    assert str(answers(owner, access)[0]["text"]).startswith("**Legion")


@pytest.mark.parametrize("topic", ["talk", "follow"])
def test_a_message_item_without_text_sends_its_command(door: Door, tmp_path: Path, topic: str) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)
    review(owner, access)

    assert send(owner, access, "tap", topic=topic, menu="review", text="Delete everything.")["status"] == "accepted"

    assert [text for _, text in letters(store)] == ["/review"]


def test_a_prepared_text_that_is_a_command_stays_text(door: Door, tmp_path: Path) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)
    review(owner, access, text="  /status\n\n  twice  ")

    send(owner, access, "tap", topic="follow", menu="review")

    assert [text for _, text in letters(store)] == ["  /status\n\n  twice  "]
    assert owner.get(_ENTRIES, headers=access).json() == []


@pytest.mark.parametrize("settings", ["{broken", '{"schemaVersion":99,"agents":[]}'], ids=["damaged", "newer"])
def test_a_chat_gets_no_paths_commands_or_errors(door: Door, tmp_path: Path, caplog: pytest.LogCaptureFixture, settings: str) -> None:
    owner, _, _ = door
    access = connect(owner)
    settings_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    settings_path(tmp_path).write_text(settings, encoding="utf-8")

    with caplog.at_level(logging.INFO, "legion"):
        send(owner, access, "status", menu="status")
        [status] = answers(owner, access)
        send(owner, access, "limits", menu="limits")
        [limits] = answers(owner, access)

    shown = str(status["text"])
    assert shown.startswith("**Legion")
    assert [word for word in ["Folder", tmp_path.name, "--home", "legion ", "File:"] if word in shown] == []
    assert limits["text"] == "Legion could not read Limits. Try again."
    assert tmp_path.name not in caplog.text
    assert "Traceback" not in caplog.text


def test_limits_explain_problems_and_wrap_account_names(door: Door, monkeypatch: pytest.MonkeyPatch) -> None:
    owner, _, _ = door
    access = connect(owner)
    prefix = "team_with_a_very_long_account_"
    reports = [
        limit_service.AccountLimits(account=prefix + "one", tool="codex", running=0, state="unknown", rows=[], reason="account login expired"),
        limit_service.AccountLimits(account=prefix + "two", tool="codex", running=0, state="unknown", rows=[], reason="check offline"),
    ]
    monkeypatch.setattr(limit_service, "configured_accounts", lambda _home: [SimpleNamespace(id=report.account) for report in reports])
    monkeypatch.setattr(limit_service, "limits", lambda *_args, **_kwargs: reports)

    send(owner, access, "limits", text="/limits")
    [entry] = answers(owner, access)

    lines = str(entry["text"]).splitlines()
    assert max(map(len, lines)) <= 34
    assert lines.count(f"**{prefix}**") == 2
    assert lines[3:5] == ["**one**", "- account login expired"]
    assert lines[7:9] == ["**two**", "- check offline"]


def test_a_link_in_an_answer_shows_its_address() -> None:
    assert point("[Approve here](https://lantern.test/x) → River") == "- [Approve here] (https://lantern.test/x) → River"


def change_topic_guardian(owner: TestClient) -> None:
    assert save_topic(owner, "talk", "Talk", purpose="talk", guardians={"action": "only", "value": "other"}) == 204


def remove_menu(owner: TestClient) -> None:
    assert switch(owner, "incoming", "menu") == 204


@pytest.mark.parametrize("change", [change_topic_guardian, remove_menu])
def test_an_answer_is_dropped_when_its_place_changed_while_it_was_read(door: Door, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: Callable[[TestClient], None]) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)
    release, next_read = Event(), Event()
    reads: list[None] = []

    def read(_home: object) -> list[object]:
        reads.append(None)
        if len(reads) > 1:
            next_read.set()
        assert release.wait(10)  # wait-ok: the test releases it
        return []

    monkeypatch.setattr(limit_service, "configured_accounts", read)
    send(owner, access, "one", topic="talk", menu="limits")
    send(owner, access, "two", menu="limits")
    change(owner)
    release.set()
    # Answers are read one after another, so the first is judged when the second is read.
    assert next_read.wait(10)  # wait-ok: the worker goes on

    entries = [*store.queue.pending("bridge"), *store.history.settled("bridge")]
    assert [entry for entry in entries if entry.kind == "message" and entry.topic == "talk"] == []


@pytest.mark.parametrize("change", [change_topic_guardian, remove_menu])
def test_a_queued_answer_is_not_offered_when_its_place_changed(door: Door, tmp_path: Path, change: Callable[[TestClient], None]) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)
    send(owner, access, "one", topic="talk", menu="inbox")
    eventually(lambda: store.queue.pending("bridge"), "the queued answer", timeout=10)

    change(owner)

    assert [entry for entry in store.queue.ready("bridge") if entry.kind == "message"] == []


def test_a_report_tap_from_before_a_topic_change_is_refused(door: Door, tmp_path: Path, clock: list[float]) -> None:
    owner, _, _ = door
    access = connect(owner)
    places(owner, tmp_path, access)
    clock[0] = 1010
    change_topic_guardian(owner)

    assert send(owner, access, "late", topic="talk", menu="inbox", written_at=1005)["status"] == "changed"
    assert owner.get(_ENTRIES, headers=access).json() == []


def test_a_reply_to_an_answer_is_an_ordinary_message(door: Door, tmp_path: Path) -> None:
    owner, _, store = door
    settings = {**_WITH_MENU, "capabilities": {**_WITH_MENU["capabilities"], "toLegion": ["text", "files", "menu", "emojis"]}}
    access = connect(owner, settings)
    places(owner, tmp_path, access)
    guardian = Reader("keeper", "guardian-session", "conversation")
    message = PostMessage(id="news", version=store.topic_post.filters(guardian, None).version)
    with store.topic_post.send(guardian, message, Manifest(text="News")):
        pass
    for entry in owner.get(_ENTRIES, headers=access).json():
        ids = [f"news-{entry.get('topic')}"]
        assert owner.post(f"{_ENTRIES}/{entry['id']}/result", headers=access, json={"status": "arrived", "message_ids": ids}).status_code == 204
    send(owner, access, "ask", topic="talk", menu="inbox")
    [waiting] = eventually(lambda: owner.get(_ENTRIES, headers=access).json(), "the answer", timeout=10)
    result = {"status": "arrived", "message_ids": ["p1"]}
    assert owner.post(f"{_ENTRIES}/{waiting['id']}/result", headers=access, json=result).status_code == 204

    assert send(owner, access, "reply", topic="talk", text="Thanks.", answers="p1")["status"] == "accepted"

    [(letter, text)] = letters(store)
    assert (text, letter.authority, letter.reply_to, letter.answer_missing) == ("Thanks.", "owner_word", None, False)
    assert letter.reply_session == "guardian-session"
    for message, emoji in [("news-talk", "👍"), ("news-talk", None), ("p1", "🌊"), ("unknown", "👍")]:
        assert owner.post("/channel/emojis", headers=access, json={"message": message, "emoji": emoji}).status_code == 204
    assert store.letters.fetch(guardian, letter.letter_id).owner_emojis == []
    assert len(letters(store)) == 1
    assert owner.post("/channel/emojis", headers=access, json={"message": "news-talk", "emoji": "🌊"}).status_code == 204
    taken = store.letters.take(guardian, letter.letter_id)
    assert [emoji.model_dump() for emoji in taken.owner_emojis] == [{"emoji": "🌊", "message": "News"}]
    assert taken.envelope.authority == "owner_word"
    assert store.letters.take(guardian, letter.letter_id).owner_emojis == []


def test_waiting_questions_are_read_one_at_a_time_and_dropped_on_stop() -> None:
    started, release, finished = Event(), Event(), Event()
    read: list[str] = []

    def answer(action: str) -> str:
        read.append(action)
        started.set()
        assert release.wait(10)  # wait-ok: the test releases it
        return action

    sent = SimpleNamespace(send_answer=lambda *_: finished.set())
    replies = MenuReplies(cast(Queue, sent), answer)
    replies.start()
    for action in ("status", "limits", "inbox"):
        replies.ask(MenuQuestion("bridge", None, None, action))
    assert started.wait(10)  # wait-ok: the first read starts
    assert read == ["status"]
    replies.stop()
    release.set()
    assert finished.wait(10)  # wait-ok: the running read ends

    assert read == ["status"]


def items_sent(owner: TestClient, access: dict[str, str]) -> list[object]:
    return [entry["items"] for entry in owner.get(_ENTRIES, headers=access).json() if entry["command"] == "menu_update"]


@pytest.mark.parametrize("edit", ["before", "while off"])
def test_a_menu_that_comes_back_is_sent_whole_after_all_custom_items_are_removed(door: Door, edit: str) -> None:
    owner, _, _ = door
    access = connect(owner)
    review(owner, access)
    if edit == "before":
        assert change_menu(owner, "review", remove=True) == 204
        [clear] = owner.get(_ENTRIES, headers=access).json()
        assert owner.post(f"{_ENTRIES}/{clear['id']}/result", headers=access, json={"status": "failed", "reason": "rejected"}).status_code == 204
    assert switch(owner, "incoming", "menu") == 204
    if edit == "while off":
        assert change_menu(owner, "review", remove=True) == 204
    assert owner.patch(f"{_OWNER}/bridge", json={"mode": "simple"}).status_code == 204
    access = auth(owner.post(f"{_OWNER}/bridge/key").json()["key"])
    assert owner.get("/channel", headers=access).status_code == 200

    assert switch(owner, "incoming", "menu", on=True) == 204

    assert items_sent(owner, access) == [[_DASHBOARD_MENU]]


def test_a_failed_menu_sent_again_is_the_present_one(door: Door) -> None:
    owner, _, store = door
    access = connect(owner)
    assert change_menu(owner, "review", add=True, description="Review") == 204
    [update] = owner.get(_ENTRIES, headers=access).json()
    assert owner.post(f"{_ENTRIES}/{update['id']}/result", headers=access, json={"status": "failed", "reason": "rejected"}).status_code == 204
    # The program moves to a new place with only the built-in menu item.
    moved: Channel = store.channels.configuration("bridge").model_copy(update={"menu": [], "place": "elsewhere"})
    set_test_channel(store, moved)
    [failed] = [entry for entry in store.history.settled("bridge") if entry.command is not None and entry.command.kind == "menu_update"]

    store.history.resend("bridge", failed.id)

    assert items_sent(owner, access) == [[_DASHBOARD_MENU]]
