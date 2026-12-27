import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import test_post_door
from fastapi.testclient import TestClient
from legion.core._launch_record import LAUNCH_ID
from legion.host._health import Health
from legion.host._post_summary import TOPICS_LATE
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.mcp import _inbox_tools
from legion.mcp.server import call
from post_fixtures import LETTERS, caller, mailbox
from pydantic import SecretStr
from test_post_door import proof
from waiting import eventually

app = test_post_door.app
client = test_post_door.client
notices = test_post_door.notices
state = test_post_door.state

_OWNER = "/post/owner/channels"
_ENTRIES = "/channel/entries"


def connect(client: TestClient, *, emojis: bool = True) -> dict[str, str]:
    capabilities = {"toLegion": ["text"], "fromLegion": ["text", *(["emojis"] if emojis else [])], "modes": ["simple"]}
    created = client.post(_OWNER, json={"name": "Fern", "mode": "simple", "capabilities": capabilities})
    access = {"Authorization": f"Bearer {created.json()['key']}"}
    assert client.get("/channel", headers=access).status_code == 200
    change: dict[str, object] = {"purpose": "talk", "guardians": {"action": "only", "value": "keeper"}}
    assert client.patch(f"{_OWNER}/fern/topics", json=change).status_code == 204
    return access


def arrive(client: TestClient, access: dict[str, str]) -> str:
    fields = {"id": "m812", "written_at": time.time(), "manifest": {"text": "Hello"}}
    return client.post("/channel/letters", files={"metadata": (None, json.dumps(fields))}, headers=access).json()["letter_id"]


def react(client: TestClient, headers: dict[str, str], letter: str, emoji: str) -> httpx.Response:
    return client.post(f"{LETTERS}/{letter}/emoji", json={"emoji": emoji}, headers=headers)


def report(client: TestClient, access: dict[str, str], entry: str, status: str, **extra: str) -> None:
    assert client.post(f"{_ENTRIES}/{entry}/result", headers=access, json={"status": status, **extra}).status_code == 204


@pytest.fixture
def keeper(client: TestClient, tmp_path: Path) -> dict[str, str]:
    assert client.app  # The mailbox is made after the running app.
    return proof(caller(tmp_path, mailbox(tmp_path, "repo")))


@pytest.mark.parametrize("own_first", [False, True])
def test_an_emoji_reaches_the_program_and_a_newer_one_replaces_it(client: TestClient, keeper: dict[str, str], own_first: bool) -> None:
    access = connect(client)
    letter = arrive(client, access)

    assert client.get(_ENTRIES, headers=access).json() == []
    first_id = None
    if own_first:
        assert react(client, keeper, letter, "👍").status_code == 204
        [first] = client.get(_ENTRIES, headers=access).json()
        first_id = first["id"]
        report(client, access, first_id, "done")
    taken = client.post(f"{LETTERS}/{letter}/take", headers=keeper).raise_for_status().json()
    assert client.post(f"{LETTERS}/{letter}/take", headers=keeper).json() == taken
    queued = client.get(_ENTRIES, headers=access).json()
    if own_first:
        assert queued == []
    else:
        [first] = queued
        first_id = first["id"]
        assert {key: first[key] for key in ("kind", "message", "emoji")} == {"kind": "reaction", "message": "m812", "emoji": "👀"}
    assert react(client, keeper, letter, "✅").status_code == 204

    [newer] = client.get(_ENTRIES, headers=access).json()
    assert (newer["emoji"], newer["id"] != first_id) == ("✅", True)
    report(client, access, newer["id"], "done")
    assert client.get(_ENTRIES, headers=access).json() == []
    filters = client.post("/post/filters", headers=keeper, content=b"null").json()
    assert (filters["earlier_failed"], filters["earlier_unconfirmed"]) == (0, 0)


@pytest.mark.parametrize(("reaction_status", "edited", "own_on_edit"), [("failed", False, False), ("done", True, False), ("done", True, True)])
def test_a_first_sign_is_for_the_letter_version(client: TestClient, keeper: dict[str, str], reaction_status: str, edited: bool, own_on_edit: bool) -> None:
    access = connect(client)
    original = arrive(client, access)
    assert react(client, keeper, original, "✅").status_code == 204
    [own] = client.get(_ENTRIES, headers=access).json()
    report(client, access, own["id"], reaction_status)
    letter = original
    if edited:
        fields = {"id": "edit-1", "edits": "m812", "written_at": time.time(), "manifest": {"text": "Changed"}}
        letter = client.post("/channel/letters", files={"metadata": (None, json.dumps(fields))}, headers=access).json()["letter_id"]
    if own_on_edit:
        assert react(client, keeper, letter, "👍").status_code == 204

    assert client.post(f"{LETTERS}/{letter}/take", headers=keeper).is_success

    [entry] = client.get(_ENTRIES, headers=access).json()
    assert (entry["message"], entry["emoji"]) == ("m812", "👍" if own_on_edit else "👀")
    if edited:
        assert client.post(f"{LETTERS}/{original}/take", headers=keeper).is_success
        assert client.get(_ENTRIES, headers=access).json() == [entry]


