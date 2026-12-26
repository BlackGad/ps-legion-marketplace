import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path

from legion.core._run import hidden_creation_flags
from legion.services.installation._skill_environment import BASE_PYTHON
from legion.services.post.channels import ChannelError, KeyRefusedError
from legion.services.post.letters import PostError

type Handler = Callable[[str, object, object], Awaitable[object]]

MAX_UNANSWERED_CALLS = 64


def reported_error(data: dict) -> Exception:
    code, detail = data["code"], data["detail"]
    if not isinstance(detail, str):
        raise TypeError
    if code == "key":
        return KeyRefusedError()
    if code == "channel":
        return ChannelError(detail)
    return ConnectionError()


class ChannelPipe:
    def __init__(self, process: asyncio.subprocess.Process, handle: Handler) -> None:
        assert process.stdout is not None
        assert process.stdin is not None
        self.process = process
        self.input = process.stdin
        self.output = process.stdout
        self.handle = handle
        self.number = 0
        self.pending: dict[int, asyncio.Future[object]] = {}
        self.calls: set[asyncio.Task[None]] = set()
        self.reading = asyncio.create_task(self.read())

    @classmethod
    async def start(cls, folder: Path, handle: Handler, *, python: str = sys.executable) -> "ChannelPipe":
        env = {name: os.environ[name] for name in os.environ if name.casefold() in {"systemroot", "https_proxy", "all_proxy", "no_proxy"}}
        if sys.platform == "win32" and (python != sys.executable or sys.prefix != sys.base_prefix):
            # Start the real interpreter directly, preserving its virtual environment.
            env["__PYVENV_LAUNCHER__"] = python
            python = BASE_PYTHON
        process = await asyncio.create_subprocess_exec(
            python,
            "-I",
            "-X",
            "utf8",
            str(folder),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            creationflags=hidden_creation_flags(),
        )
        return cls(process, handle)

    async def write(self, frame: dict) -> None:
        self.input.write(json.dumps(frame, ensure_ascii=True).encode("ascii") + b"\n")
        await self.input.drain()

    async def call(self, name: str, data: object = None, *, paths: list[dict[str, str]] | None = None, seconds: float | None = None) -> object:
        if self.reading.done():
            raise ConnectionError
        self.number += 1
        number = self.number
        reply = self.pending[number] = asyncio.get_running_loop().create_future()
        frame = {"id": number, "call": name, "data": data}
        if paths:
            frame["paths"] = paths
        try:
            async with asyncio.timeout(seconds):
                await self.write(frame)
                return await reply
        finally:
            self.pending.pop(number, None)
            # A failed read can complete the reply while the write is still draining.
            if reply.done() and not reply.cancelled():
                reply.exception()

    async def read(self) -> None:
        try:
            chunks: list[bytes] = []
            while True:
                try:
                    chunks.append(await self.output.readuntil(b"\n"))
                except asyncio.LimitOverrunError as error:
                    chunks.append(await self.output.readexactly(error.consumed))
                    continue
                frame = json.loads(b"".join(chunks))
                chunks.clear()
                number = frame["id"]
                if type(number) is not int:
                    raise ValueError
                if isinstance(frame.get("call"), str):
                    if len(self.calls) >= MAX_UNANSWERED_CALLS:
                        raise ValueError
                    task = asyncio.create_task(self.answer(frame))
                    self.calls.add(task)
                    task.add_done_callback(self.calls.discard)
                elif (reply := self.pending.get(number)) is not None and not reply.done():
                    if "error" in frame:
                        reply.set_exception(reported_error(frame["error"]))
                    else:
                        reply.set_result(frame["result"])
                elif "result" not in frame and "error" not in frame:
                    raise ValueError
        except (ValueError, TypeError, KeyError, OSError, EOFError):
            pass
        finally:
            for reply in self.pending.values():
                if not reply.done():
                    reply.set_exception(ConnectionError())

    async def answer(self, frame: dict) -> None:
        number = frame["id"]
        try:
            result = await self.handle(frame["call"], frame.get("data"), frame.get("paths", []))
            reply = {"id": number, "result": result}
        except PostError as error:
            reply = {"id": number, "error": {"code": error.code, "detail": ""}}
        except Exception:
            reply = {"id": number, "error": {"code": "connection", "detail": ""}}
        with suppress(OSError):
            async with asyncio.timeout(10):
                await self.write(reply)

    async def discard(self) -> None:
        while await self.output.read(65536):
            pass

    async def close(self) -> None:
        # Stop buffered writes even if the child stopped reading its input.
        self.input.transport.abort()
        self.reading.cancel()
        calls = list(self.calls)
        for task in calls:
            task.cancel()
        await asyncio.gather(self.reading, return_exceptions=True)
        # Keep the OS pipe draining even after an invalid frame, so wait can reap the child.
        drain = asyncio.create_task(self.discard())
        try:
            async with asyncio.timeout(5):
                await self.process.wait()
        except TimeoutError:
            with suppress(ProcessLookupError):
                self.process.kill()
            await self.process.wait()
        finally:
            drain.cancel()
            await asyncio.gather(drain, *calls, return_exceptions=True)
