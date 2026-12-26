import asyncio
import json
import shutil
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path

import httpx

from .client import ChannelError, Client, KeyRefusedError, Wait
from .pairing import pair
from .reader import Reader
from .sender import Sender
from .state import Storage

BOT_FIELD = "bot_token"


def error_detail(error: Exception) -> dict:
    if isinstance(error, KeyRefusedError):
        return {"code": "key", "detail": ""}
    if isinstance(error, ChannelError):
        return {"code": "channel", "detail": str(error)}
    return {"code": "connection", "detail": ""}


class TelegramProgram:
    def __init__(self, readline: Callable[[], Awaitable[bytes]], write: Callable[[bytes], None], transport: httpx.AsyncBaseTransport | None = None, wait: Wait = asyncio.sleep) -> None:
        self.readline = readline
        self.write = write
        self.transport = transport
        self.wait = wait
        self.client: Client | None = None
        self.pending: dict[int, asyncio.Future[dict]] = {}
        self.tasks: set[asyncio.Task[None]] = set()
        self.number = 0

    def send(self, frame: dict) -> None:
        self.write(json.dumps(frame, ensure_ascii=True).encode("ascii") + b"\n")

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
                await self.client.http.aclose()

    async def call(self, name: str, data: dict, paths: list[dict] | None = None) -> object:
        self.number += 1
        number = self.number
        future = self.pending[number] = asyncio.get_running_loop().create_future()
        frame = {"id": number, "call": name, "data": data}
        if paths:
            frame["paths"] = paths
        try:
            self.send(frame)
            answer = await future
            if "error" in answer:
                raise ChannelError(answer["error"]["code"])
            return answer["result"]
        finally:
            self.pending.pop(number, None)

    async def answer(self, frame: dict) -> None:
        name, data = frame["call"], frame["data"]
        reply = {"id": frame["id"]}
        updates = None
        try:
            if name == "pair":
                key = await self.call("ask", {"label": "Bot token", "help_text": "Make a bot with @BotFather in Telegram and paste its token here.", "secret_name": BOT_FIELD})
                assert isinstance(key, str)
                self.client = Client(key, self.transport, self.wait)
                reply["result"] = await pair(self.client, self.call)
            elif name == "open":
                updates = await self.open(data)
                reply["result"] = None
            elif name == "entry":
                paths = {item["id"]: Path(item["path"]) for item in frame.get("paths", [])}
                reply["result"] = await self.sender.send(data, paths)
            else:
                raise ValueError
        except Exception as error:
            reply["error"] = error_detail(error)
        self.send(reply)
        if updates is not None:
            self.start(self.read(updates))

    async def open(self, data: dict) -> list[dict]:
        key = data["secrets"].get(BOT_FIELD)
        if not key:
            raise KeyRefusedError
        self.client = Client(key, self.transport, self.wait)
        folder = Path(data["folder"])
        storage = Storage(folder, int(data["place"]))
        downloads = folder / "downloads"
        if downloads.exists():
            shutil.rmtree(downloads)
        downloads.mkdir()
        self.reader = Reader(self.client, storage, data["writer"], downloads)
        self.sender = Sender(self.client, storage)
        return await self.client.updates(storage.state.offset, poll_seconds=0)

    async def letter(self, data: dict, paths: list[dict]) -> object:
        while True:
            try:
                return await self.call("letter", data, paths)
            except ChannelError as error:
                if str(error) != "rate":
                    raise RuntimeError from None
                await asyncio.sleep(1)

    async def read(self, updates: list[dict]) -> None:
        try:
            await self.reader.read(self.letter, updates)
        except Exception as error:
            await self.call("problem", error_detail(error))
