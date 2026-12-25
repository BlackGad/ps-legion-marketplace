import json
import math
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, TypeAdapter
from starlette.requests import ClientDisconnect, Request

from legion.services.post.letters import METADATA_LIMIT, PostError


async def read_json[T](request: Request, decode: Callable[[bytearray], T], message: str) -> T:
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > METADATA_LIMIT:
                raise PostError("Post metadata exceeds 64 MiB")
            body.extend(chunk)
    except ClientDisconnect:
        raise PostError("Incomplete Post metadata") from None
    try:
        return decode(body)
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise PostError(message) from None


async def read_post_data[T: BaseModel](request: Request, model: type[T], message: str = "Send valid Post data") -> T:
    return await read_json(request, lambda body: model.model_validate_json(body, by_alias=True, by_name=False), message)


async def read_place(request: Request) -> Path | None:
    return await read_json(request, TypeAdapter(Path | None).validate_json, "Post needs a repository path or null")


def summary_place(body: bytearray) -> Path | None:
    value = json.loads(body)
    return Path(value) if value is not None else None


def taken_time(body: bytearray) -> float:
    data = json.loads(body)
    if isinstance(data, dict) and data.keys() == {"taken_at"}:
        at = data["taken_at"]
        if type(at) in (int, float) and math.isfinite(at):
            return at
    raise ValueError


def finish_note(body: bytearray) -> str | None:
    data = json.loads(body) if body else {}
    if isinstance(data, dict) and not (data.keys() - {"note"}):
        note = data.get("note")
        if note is None:
            return None
        if isinstance(note, str):
            note.encode("utf-8")
            return note
    raise ValueError
