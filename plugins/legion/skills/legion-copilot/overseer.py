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
        chat = [f"--resume={thread}"]
    else:
        thread = str(uuid4())
        chat = [f"--session-id={thread}"]
    name = [f"--name={request['name']}"] if saved is None else []
    args = [*chat, *name, *request["arguments"], *channel["arguments"], "--experimental", "-i", *separator, request["prompt"]]
    return {"args": args, "thread": thread}


if __name__ == "__main__":
    try:
        print(json.dumps(start(json.load(sys.stdin))))
    except ValueError as error:
        sys.exit(str(error))
