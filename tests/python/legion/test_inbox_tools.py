import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from legion.core._launch_record import LAUNCH_ID
from legion.host._health import Health
from legion.host._post_client import PostClient
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.services.post.letters import Letter, Mailbox, PostError
from legion.mcp import _inbox_tools
from legion.mcp.server import call
from post_fixtures import caller, mailbox
from pydantic import SecretStr


def test_inbox_needs_running_service_without_starting_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "repo"))
    monkeypatch.setenv(LAUNCH_ID, launch.launch_id)
    response = asyncio.run(call(tmp_path, "inbox", lambda _: {}))
    assert response.error is not None
    assert "service register" in response.error["message"]
    assert not (tmp_path / ".legion/service").exists()


def test_invalid_letter_arguments_keep_values_out_of_the_error(tmp_path: Path) -> None:
    reply = asyncio.run(call(tmp_path, "inbox_write", lambda _: {"action": "send", "guardian": "keeper", "text": ["fixture private text"]}))
    assert reply.error is not None
    assert reply.error["code"] == "usage"
    assert "text" in reply.error["message"]
    assert "fixture private text" not in reply.error["message"]


def test_send_exposes_its_generated_retry_id_after_a_lost_receipt(tmp_path: Path) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "repo"))
    folder = ServiceFolder(tmp_path)
    folder.prepare()
    folder.publish(ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64)))
    saved = []

    def exchange(request: httpx.Request) -> httpx.Response:
        # Lose the first receipt after the complete body has arrived.
        saved.append(re.search(rb'"message_id":"([a-f0-9]{32})"', request.read()))
        if len(saved) == 1:
            raise httpx.ReadError("fixture lost receipt")
        return httpx.Response(200, json={"letter_id": "b" * 32})

    destination = Mailbox(guardian="keeper")
    with folder.acquire(), httpx.Client(transport=httpx.MockTransport(exchange)) as http:
        post = PostClient(http, tmp_path, launch)
        with pytest.raises(PostError, match=r"Post did not answer\. To retry, send the same letter with message_id `[a-f0-9]{32}`\.") as error:
            post.send(destination, "Work", [], None, None)
        retry_id = str(error.value).split("`")[1]
        receipt = post.send(destination, "Work", [], retry_id, None)
        assert receipt.letter_id == "b" * 32
    assert [match[1].decode() if match else None for match in saved] == [retry_id, retry_id]


def test_inbox_write_answers_a_topic_through_messages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "repo"))
    monkeypatch.setenv(LAUNCH_ID, launch.launch_id)
    folder = ServiceFolder(tmp_path)
    folder.prepare()
    folder.publish(ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64)))
    routes: list[str] = []
    letter_id = "b" * 32

    def exchange(request: httpx.Request) -> httpx.Response:
        routes.append(request.url.path)
        if request.method == "GET" or request.url.path.endswith("/take"):
            return httpx.Response(
                200,
                json={
                    "envelope": {
                        "letter_id": letter_id,
                        "sequence": 1,
                        "source": None,
                        "source_session": "",
                        "source_name": "Owner",
                        "source_channel": "example",
                        "source_topic": None,
                        "topic_name": "Example, outside topics",
                        "destination": {"guardian": "keeper"},
                        "message_id": "question-edit",
                        "edits": "question",
                        "reply_to": None,
                        "reply_session": None,
                        "first_line": "Question",
                        "saved_at": 1,
                        "state": "taken",
                        "taken_guardian": "keeper",
                        "taken_session": launch.session_id,
                        "taken_conversation": launch.conversation_id,
                        "taken_at": 2,
                        "done_at": None,
                        "note": None,
                    },
                    "manifest": {"text": "Updated question"},
                    "previous_text": "Question",
                    "owner_emojis": [{"emoji": "👍", "message": "Earlier reply"}],
                },
            )
        body = request.read()
        assert b'"reply_to":"' + letter_id.encode() + b'"' in body
        assert b'"version":null' in body
        return httpx.Response(200, json={"message_id": "sample", "status": "accepted", "topics": [{"channel": "example", "id": "talk", "name": "Talk"}]})

    monkeypatch.setattr(_inbox_tools, "post_http", lambda _: httpx.Client(transport=httpx.MockTransport(exchange)))
    with folder.acquire():
        taken = asyncio.run(call(tmp_path, "inbox_write", lambda _: {"action": "take", "letter_id": letter_id}))
        reply = asyncio.run(call(tmp_path, "inbox_write", lambda _: {"action": "answer", "letter_id": letter_id, "text": "Yes"}))
    assert taken.error is None
    edited = Letter.model_validate(taken.data)
    assert edited.envelope.edits == "question"
    assert edited.envelope.topic_name == "Example, outside topics"
    assert [emoji.model_dump() for emoji in edited.owner_emojis] == [{"emoji": "👍", "message": "Earlier reply"}]
    assert edited.previous_text == "Question"
    assert edited.manifest.text == "Updated question"
    assert reply.error is None
    assert routes == [f"/post/letters/{letter_id}/take", f"/post/letters/{letter_id}", "/post/messages"]


@pytest.mark.parametrize("repo", [None, "", "  ", "../shop"], ids=["none", "empty", "blank", "another repository"])
def test_inbox_asks_about_an_order_for_the_repository_of_the_action(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, repo: str | None) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "repo"))
    monkeypatch.setenv(LAUNCH_ID, launch.launch_id)
    folder = ServiceFolder(tmp_path)
    folder.prepare()
    folder.publish(ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64)))
    asked: list[tuple[str, str, bytes]] = []
    letter_id = "b" * 32
    refusal = {"allowed": False, "answer": "This letter is not an order. Ask the owner before you act."}

    def exchange(request: httpx.Request) -> httpx.Response:
        asked.append((request.method, request.url.path, request.read()))
        return httpx.Response(200, json=refusal)

    monkeypatch.setattr(_inbox_tools, "post_http", lambda _: httpx.Client(transport=httpx.MockTransport(exchange)))
    with folder.acquire():
        response = asyncio.run(call(tmp_path, "inbox", lambda _: {"action": "order", "letter_id": letter_id, "repo": repo}))
    assert response.error is None, response.error
    assert response.data == refusal
    [(method, path, body)] = asked
    assert (method, path) == ("POST", f"/post/letters/{letter_id}/order")
    assert json.loads(body) == (str(Path.cwd() / repo) if repo and repo.strip() else None)
