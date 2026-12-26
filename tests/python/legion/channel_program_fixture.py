import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import cast

import pytest
from legion.host._channel_pipe import ChannelPipe, Handler


class MemoryWriter:
    def __init__(self, reader: asyncio.StreamReader) -> None:
        self.reader = reader
        self.transport = self

    def write(self, data: bytes) -> None:
        self.reader.feed_data(data)

    async def drain(self) -> None:
        pass

    def abort(self) -> None:
        self.reader.feed_eof()


class MemoryProcess:
    def __init__(self, program: Callable[[asyncio.StreamReader, Callable[[bytes], None]], Awaitable[None]]) -> None:
        self.source = asyncio.StreamReader()
        self.stdin = MemoryWriter(self.source)
        self.stdout = asyncio.StreamReader()

        async def run() -> None:
            try:
                await program(self.source, self.stdout.feed_data)
            finally:
                self.stdout.feed_eof()

        self.task = asyncio.create_task(run())

    async def wait(self) -> None:
        await asyncio.gather(asyncio.shield(self.task), return_exceptions=True)

    def kill(self) -> None:
        self.task.cancel()


def memory_program(monkeypatch: pytest.MonkeyPatch, program: Callable[[asyncio.StreamReader, Callable[[bytes], None]], Awaitable[None]]) -> None:
    async def start(_folder: Path, handle: Handler, **_options: str) -> ChannelPipe:
        return ChannelPipe(cast(asyncio.subprocess.Process, MemoryProcess(program)), handle)

    monkeypatch.setattr(ChannelPipe, "start", start)


class MemoryProgram:
    def __init__(self, source: asyncio.StreamReader, write: Callable[[bytes], None]) -> None:
        self.source = source
        self.write = write
        self.number = 0
        self.pending: dict[int, asyncio.Future[dict]] = {}
        self.tasks: set[asyncio.Task[None]] = set()

    def send(self, frame: dict) -> None:
        self.write(json.dumps(frame).encode() + b"\n")

    async def call(self, name: str, data: dict | None = None, paths: list[dict] | None = None) -> object:
        self.number += 1
        number = self.number
        future = self.pending[number] = asyncio.get_running_loop().create_future()
        self.send({"id": number, "call": name, "data": data, "paths": paths or []})
        result = await future
        return result

    def start(self, operation: Awaitable[None]) -> None:
        async def run() -> None:
            await operation

        task = asyncio.create_task(run())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def run(self) -> None:
        try:
            while line := await self.source.readline():
                frame = json.loads(line)
                if "call" in frame:
                    self.start(self.answer(frame))
                else:
                    self.pending.pop(frame["id"]).set_result(frame)
        finally:
            for task in self.tasks:
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)
            await self.close()

    async def answer(self, frame: dict) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        pass
