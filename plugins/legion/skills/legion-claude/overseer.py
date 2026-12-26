import json
import re
import sys
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ValidationError


class OverseerOptions(BaseModel):
    pass


def can_resume(profile: Path, thread: str) -> bool:
    if thread.startswith("-") or any(char in thread for char in "/\\:"):
        return False
    projects = profile / "projects"
    with suppress(OSError):
        return projects.is_dir() and any((project / f"{thread}.jsonl").is_file() for project in projects.iterdir())
    return False


def read_request() -> dict:
    try:
        request = json.load(sys.stdin)
    except ValueError:
        sys.exit("request is not valid JSON")
    if not isinstance(request, dict) or request.get("call") not in ("start", "wake"):
        sys.exit("expected a start or wake call")
    return request


def start(request: dict, options: OverseerOptions) -> dict:  # noqa: ARG001 - This tool has no overseer options yet.
    saved = request["thread"]
    channel = request["channel"]
    separator = [channel["separator"]] if channel["separator"] else []
    if saved and can_resume(Path(request["profile"]), saved):
        thread = saved
        chat = ["--resume", thread]
    else:
        thread = str(uuid4())
        chat = ["--session-id", thread]
    name = ["--name", request["name"]]
    args = [*chat, *name, *request["arguments"], *channel["arguments"], *separator, request["prompt"]]
    return {"args": args, "thread": thread}


def wake(request: dict) -> dict:
    launch = request["launch"]
    if not re.fullmatch(r"[0-9a-f]{32}", launch):
        return {"woken": False}
    path = Path(request["profile"]) / f".legion-wake-{launch}"
    with suppress(OSError):
        if path.is_file() and not path.is_symlink():
            with path.open("r+b") as signal:
                pending = path.with_suffix(".pending")
                if pending.is_symlink():
                    return {"woken": False}
                pending.write_text(json.dumps({"thread": request["thread"], "message": request["message"]}), encoding="ascii")
                signal.write(b"1")
            return {"woken": True}
    return {"woken": False}


if __name__ == "__main__":
    request = read_request()
    if request["call"] == "wake":
        reply = wake(request)
    else:
        try:
            options = OverseerOptions.model_validate(request.get("options"))
        except ValidationError:
            sys.exit("invalid overseer options")
        reply = start(request, options)
    print(json.dumps(reply))
