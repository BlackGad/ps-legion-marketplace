import hashlib
import json
import os
import sys
from pathlib import Path

folder = Path(__file__).parent
payload = b"file through a path"


def send(frame):
    print(json.dumps(frame), flush=True)


def call(name, data, paths=()):
    send({"id": 1, "call": name, "data": data, "paths": paths})
    return json.loads(sys.stdin.readline())["result"]


for line in sys.stdin:
    frame = json.loads(line)
    data = frame["data"]
    if frame["call"] == "pair":
        key = call("ask", {"label": "Lantern key", "help_text": "Paste the key", "secret_name": "api"})
        assert all(key not in value for value in [*sys.argv, *os.environ.values()])
        code = call("code", {"instructions": "Send this code"})
        call("wait", {"text": "Waiting for the code"})
        result = {"account": "light", "address": "@lamp", "writer": "one", "person": "Alex", "place": "home", "code": code}
    elif frame["call"] == "open":
        key = data["secrets"]["api"]
        assert all(key not in value for value in [*sys.argv, *os.environ.values()])
        downloads = Path(data["folder"]) / "downloads"
        downloads.mkdir(exist_ok=True)
        count = folder / "opened"
        count.write_text(str(int(count.read_text()) + 1 if count.exists() else 1))
        result = None
    elif frame["call"] == "entry" and data["kind"] == "message":
        if (folder / "crash").exists():
            print('{"id":', end="", flush=True)
            sys.exit(1)
        part = data["files"][0]
        [item] = frame["paths"]
        assert item["id"] == part["id"]
        with Path(item["path"]).open("rb") as file:
            assert file.read() == payload
        path = downloads / "reply"
        path.write_bytes(payload)
        message = {
            "id": "reply",
            "writer": "one",
            "place": "home",
            "written_at": 1,
            "manifest": {"text": "reply", "parts": [{"part_id": "f", "display_name": "reply", "size": len(payload), "digest": hashlib.sha256(payload).hexdigest()}]},
        }
        assert call("letter", message, [{"id": "f", "path": str(path)}])["status"] == "accepted"
        path.unlink()
        result = {"status": "arrived", "message_ids": ["one"]}
    else:
        result = {"status": "done"}
    send({"id": frame["id"], "result": result})

(folder / "stopped").touch()
