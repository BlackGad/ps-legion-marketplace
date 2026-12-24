from pydantic import BaseModel, ValidationError
from starlette.requests import ClientDisconnect, Request

from legion.services.post import PostError
from legion.services.post._manifest import METADATA_LIMIT


async def read_metadata(request: Request) -> bytearray:
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > METADATA_LIMIT:
                raise PostError("Post metadata exceeds 64 MiB")
            body.extend(chunk)
    except ClientDisconnect:
        raise PostError("Incomplete Post metadata") from None
    return body


async def read_post_data[T: BaseModel](request: Request, model: type[T]) -> T:
    body = await read_metadata(request)
    try:
        return model.model_validate_json(body, by_alias=True, by_name=False)
    except ValidationError:
        raise PostError("Send valid Post data") from None
