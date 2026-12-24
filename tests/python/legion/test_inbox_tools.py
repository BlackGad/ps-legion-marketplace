import asyncio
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
from legion.services.post import Mailbox, PostError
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
