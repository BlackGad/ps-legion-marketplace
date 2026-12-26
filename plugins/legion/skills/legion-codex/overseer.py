import json
import re
import sys
from contextlib import suppress
from pathlib import Path

from pydantic import BaseModel, ValidationError


class OverseerOptions(BaseModel):
    pass


UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


def can_resume(profile: Path, thread: str) -> bool:
    if not re.fullmatch(UUID, thread, re.IGNORECASE):
        return False
    # Reverted threads can have a separate rollout ID. Cold transcripts can be compressed.
    suffix = re.compile(rf"-{thread}(?:_{UUID})?\.jsonl(?:\.zst)?$", re.IGNORECASE)
    with suppress(OSError):
        for directory in (profile / "sessions", profile / "archived_sessions"):
            if any(suffix.search(path.name) and path.is_file() and not path.is_symlink() for path in directory.rglob(f"rollout-*-{thread.lower()}*", case_sensitive=False)):
                return True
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
    thread = saved if saved and can_resume(Path(request["profile"]), saved) else None
    chat = ["resume", thread] if thread else []
    args = [*chat, *request["arguments"], *channel["arguments"], *separator, request["prompt"]]
    return {"args": args, "thread": thread}


def wake(request: dict) -> dict:
    return {"args": ["queue", "--thread", request["thread"], "--message", request["message"]]}


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        print(json.dumps(wake(request) if request.get("call") == "wake" else start(request)))
    except ValueError as error:
        sys.exit(str(error))
