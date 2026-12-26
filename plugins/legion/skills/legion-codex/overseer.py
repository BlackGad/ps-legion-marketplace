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
    thread = saved if saved and can_resume(Path(request["profile"]), saved) else None
    chat = ["resume", thread] if thread else []
    args = [*chat, *request["arguments"], *channel["arguments"], *separator, request["prompt"]]
    return {"args": args, "thread": thread}


def wake(request: dict) -> dict:
    return {"args": ["queue", "--thread", request["thread"], "--message", request["message"]]}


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
