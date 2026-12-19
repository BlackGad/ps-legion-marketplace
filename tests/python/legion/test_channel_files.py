import asyncio
import os
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import httpx
import pytest
from test_bridge import (
    BOT_KEY,
    LAUNCH_ID,
    Script,
    fixture_bot_folder,
    run,
    saved_messages,
    update,
)
from test_mcp_bridge import mcp_call

from legion.core._http import https_async_client
from legion.services.channels import _telegram

bot_folder = fixture_bot_folder


def use_transport(monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]) -> None:
    monkeypatch.setattr(_telegram, "https_async_client", lambda timeout: https_async_client(timeout, httpx.MockTransport(handler)))


def file_ready(path: str = "files/file.bin") -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": {"file_path": path}})


def document_update(**fields: str | int) -> dict:
    item = update(1)
    item["message"]["document"] = {"file_id": "doc-id", **fields}
    return item


@pytest.mark.usefixtures("bot_folder")
def test_voice_and_document_are_saved_and_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    voice = update(1, text=None)
    voice["message"]["voice"] = {"file_id": "voice-id", "mime_type": "audio/ogg"}
    document = update(2, text=None)
    document["message"].update(caption="read this", document={"file_id": "doc-id", "file_name": "../sender.PDF"})

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getFile"):
            name = "voice.oga" if b"voice-id" in request.content else "doc+name.pdf"
            return file_ready(f"files/{name}")
        assert len(saved_messages(tmp_path)) == int(request.url.path.endswith("/doc+name.pdf"))
        return httpx.Response(200, content=b"attachment")

    use_transport(monkeypatch, handle)
    assert run(tmp_path, Script([voice, document], KeyboardInterrupt())) == 0
    first, second = saved_messages(tmp_path)
    assert (first["text"], second["text"]) == ("", "read this")
    voice_file, document_file = first["files"][0], second["files"][0]
    assert (voice_file["kind"], document_file["kind"], document_file["name"]) == ("voice", "document", "../sender.PDF")
    for index, file in enumerate((voice_file, document_file), 1):
        saved = Path(file["path"])
        assert saved.parent == tmp_path / ".legion/messages/fixture/main/files"
        assert saved.name == f"{index:020d}-0{'.oga' if index == 1 else '.pdf'}"
        assert saved.read_bytes() == b"attachment"
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    code, response = mcp_call(capsys, "channel", home=tmp_path)
    assert code == 0
    assert [message["files"] for message in response["data"]["messages"]] == [first["files"], second["files"]]


@pytest.mark.usefixtures("bot_folder")
def test_largest_photo_is_selected_and_audio_and_video_are_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    item = update(1, text=None)
    item["message"].update(
        photo=[{"file_id": "largest", "width": 200, "height": 200}, {"file_id": "smallest", "width": 100, "height": 100, "file_size": 500}],
        audio={"file_id": "audio"},
        video={"file_id": "video"},
    )
    selected: list[bytes] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            selected.append(request.content)
            return file_ready()
        return httpx.Response(200, content=b"attachment")

    use_transport(monkeypatch, handle)
    assert run(tmp_path, Script([item], KeyboardInterrupt())) == 0
    assert selected == [b"file_id=audio", b"file_id=largest", b"file_id=video"]
    assert [file["kind"] for file in saved_messages(tmp_path)[0]["files"]] == ["audio", "photo", "video"]


@pytest.mark.usefixtures("bot_folder")
def test_too_large_file_is_listed_as_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[httpx.Request] = []
    use_transport(monkeypatch, lambda request: (requests.append(request), file_ready())[1])
    item = document_update(file_size=_telegram.MAX_DOWNLOAD_BYTES + 1)
    assert run(tmp_path, Script([item], KeyboardInterrupt())) == 0
    assert not requests
    file = saved_messages(tmp_path)[0]["files"][0]
    assert file["path"] is None
    assert file["skipped"] == "too large to download (21 MB; Telegram bots download up to 20 MB)"


