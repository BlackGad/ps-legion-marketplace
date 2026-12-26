import json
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


def start(request: dict) -> dict:
    if request.get("call") != "start":
        raise ValueError("expected a start call")
    try:
        OverseerOptions.model_validate(request.get("options"))
    except ValidationError:
        raise ValueError("invalid overseer options") from None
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


if __name__ == "__main__":
    try:
        print(json.dumps(start(json.load(sys.stdin))))
    except ValueError as error:
        sys.exit(str(error))