def test_an_emoji_the_channel_does_not_know_reaches_the_guardian_as_failed(client: TestClient, keeper: dict[str, str]) -> None:
    access = connect(client)
    letter = arrive(client, access)
    assert client.post(f"{LETTERS}/{letter}/take", headers=keeper).is_success
    [sign] = client.get(_ENTRIES, headers=access).json()
    report(client, access, sign["id"], "failed", reason="unsupported")
    counts = client.post("/post/filters", headers=keeper, content=b"null").json()
    assert (counts["earlier_failed"], counts["earlier_unconfirmed"], counts["failures"]) == (0, 0, [])
    assert client.get(_OWNER).json()[0]["failed"] == []
    assert "Emoji" not in summary(client, keeper)

    assert react(client, keeper, letter, "🦄").status_code == 204
    [entry] = client.get(_ENTRIES, headers=access).json()
    report(client, access, entry["id"], "failed", reason="unsupported")

    assert client.post("/post/filters", headers=keeper, content=b"null").json()["earlier_failed"] == 1
    [failed] = client.get(_OWNER).json()[0]["failed"]
    assert failed["failure"] == "The channel does not support this entry"
    assert client.post(f"{_OWNER}/fern/entries/{entry['id']}/resend").status_code == 409


def summary(client: TestClient, headers: dict[str, str]) -> str:
    def complete() -> list[str]:
        text = client.post("/post/summary", content="null", headers=headers).json()
        return [] if TOPICS_LATE in text else [text]

    return eventually(complete, "a summary with its topic lines", timeout=10)[0]


def test_only_the_guardian_that_put_a_failed_emoji_reads_the_letter_and_why(client: TestClient, keeper: dict[str, str], tmp_path: Path) -> None:
    other = proof(caller(tmp_path, mailbox(tmp_path, "second", "other"), guardian="other"))
    access = connect(client)
    letter = arrive(client, access)
    assert react(client, keeper, letter, "a_very_long_custom_emoji_name_of_this_channel").status_code == 204
    [entry] = client.get(_ENTRIES, headers=access).json()

    report(client, access, entry["id"], "failed", reason="unsupported")

    preview = f"Emoji a_very_long_custom_emoji_name_of_this_channel on letter {letter}"
    reason = "The channel does not support this entry"
    filters = client.post("/post/filters", headers=keeper, content=b"null").json()
    assert filters["failures"] == [{"channel": "fern", "preview": preview, "reason": reason}]
    assert client.post("/post/filters", headers=other, content=b"null").json()["failures"] == []
    line = f'Channel fern: "{preview}" failed: {reason}.'
    assert line in summary(client, keeper)
    assert "Emoji" not in summary(client, other)


def test_a_failed_emoji_without_a_reason_is_a_whole_sentence(client: TestClient, keeper: dict[str, str]) -> None:
    access = connect(client)
    letter = arrive(client, access)
    assert react(client, keeper, letter, "🦄").status_code == 204
    [entry] = client.get(_ENTRIES, headers=access).json()

    report(client, access, entry["id"], "failed")

    assert f'"Emoji 🦄 on letter {letter}" failed.' in summary(client, keeper)


def test_an_emoji_that_legion_gave_up_is_named_and_a_replaced_one_is_not(client: TestClient, keeper: dict[str, str]) -> None:
    access = connect(client)
    letter = arrive(client, access)
    assert react(client, keeper, letter, "old").status_code == 204
    assert react(client, keeper, letter, "new").status_code == 204
    change = {"purpose": "talk", "guardians": {"action": "only", "value": "other"}}
    assert client.patch(f"{_OWNER}/fern/topics", json=change).status_code == 204
    assert client.get(_ENTRIES, headers=access).json() == []

    text = summary(client, keeper)

    assert f'"Emoji new on letter {letter}" failed: The topic changed.' in text
    assert "Emoji old" not in text


@pytest.mark.parametrize("emojis", [True, False])
def test_the_react_hint_comes_only_with_a_letter_that_can_take_an_emoji(client: TestClient, keeper: dict[str, str], emojis: bool) -> None:
    hint = "`react` of `inbox_write`"
    assert hint not in summary(client, keeper)
    arrive(client, connect(client, emojis=emojis))

    assert (hint in summary(client, keeper)) is emojis


@pytest.mark.parametrize(
    ("emojis", "purpose", "status", "detail"),
    [
        (False, "talk", 400, "This channel has no emojis. Write a message instead."),
        (True, "leave", 400, "This letter has no way back through a topic."),
    ],
)
def test_an_emoji_that_cannot_go_says_why(client: TestClient, tmp_path: Path, emojis: bool, purpose: str, status: int, detail: str) -> None:
    repo = mailbox(tmp_path, "repo")
    keeper = proof(caller(tmp_path, repo))
    access = connect(client, emojis=emojis)
    letter = arrive(client, access)
    if purpose == "leave":
        change = {"purpose": "leave", "repositories": {"action": "only", "value": str(repo)}}
        assert client.patch(f"{_OWNER}/fern/topics", json=change).status_code == 204

    assert client.post(f"{LETTERS}/{letter}/take", headers=keeper).is_success
    response = react(client, keeper, letter, "👀")

    assert (response.status_code, response.json()["detail"]) == (status, detail)
    assert client.get(_ENTRIES, headers=access).json() == []


def test_inbox_write_puts_an_emoji_on_a_letter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "repo"))
    monkeypatch.setenv(LAUNCH_ID, launch.launch_id)
    folder = ServiceFolder(tmp_path)
    folder.prepare()
    folder.publish(ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64)))
    sent: list[tuple[str, dict[str, str]]] = []

    def exchange(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path, json.loads(request.read())))
        return httpx.Response(204)

    monkeypatch.setattr(_inbox_tools, "post_http", lambda _: httpx.Client(transport=httpx.MockTransport(exchange)))
    with folder.acquire():
        reply = asyncio.run(call(tmp_path, "inbox_write", lambda _: {"action": "react", "letter_id": "b" * 32, "emoji": "👀"}))

    assert reply.error is None
    assert sent == [(f"{LETTERS}/{'b' * 32}/emoji", {"emoji": "👀"})]
