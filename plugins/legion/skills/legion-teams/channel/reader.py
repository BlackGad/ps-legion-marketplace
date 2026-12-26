import asyncio
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress

import httpx

from .message import Message, historical, live
from .sender import MESSAGE_ID, Sender


class Reader:
    def __init__(self, sender: Sender, writer: str, call: Callable[[str, dict], Awaitable[dict]]) -> None:
        self.sender = sender
        self.client = sender.client
        self.state = sender.state
        self.writer = writer
        self.call = call
        self.first = not self.state.since
        if self.first:
            self.state.since = dict.fromkeys([sender.general, *self.state.topics.values()], time.time())
            sender.storage.save()

    async def run(self) -> None:
        client = self.client
        pending = None
        try:
            if not self.first:
                await self.catch_up()
            while not client.lost.is_set():
                pending = await client.incoming.get()
                while client.renewed:
                    # The three regional sockets usually renew together.
                    await asyncio.sleep(0.25)
                    client.renewed = False
                    await client.members(self.sender.general, self.writer)
                    await self.catch_up()
                if pending:
                    data, done = pending
                    if message := live(data, client.keys, self.state.team, self.sender.general):
                        await self.bring(message)
                    done.set_result(200)
                    pending = None
        except Exception as error:
            client.fail(error)
        finally:
            if pending:
                pending[1].set_result(503)
            while not client.incoming.empty():
                if waiting := client.incoming.get_nowait():
                    waiting[1].set_result(503)

    async def catch_up(self) -> None:
        since = self.state.since
        # Only completed history reads advance the cursor. A newer live post cannot hide a gap.
        start = time.time()
        messages = []
        checked = {}
        for channel, before in since.copy().items():
            try:
                items = await self.client.graph.history(self.state.team, channel, before)
            except httpx.HTTPStatusError as error:
                if error.response.status_code == 404 and channel != self.sender.general:
                    continue
                raise
            checked[channel] = before
            for item in items:
                if message := historical(channel, item, self.client.keys):
                    messages.append(message)
        for message in sorted(messages, key=lambda m: m.written):
            await self.bring(message)
        for channel, before in checked.items():
            if since.get(channel) == before:
                since[channel] = start
        self.sender.storage.save()

    async def bring(self, message: Message) -> None:
        channel, root = message.channel, message.root
        key = f"{channel}/{message.id}"
        if message.edit:
            key += "/edit"
        if key in self.state.brought or not MESSAGE_ID.fullmatch(message.id) or not MESSAGE_ID.fullmatch(root):
            return
        data = {"id": message.id, "writer": message.writer, "place": self.state.team, "written_at": message.written, "manifest": {"text": ""}}
        topic = next((name for name, value in self.state.topics.items() if value == channel), None)
        answer = None
        if message.writer != self.writer:
            await self.call("letter", data)
        elif channel != self.sender.general and topic is None:
            answer = "Nobody reads this topic."
        elif message.edit:
            answer = "Send it as a new message."
        elif message.attachment:
            answer = "Send plain text without attachments."
        elif message.text:
            self.state.remember(channel, message.id, root)
            if topic:
                data["topic"] = topic
            if answers := self.state.last.get(f"{channel}/{root}"):
                data["answers"] = answers
            if message.forwarded:
                data["forwarded"] = True
            data["manifest"] = {"text": message.text}
            receipt = await self.call("letter", data)
            answer = receipt.get("answer")
        self.state.brought[key] = True
        if len(self.state.brought) > 4096:
            del self.state.brought[next(iter(self.state.brought))]
        self.sender.storage.save()
        if answer:
            with suppress(Exception):
                await self.sender.message(channel, root, answer, [], remember=False)
