import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
import test_program_door
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.services import limits as limit_service
from legion.services.post import Envelope, MailStore
from test_program_door import (
    _OWNER,
    _SETTINGS,
    _TALK,
    auth,
    create,
    save_topic,
)
from waiting import eventually

door = test_program_door.door

_WITH_MENU = {**_SETTINGS, "capabilities": {"toLegion": ["text", "files", "menu"], "fromLegion": ["text", "files"], "modes": ["simple", "topics"]}}
_ENTRIES = "/channel/entries"

Door = tuple[TestClient, FastAPI, MailStore]


def change_menu(owner: TestClient, command: str, **change: object) -> int:
    return owner.patch(f"{_OWNER}/bridge", json={"menu": {"command": command, **change}}).status_code


def connect(owner: TestClient, config: dict[str, object] = _WITH_MENU) -> dict[str, str]:
    # A connected program with a talk, a follow and a leave topic, and no commands left to carry out.
    access = auth(create(owner, config))
    assert owner.get("/channel", headers=access).status_code == 200
    return access


def places(owner: TestClient, tmp_path: Path, access: dict[str, str]) -> Path:
    repository = tmp_path / "blog"
    repository.mkdir()
    assert save_topic(owner, "talk", "Talk", **_TALK) == 204
    assert save_topic(owner, "follow", "Follow", purpose="follow", repositories={"action": "only", "value": str(repository)}) == 204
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


def letters(store: MailStore) -> list[tuple[Envelope, str]]:
    return [(letter, store.inbox_letter(letter.letter_id).manifest.text) for letter in store.inbox_envelopes()]


@pytest.mark.parametrize("topic", ["talk", "follow", "leave", None])
@pytest.mark.parametrize(("action", "shown"), [("status", "Status"), ("limits", "No accounts"), ("inbox", "Needs you")])
def test_a_tapped_or_typed_command_is_answered_in_its_place(door: Door, tmp_path: Path, topic: str | None, action: str, shown: str) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)

    choices: list[tuple[str, dict[str, str]]] = [("tapped", {"menu": action}), ("typed", {"text": f" /{action} "})]
    for identifier, extra in choices:
        receipt = send(owner, access, identifier, topic=topic, **extra)
        assert receipt == {"status": "accepted", "letter_id": None, "answer": None}
        [entry] = answers(owner, access)
        assert (entry["kind"], entry["topic"]) == ("message", topic) if topic else (entry["kind"], "topic" in entry) == ("message", False)
        assert shown in str(entry["text"])
        assert "\x1b" not in str(entry["text"])
        assert max(len(line) for line in str(entry["text"]).splitlines()) <= 40

    assert letters(store) == []


def test_a_repeat_is_answered_once(door: Door) -> None:
    owner, _, _ = door
    access = connect(owner)

    first = send(owner, access, "same", menu="status")
    assert len(answers(owner, access)) == 1
    assert send(owner, access, "same", menu="status") == first
    send(owner, access, "next", menu="inbox")

    [entry] = answers(owner, access)
    assert "Needs you" in str(entry["text"])


@pytest.mark.parametrize("who", [{"sender": "Alex"}, {"forwarded": True}])
def test_only_the_owners_own_choice_shows_accounts_and_letters(door: Door, tmp_path: Path, who: dict[str, Any]) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)
    assert change_menu(owner, "review", add=True, description="Review", text="Check the pull requests.") == 204
    settle(owner, access)

    send(owner, access, "report", topic="talk", menu="status", **who)
    send(owner, access, "message", topic="leave", menu="review", **who)

    assert owner.get(_ENTRIES, headers=access).json() == []
    assert sorted((letter.authority, text) for letter, text in letters(store)) == [("information", "/status"), ("information", "Check the pull requests.")]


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


@pytest.mark.parametrize(("extra", "text"), [({"menu": "unknown"}, "/unknown"), ({"text": "/unknown"}, "/unknown"), ({"text": "/status now"}, "/status now")])
def test_an_unknown_command_is_an_ordinary_message(door: Door, tmp_path: Path, extra: dict[str, str], text: str) -> None:
    owner, _, store = door
    access = connect(owner)
    places(owner, tmp_path, access)

    send(owner, access, "one", topic="talk", **extra)

    [(letter, saved)] = letters(store)
    assert (saved, letter.authority) == (text, "owner_word")


def test_a_channel_without_a_menu_takes_no_choice_and_shows_none(door: Door, tmp_path: Path) -> None:
    owner, _, store = door
    access = connect(owner, _SETTINGS)
    assert "menu" not in owner.get("/channel", headers=access).json()
    fields = {"id": "one", "written_at": 1000, "menu": "status", "manifest": {"text": ""}}
    assert owner.post("/channel/letters", files={"metadata": (None, json.dumps(fields))}, headers=access).status_code == 403
    places(owner, tmp_path, access)

    send(owner, access, "two", topic="talk", text="/status")

    assert [text for _, text in letters(store)] == ["/status"]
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
    assert owner.get("/channel", headers=access).json()["menu"] == []
    assert change_menu(owner, "status", add=True, description="What is running") == 204
    assert change_menu(owner, "review", add=True, description="Review", text="private prepared text") == 204

    [waiting] = owner.get(_ENTRIES, headers=access).json()
    items = [{"name": "status", "text": "What is running"}, {"name": "review", "text": "Review"}]
    assert (waiting["command"], waiting["items"]) == ("menu_update", items)
    assert owner.get("/channel", headers=access).json()["menu"] == items
    # What the program does not see changes nothing for it.
    assert change_menu(owner, "review", text="other") == 204
    assert owner.get(_ENTRIES, headers=access).json() == [waiting]

    assert owner.post(f"{_ENTRIES}/{waiting['id']}/result", headers=access, json={"status": "failed", "reason": "rejected"}).status_code == 204
    [failed] = owner.get(_OWNER).json()[0]["failed"]
    assert failed["failure"] == "The channel rejected the entry"
    assert owner.post(f"{_OWNER}/bridge/entries/{failed['id']}/resend").status_code == 204
    [again] = owner.get(_ENTRIES, headers=access).json()
    assert (again["id"] != waiting["id"], again["items"]) == (True, items)

    assert change_menu(owner, "status", remove=True) == 204
    assert change_menu(owner, "review", remove=True) == 204
    [empty] = owner.get(_ENTRIES, headers=access).json()
    assert empty["items"] == []


def test_a_menu_command_and_a_mode_command_do_not_replace_each_other(door: Door) -> None:
    owner, _, _ = door
    access = connect(owner)
    assert change_menu(owner, "status", add=True, description="Status") == 204
    assert owner.patch(f"{_OWNER}/bridge", json={"mode": "simple"}).status_code == 204

    assert sorted(entry["command"] for entry in owner.get(_ENTRIES, headers=access).json()) == ["menu_update", "mode_update"]


@pytest.mark.parametrize(
    "change",
    [
        {"command": "Bad name", "add": True, "description": "x"},
        {"command": "x" * 33, "add": True, "description": "x"},
        {"command": "review", "add": True, "description": " "},
        {"command": "missing", "description": "x"},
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
