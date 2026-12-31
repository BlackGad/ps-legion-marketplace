from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field, TypeAdapter
from starlette.requests import ClientDisconnect, Request

from legion.services.post.letters import METADATA_LIMIT, PostData, PostError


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


async def read_post_data[T: BaseModel](request: Request, model: type[T], message: str = "Send valid Post data", *, empty_object: bool = False) -> T:
    return await read_json(request, lambda body: model.model_validate_json(b"{}" if empty_object and not body else body, by_alias=True, by_name=False), message)


async def read_place(request: Request) -> Path | None:
    return await read_json(request, TypeAdapter(Path | None).validate_json, "Post needs a repository path or null")


class PutBack(PostData):
    taken_at: float = Field(strict=True, allow_inf_nan=False)


class Finish(PostData):
    note: str | None = None
