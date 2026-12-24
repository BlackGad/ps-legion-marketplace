import json
import os
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from time import time
from zipfile import ZIP_STORED, ZipFile

import httpx
from post_fixtures import CALL_HEADER, LETTERS
from test_service_host_process import running_host


def attachment(identifier: str, name: str, data: bytes, media: str, *, voice: bool = False) -> dict[str, object]:
    return {"part_id": identifier, "display_name": name, "size": len(data), "digest": sha256(data).hexdigest(), "type": media, "voice": voice}


@contextmanager
def owner_client(home: Path) -> Iterator[tuple[httpx.Client, str]]:
    folder = home / ".legion/service"
    discovery = json.loads((folder / "address.json").read_bytes())
    state = json.loads((folder / "state.json").read_bytes())
    address = f"127.0.0.1:{state['port']}"
    assert discovery == {"address": address}
    with httpx.Client(base_url=f"http://{address}", headers={"Authorization": f"Bearer {state['key']}"}, trust_env=False, timeout=5) as owner:
        yield owner, address


def program_client(address: str, key: str) -> httpx.Client:
    return httpx.Client(base_url=f"http://{address}", headers={"Authorization": f"Bearer {key}"}, trust_env=False, timeout=5)


def exercise_program(home: Path, call_id: str) -> None:
    env = dict(os.environ)
    if sys.platform == "win32":
        env["__PYVENV_LAUNCHER__"] = sys.executable
    folder = home / ".legion/service"
    owner_route = "/post/owner/channels"
    bridge = f"{owner_route}/bridge"
    entries = "/channel/entries"
    guardian = {CALL_HEADER: call_id}
    voice = b"fixture recording"
    image = b"fixture picture"
    file_name = "../fixture-name.ogg\r\nX-Injected: yes"
    incoming = {
        "id": "program-question",
        "topic": "talk",
        "written_at": time(),
        "manifest": {"text": "fixture private question", "parts": [attachment("photo", "photo.png", image, "image/png")]},
    }
    settings = {"id": "bridge", "name": "Bridge", "mode": "topics", "capabilities": {"toLegion": ["text", "files"], "fromLegion": ["text", "files"], "modes": ["topics"]}}
    with running_host(env) as first, owner_client(home) as (owner, address):
        created = owner.post(owner_route, json=settings).raise_for_status()
        key = created.json()["key"]
        with program_client(address, key) as program, program_client(address, key) as peer:
            assert program.get("/channel").raise_for_status().json()["topics"] == []
            with program.stream("GET", "/channel/events") as stream:
                assert stream.status_code == 200
                owner.patch(f"{bridge}/topics", params={"id": "talk"}, json={"name": "Talk", "purpose": "talk", "guardians": {"action": "only", "value": "keeper"}}).raise_for_status()
                event = next(line for line in stream.iter_lines() if line.startswith("data: "))
                command = json.loads(event.removeprefix("data: "))
            listed = peer.get(entries).raise_for_status().json()
            assert [item["id"] for item in listed] == [command]
            assert program.get(f"{entries}/{command}").json()["command"] == "topic_add"
            program.post(f"{entries}/{command}/result", json={"status": "done", "topic_id": "program-talk"}).raise_for_status()
            assert program.get("/channel").json()["topics"] == [{"id": "talk", "name": "Talk"}]

            incoming["written_at"] = time()

            def bring(client: httpx.Client) -> dict[str, object]:
                return client.post("/channel/letters", files={"metadata": (None, json.dumps(incoming)), "photo": ("photo.png", image)}).raise_for_status().json()

            with ThreadPoolExecutor(max_workers=2) as copies:
                one, two = copies.map(bring, (program, peer))
            assert one == two
            assert one["status"] == "accepted"
            letter = f"{LETTERS}/{one['letter_id']}"
            received = owner.post(f"{letter}/take", headers=guardian).raise_for_status().json()
            assert received["manifest"] == incoming["manifest"]
            assert owner.get(f"{letter}/files/photo", headers=guardian).content == image

            filters = owner.post("/post/filters", headers=guardian, content="null").raise_for_status().json()
            reply = {
                "id": "guardian-reply",
                "version": filters["version"],
                "reply_to": one["letter_id"],
                "manifest": {
                    "text": "fixture private reply",
                    "parts": [attachment("f1", file_name, voice, "audio/ogg", voice=True), attachment("f2", file_name, image, "text/plain\r\nX-Injected: yes")],
                },
            }
            response = owner.post("/post/messages", headers=guardian, files={"metadata": (None, json.dumps(reply)), "f1": ("fixture.ogg", voice), "f2": ("fixture.png", image)})
            assert response.raise_for_status().json()["status"] == "accepted"
            pending = program.get(entries).raise_for_status().json()
            assert len(pending) == 1
            path = f"{entries}/{pending[0]['id']}"
            message = program.get(path).raise_for_status().json()
            assert message["text"] == "fixture private reply"
            assert message["files"][0]["voice"]
            assert message["files"][0]["type"] == "audio/ogg"
            part = program.get(f"{path}/files/f1", headers={"Range": "bytes=8-"})
            assert part.status_code == 206
            assert part.headers["content-type"] == "audio/ogg"
            assert part.content == voice[8:]
            assert program.get(f"{path}/files/f1", headers={"Range": "bytes=100-"}).status_code == 416
            safe = program.get(f"{path}/files/f2", headers={"Range": "bytes=0-"})
            assert safe.headers["content-type"] == "application/octet-stream"
            assert "X-Injected" not in safe.headers
            assert safe.content == image
            for selected in ([], [("file", "f2"), ("file", "f2")]):
                archive = program.get(f"{path}/files", params=tuple(selected)).raise_for_status()
                with ZipFile(BytesIO(archive.content)) as zipped:
                    parts = [("f2~2", image)] if selected else [("f1~1", voice), ("f2~2", image)]
                    assert zipped.namelist() == [f"{identifier}-.._fixture-name.ogg__X-Injected_ yes" for identifier, _ in parts]
                    assert [zipped.read(name) for name in zipped.namelist()] == [data for _, data in parts]
                    assert all(item.compress_type == ZIP_STORED for item in zipped.infolist())

            with program.stream("GET", "/channel/events") as stream:
                assert stream.status_code == 200
                owner.post("/stop").raise_for_status()
                list(stream.iter_lines())
        stdout, stderr = first.communicate(timeout=10)
        assert first.returncode == 0
        assert not (folder / "address.json").exists()

    with running_host(env) as second, owner_client(home) as (owner, address):
        with program_client(address, key) as program, program.stream("GET", "/channel/events") as stream:
            assert program.get(path).raise_for_status().json()["text"] == "fixture private reply"
            assert stream.status_code == 200
            rotated = owner.post(f"{bridge}/key").raise_for_status().json()
            new_key = rotated["key"]
            list(stream.iter_lines())
            assert program.get("/channel").status_code == 401
        with program_client(address, new_key) as program:
            assert program.get("/channel").raise_for_status().json()["topics"][0]["id"] == "talk"
            program.post(f"{path}/result", json={"status": "unconfirmed", "message_ids": ["remote-reply"]}).raise_for_status()
            assert program.get(entries).json() == []
            assert owner.get(owner_route).json()[0]["unconfirmed"][0]["id"] == pending[0]["id"]
            program.post(f"{path}/result", json={"status": "retry"}).raise_for_status()
            for _ in range(2):
                program.post(f"{path}/result", json={"status": "arrived", "message_ids": ["remote-reply", "remote-photo"]}).raise_for_status()
            assert program.get(f"{path}/files/f1").status_code == 403
            answers = {"id": "follow-up", "topic": "talk", "answers": "remote-photo", "written_at": time(), "manifest": {"text": "fixture follow-up"}}
            brought = program.post("/channel/letters", files={"metadata": (None, json.dumps(answers))}).raise_for_status().json()
            actual = owner.get(f"{LETTERS}/{brought['letter_id']}", headers=guardian).raise_for_status().json()
            assert actual["envelope"]["reply_to"] == "guardian-reply"
        owner.post("/stop").raise_for_status()
        stdout2, stderr2 = second.communicate(timeout=10)
        assert second.returncode == 0
        assert not (folder / "address.json").exists()

    audit = (folder / "service.log").read_text(encoding="utf-8")
    assert "Program connected" in audit
    assert "Program key issued" in audit
    assert "Channel topics saved" in audit
    assert "Program call refused (401)" in audit
    visible = stdout + stdout2 + stderr + stderr2 + audit
    if any(value in visible for value in (key, new_key, call_id, "fixture private", "fixture-name.ogg", "program-question")):
        raise AssertionError("private Post data appeared in service output")
