import json
import re
import sys
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ValidationError


class OverseerOptions(BaseModel):
    pass


UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


def can_resume(profile: Path, thread: str) -> bool:
    if not re.fullmatch(UUID, thread, re.IGNORECASE):
        return False
    directory = profile / "session-state"
    session = directory / thread
    with suppress(OSError):
        return session.is_dir() and not any(path.is_symlink() or path.is_junction() for path in (directory, session))
    return False


def read_request() -> dict:
    try:
        request = json.load(sys.stdin)
    except ValueError:
        sys.exit("request is not valid JSON")
    if not isinstance(request, dict) or request.get("call") != "start":
        sys.exit("expected a start call")
    return request


def start(request: dict, options: OverseerOptions) -> dict:  # noqa: ARG001 - This tool has no overseer options yet.
    saved = request["thread"]
    channel = request["channel"]
    separator = [channel["separator"]] if channel["separator"] else []
    if saved and can_resume(Path(request["profile"]), saved):
        thread = saved
        chat = [f"--resume={thread}"]
    else:
        thread = str(uuid4())
        chat = [f"--session-id={thread}", f"--name={request['name']}"]
    args = [*chat, *request["arguments"], *channel["arguments"], "--experimental", "-i", *separator, request["prompt"]]
    return {"args": args, "thread": thread}


if __name__ == "__main__":
    request = read_request()
    try:
        options = OverseerOptions.model_validate(request.get("options"))
    except ValidationError:
        sys.exit("invalid overseer options")
    print(json.dumps(start(request, options)))
