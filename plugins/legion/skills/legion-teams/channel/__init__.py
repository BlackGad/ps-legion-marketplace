import asyncio
import json
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path

from .client import Client, detail
from .pairing import credentials, pair
from .sender import Sender
from .state import Storage


class TeamsProgram:
    def __init__(self, readline: Callable[[], Awaitable[bytes]], write: Callable[[bytes], None]) -> None:
        self.readline = readline
        self.write = write
        self.client: Client | None = None
        self.tasks: set[asyncio.Task[None]] = set()
        self.pending: dict[int, asyncio.Future[dict]] = {}
        self.number = 0

    def send(self, frame: dict) -> None:
        self.write(json.dumps(frame).encode() + b"\n")

    def start(self, work: Coroutine[None, None, None]) -> None:
        task = asyncio.create_task(work)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def run(self) -> None:
        try:
            while line := await self.readline():
                frame = json.loads(line)
                if "call" in frame:
                    self.start(self.answer(frame))
                else:
                    self.pending[frame["id"]].set_result(frame)
        finally:
            for task in self.tasks:
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)
            if self.client:
                await self.client.close()

    async def call(self, name: str, data: dict) -> str:
        self.number += 1
        number = self.number
        future = self.pending[number] = asyncio.get_running_loop().create_future()
        try:
            self.send({"id": number, "call": name, "data": data})
            return (await future)["result"]
        finally:
            self.pending.pop(number)

    async def answer(self, frame: dict) -> None:
        reply = {"id": frame["id"]}
        name, data = frame["call"], frame["data"]
        try:
            if name == "entry":
                reply["result"] = await self.sender.send(data)
            else:
                keys = await credentials(self.call, data)
                self.client = Client(keys)
                async with asyncio.timeout(50):
                    if name == "open":
                        storage = Storage(Path(data["folder"]), data["place"])
                        general = await self.client.check_team(data["place"], data["writer"])
                        self.sender = Sender(self.client, storage, general)
                    await self.client.connect()
                if name == "pair":
                    reply["result"] = await pair(self.client, self.call)
                else:
                    reply["result"] = None
                    self.start(self.watch(self.client))
        except Exception as error:
            reply["error"] = detail(error)
        self.send(reply)

    async def watch(self, client: Client) -> None:
        await client.lost.wait()
        await self.call("problem", detail(client.error))
