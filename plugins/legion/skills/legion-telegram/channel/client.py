from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any

import httpx

from .transport import BotTransport, KeyRefusedError
from .upload import Upload

MB = 1024**2
FILE_TOO_BIG = "This file is too big. Telegram gives a bot files up to 20 MB."
type Wait = Callable[[float], Awaitable[None]]


class ChannelError(Exception):
    pass


class FileUnavailableError(Exception):
    pass


class OfflineError(Exception):
    pass


class UnknownResultError(Exception):
    pass


class RejectedError(Exception):
    pass


class FormattingError(RejectedError):
    pass


class UnchangedError(RejectedError):
    pass


def check(code: int, description: str) -> None:
    if code in {401, 404}:
        raise KeyRefusedError
    if code == 409:
        raise ChannelError("Another program already reads this bot. Stop it there first.")
    if code >= 500:
        raise UnknownResultError
    if code == 400 and "can't parse entities" in description.lower():
        raise FormattingError
    if "TOPIC_NOT_MODIFIED" in description:
        raise UnchangedError
    raise RejectedError


class Client:
    def __init__(self, key: str, transport: httpx.AsyncBaseTransport | None, wait: Wait) -> None:
        self.http = httpx.AsyncClient(base_url="https://api.telegram.org/bot/", transport=BotTransport(key, transport), timeout=httpx.Timeout(45, connect=10), trust_env=False)
        self.wait = wait

    async def call(self, method: str, fields: dict, upload: Upload | None = None, *, once: bool = False) -> Any:
        while True:
            try:
                response = await self.http.post(method, json=fields) if upload is None else await upload.send(self.http, method, fields)
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ProxyError):
                raise OfflineError from None
            except Exception:
                raise UnknownResultError from None
            if response.status_code in {401, 404, 409} or response.status_code >= 500:
                check(response.status_code, "")
            try:
                data = response.json()
                if response.is_success and data["ok"]:
                    return data["result"]
                code = data.get("error_code", response.status_code)
                delay = data.get("parameters", {}).get("retry_after")
                if code == 429 and not once and delay is not None:
                    await self.wait(delay)
                    continue
                check(code, data.get("description", ""))
            except (KeyError, TypeError, ValueError, AttributeError):
                if response.is_client_error:
                    check(response.status_code, "")
                raise UnknownResultError from None

    async def updates(self, offset: int, *, poll_seconds: int = 30) -> list[dict]:
        return await self.call("getUpdates", {"offset": offset, "timeout": poll_seconds, "allowed_updates": ["message", "edited_message", "message_reaction"]})

    async def download(self, file_id: str, block_bytes: int) -> AsyncGenerator[bytes]:
        try:
            info = await self.call("getFile", {"file_id": file_id})
            if info.get("file_size", 0) > 20 * MB:
                raise FileUnavailableError(FILE_TOO_BIG)
            async with self.http.stream("GET", "https://api.telegram.org/file/bot/" + info["file_path"]) as response:
                if response.status_code == 404:
                    raise FileUnavailableError
                if not response.is_success:
                    check(response.status_code, "")
                size = 0
                async for chunk in response.aiter_bytes(block_bytes):
                    size += len(chunk)
                    if size > 20 * MB:
                        raise FileUnavailableError(FILE_TOO_BIG)
                    yield chunk
        except RejectedError:
            raise FileUnavailableError from None
        except (ChannelError, KeyRefusedError, FileUnavailableError):
            raise
        except Exception:
            raise UnknownResultError from None
