import asyncio
from collections.abc import Coroutine
from contextlib import suppress
from typing import Any

from legion.services.post._safe import SafeLockedError, SafeMissingError
from legion.services.post.skill import ChannelPart, KeyRefusedError

NO_SAFE = "This channel needs a safe. This computer has no safe that Legion can use."
LOCKED = "Waiting for the safe"
REFUSED = "The key was refused. Change the key."
FAILED = "The channel could not connect. Try again."


def problem(error: Exception) -> str:
    # Never include provider diagnostics. Even a request address can contain the key.
    if isinstance(error, SafeMissingError):
        return NO_SAFE
    if isinstance(error, SafeLockedError):
        return LOCKED
    if isinstance(error, KeyRefusedError):
        return REFUSED
    return FAILED


def consume(task: asyncio.Task[Any]) -> None:
    if not task.cancelled():
        task.exception()


async def call_part[T](operation: Coroutine[Any, Any, T], seconds: float | None = None) -> T:
    task = asyncio.create_task(operation)
    try:
        done, _ = await asyncio.wait([task], timeout=seconds)
        if not done:
            raise TimeoutError
        if task.cancelled():
            raise ConnectionError
        return task.result()
    finally:
        if not task.done():
            task.cancel()
        task.add_done_callback(consume)


async def close_part(part: ChannelPart) -> None:
    # Cleanup must not replace a key refusal or undo cancellation.
    with suppress(Exception):
        await call_part(part.close(), 2)
