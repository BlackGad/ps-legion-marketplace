import asyncio
from collections.abc import Mapping
from pathlib import Path

import httpx
from legion.services.post import OutsideMessage, OutsideReceipt, Result
from legion.services.post.skill import (
    Delivery,
    Identity,
    Incoming,
    Refusal,
    Steps,
)

from .client import Client, Wait
from .pairing import pair
from .reader import Reader
from .sender import Sender
from .state import Storage


BOT_FIELD = "bot_token"


class Part:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None, wait: Wait = asyncio.sleep) -> None:
        self.transport = transport
        self.wait = wait
        self.client: Client | None = None

    async def pair(self, steps: Steps) -> Identity:
        key = await steps.ask("Bot token", "Make a bot with @BotFather in Telegram and paste its token here.", secret_name=BOT_FIELD)
        self.client = Client(key, self.transport, self.wait)
        return await pair(self.client, steps)

    async def open(self, secrets: Mapping[str, str], place: str, folder: Path) -> None:
        self.client = Client(secrets[BOT_FIELD], self.transport, self.wait)
        storage = Storage(folder, int(place))
        self.reader = Reader(self.client, storage)
        self.sender = Sender(self.client, storage)

    async def read(self) -> Incoming | Refusal | None:
        return await self.reader.read()

    async def acknowledge(self, message: OutsideMessage | Refusal, receipt: OutsideReceipt) -> None:
        await self.reader.acknowledge(receipt)

    async def send(self, delivery: Delivery) -> Result:
        return await self.sender.send(delivery)

    async def close(self) -> None:
        if self.client:
            await self.client.http.aclose()
