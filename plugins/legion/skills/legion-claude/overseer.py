import json
import re
import sys
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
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


def wake(request: dict) -> dict:
    launch = request["launch"]
    if not re.fullmatch(r"[0-9a-f]{32}", launch):
        return {"woken": False}
    path = Path(request["profile"]) / f".legion-wake-{launch}"
    with suppress(OSError):
        if path.is_file() and not path.is_symlink():
            with path.open("r+b") as signal:
                # Keep the watched file in place. The hook takes the payload by rename,
                # so even overlapping FileChanged callbacks can take it only once.
                with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
                    staged = Path(temporary.name)
                try:
                    staged.write_text(json.dumps({"thread": request["thread"], "message": request["message"]}), encoding="ascii")
                    staged.replace(path.with_suffix(".pending"))
                    signal.write(b"1")
                finally:
                    staged.unlink(missing_ok=True)
            return {"woken": True}
    return {"woken": False}


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        print(json.dumps(wake(request) if request.get("call") == "wake" else start(request)))
    except ValueError as error:
        sys.exit(str(error))