@pytest.mark.usefixtures("bot_folder")
def test_stream_cannot_write_past_the_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    limit = 2 * 65536
    monkeypatch.setattr(_telegram, "MAX_DOWNLOAD_BYTES", limit)
    folder = tmp_path / ".legion/messages/fixture/main/files"
    sizes: list[int] = []

    class TooBig(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            for _ in range(3):
                yield b"x" * 65536
                sizes.append(next(folder.iterdir()).stat().st_size)

    use_transport(monkeypatch, lambda request: file_ready() if request.method == "POST" else httpx.Response(200, stream=TooBig()))
    assert run(tmp_path, Script([document_update(file_size=1)], KeyboardInterrupt())) == 0
    assert sizes == [65536, limit]
    assert saved_messages(tmp_path)[0]["files"][0]["skipped"].startswith("too large to download")
    assert not list(folder.iterdir())


@pytest.mark.usefixtures("bot_folder")
@pytest.mark.parametrize("failure", ["http", "token-in-stream", "timeout"])
def test_download_failure_keeps_the_text_and_hides_the_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture, failure: str
) -> None:
    monkeypatch.setattr(_telegram, "DOWNLOAD_TIMEOUT", 0.2 if failure == "timeout" else 15.0)

    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"x" * (65536 - 3) + BOT_KEY[:3].encode()
            if failure == "timeout":
                await asyncio.Future()
            if failure == "http":
                raise httpx.ReadError(f"thrown from https://example.invalid/{BOT_KEY}")
            yield BOT_KEY[3:].encode()

    use_transport(monkeypatch, lambda request: file_ready() if request.method == "POST" else httpx.Response(200, stream=Broken()))
    item = document_update(file_name=f"../{BOT_KEY}.txt")
    item["message"]["text"] = f"keep this {BOT_KEY}"
    item["message"]["from"]["username"] = BOT_KEY
    script = Script([item], KeyboardInterrupt())
    assert run(tmp_path, script) == 0
    assert script.calls[-1]["offset"] == "2"
    [message] = saved_messages(tmp_path)
    assert message["text"] == "keep this [hidden]"
    assert message["files"][0]["skipped"] == ("download took too long" if failure == "timeout" else "download failed")
    assert message["files"][0]["path"] is None
    captured = capsys.readouterr()
    assert BOT_KEY not in captured.out + captured.err + caplog.text
    for path in (tmp_path / ".legion/messages").rglob("*"):
        assert BOT_KEY not in path.name
        if path.is_file():
            assert BOT_KEY.encode() not in path.read_bytes()


@pytest.mark.usefixtures("bot_folder")
def test_interrupted_download_is_fetched_again_and_files_pruned_with_their_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    attempts = 0
    folder = tmp_path / ".legion/messages/fixture/main"
    item = document_update(file_name="sender.extensiontoolong")

    class Interrupted(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"x" * 65536
            raise KeyboardInterrupt

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        if request.method == "POST":
            return file_ready()
        attempts += 1
        if attempts == 1:
            return httpx.Response(200, stream=Interrupted())
        return httpx.Response(200, content=b"redelivered")

    use_transport(monkeypatch, handle)
    assert run(tmp_path, Script([item])) == 0
    assert not saved_messages(tmp_path)
    # A killed process can leave a file behind before its record exists.
    partial = folder / "files/00000000000000000001-0.bin"
    partial.write_bytes(b"left by crash")
    assert run(tmp_path, Script([item], [item], KeyboardInterrupt())) == 0
    assert attempts == 2
    [file] = saved_messages(tmp_path)[0]["files"]
    saved = Path(file["path"])
    assert saved.name == "00000000000000000001-0.bin"
    assert saved.read_bytes() == b"redelivered"
    monkeypatch.setenv("LEGION_LAUNCH_ID", LAUNCH_ID)
    assert mcp_call(capsys, "channel", home=tmp_path)[0] == 0
    record = folder / "done/00000000000000000001.json"
    assert record.is_file()
    assert saved.is_file()
    assert run(tmp_path, Script([item], KeyboardInterrupt())) == 0
    assert attempts == 2
    past = time.time() - 8 * 86400
    os.utime(record, (past, past))
    assert mcp_call(capsys, "channel", home=tmp_path)[0] == 0
    assert not record.exists()
    assert not saved.exists()
