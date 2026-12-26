import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest
import test_skill_channels
from conftest import REPO
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.core._run import hidden_creation_flags
from legion.host._channel_pipe import ChannelPipe
from legion.services.post.channels import Message
from legion.services.post.letters import (
    Manifest,
    Part,
    PostServices,
    Reader,
)
from test_skill_channels import (
    BASE,
    PAIR,
    Lantern,
    poll,
    talk,
)
from waiting import eventually

app = test_skill_channels.app
client = test_skill_channels.client
events = test_skill_channels.events
state = test_skill_channels.state

pytestmark = pytest.mark.integration
PROGRAM = REPO / "tests/fixtures/post-channel"
PAYLOAD = b"file through a path"


@pytest.fixture
def lantern(tmp_path: Path) -> Lantern:
    skill = tmp_path / "skills/legion-lantern"
    shutil.copytree(PROGRAM, skill / "lamp")
    (skill / "SKILL.md").write_text("Lantern")
    (skill / "channel.json").write_text(
        json.dumps(
            {
                "id": "lantern",
                "name": "Lantern",
                "description": "A light",
                "program": "lamp",
                "capabilities": {"toLegion": ["text", "files"], "fromLegion": ["text", "files"], "modes": ["simple"]},
            }
        )
    )
    return Lantern()


def test_program_pairs_exchanges_files_restarts_and_stops(client: TestClient, app: FastAPI, lantern: Lantern, tmp_path: Path) -> None:
    program = tmp_path / "skills/legion-lantern/lamp"
    session = client.post(PAIR, json={"action": "start", "kind": "lantern", "id": "fern"}).json()["session"]
    assert poll(client, session, "ask")["secret"]
    client.post(PAIR, json={"action": "answer", "session": session, "answer": lantern.key}).raise_for_status()
    assert poll(client, session, "confirm")["person"] == "Alex (one)"
    assert (program / "stopped").is_file()
    (program / "stopped").unlink()
    assert client.post(PAIR, json={"action": "confirm", "session": session}).json()["step"] == "connected"
    mail: PostServices = app.state.mail
    talk(mail)
    reader = Reader("stone", "session", "chat")
    manifest = Manifest(text="outgoing", parts=[Part(part_id="f", display_name="file", size=len(PAYLOAD), digest=hashlib.sha256(PAYLOAD).hexdigest())])
    message = Message(id="out", version=mail.topic_post.filters(reader, None).version)
    with mail.topic_post.send(reader, message, manifest) as outgoing:
        outgoing.upload.start("f")
        outgoing.upload.write(PAYLOAD)
        outgoing.upload.end()
    [letter] = eventually(lambda: mail.letters.waiting(reader), "real program returned a letter", timeout=10)
    saved = mail.letters.take(reader, letter.letter_id)
    assert saved.manifest.text == "reply"
    assert saved.manifest.parts[0].digest == manifest.parts[0].digest
    eventually(lambda: any(item.kind == "message" for item in mail.history.settled("fern")), "real program answered entry", timeout=10)
    crash = program / "crash"
    crash.touch()
    mail.queue.send_test("fern", None, "simple")
    eventually(lambda: client.get(BASE).json()[0]["unconfirmed"], "interrupted message may have arrived", timeout=10)
    crash.unlink()

    def opened_twice() -> bool:
        return (program / "opened").read_text() == "2"

    eventually(opened_twice, "real program restarted", timeout=10)
    assert client.request("DELETE", BASE + "/fern", json={"ends": [None]}).is_success
    assert (program / "stopped").is_file()


def test_channel_exits_when_service_is_killed(tmp_path: Path) -> None:
    program = tmp_path / "child"
    program.mkdir()
    (program / "__main__.py").write_text(
        dedent("""
        import json
        import sys
        from pathlib import Path

        frame = json.loads(sys.stdin.readline())
        print(json.dumps({"id": frame["id"], "result": None}), flush=True)
        for line in sys.stdin:
            pass
        Path(__file__).with_name("eof").touch()
    """)
    )
    parent = tmp_path / "service.py"
    parent.write_text(
        dedent("""
        import asyncio
        import sys
        from pathlib import Path
        from legion.host._channel_pipe import ChannelPipe

        async def handle(*args):
            raise AssertionError

        async def main():
            folder = Path(sys.argv[1])
            pipe = await ChannelPipe.start(folder, handle)
            await pipe.call("open", seconds=10)
            (folder / "ready").touch()
            await asyncio.Future()

        asyncio.run(main())
    """)
    )
    env = {name: os.environ[name] for name in ("SYSTEMROOT",) if name in os.environ}
    python = sys.executable
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        python = getattr(sys, "_base_executable", python)
        env["__PYVENV_LAUNCHER__"] = sys.executable
    with subprocess.Popen([python, "-I", str(parent), str(program)], env=env, creationflags=hidden_creation_flags()) as process:
        try:
            eventually((program / "ready").exists, "test service started its real channel", timeout=10)
        finally:
            process.kill()
            process.wait(timeout=5)
    eventually((program / "eof").exists, "channel received EOF after service was killed", timeout=10)


@pytest.mark.parametrize("reply", ["garbage", "silent", "flood"])
def test_unresponsive_program_does_not_block_another(tmp_path: Path, reply: str) -> None:
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "__main__.py").write_text(
        dedent(f"""
        import json
        import sys
        import threading

        opening = sys.stdin.readline()
        if {reply!r} == "garbage":
            print("garbage", flush=True)
            sys.stdout.write("x" * (1024 * 1024))
            sys.stdout.flush()
        if {reply!r} == "flood":
            for number in range(64):
                print(json.dumps({{"id": number, "call": "channel", "data": None}}), flush=True)
            print(json.dumps({{"id": json.loads(opening)["id"], "result": None}}), flush=True)
            sys.stdin.readline()
            print(json.dumps({{"id": 64, "call": "channel", "data": None}}), flush=True)
        threading.Event().wait()
    """)
    )
    available = tmp_path / "available"
    available.mkdir()
    (available / "__main__.py").write_text(
        dedent("""
        import json
        import sys

        for line in sys.stdin:
            print(json.dumps({"id": json.loads(line)["id"], "result": None}), flush=True)
    """)
    )

    async def handle(_call: str, _data: object, _paths: object) -> object:
        await asyncio.Future()

    async def exchange() -> None:
        first = await ChannelPipe.start(busy, handle)
        try:
            second = await ChannelPipe.start(available, handle)
            try:
                call = "open"
                if reply == "flood":
                    assert await first.call("open", seconds=4) is None
                    call = "entry"
                failed = asyncio.create_task(first.call(call, seconds=1 if reply == "silent" else 4))
                assert await second.call("open", seconds=5) is None
                with pytest.raises(TimeoutError if reply == "silent" else ConnectionError):
                    await failed
                stopping = asyncio.create_task(first.close())
                assert await second.call("entry", seconds=5) is None
                await asyncio.wait_for(stopping, 10)
            finally:
                await second.close()
        finally:
            if first.process.returncode is None:
                await first.close()

    asyncio.run(exchange())
