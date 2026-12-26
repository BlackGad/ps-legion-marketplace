import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress

import httpx

from .client import status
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
            self.state.start(sender.general, self.client.primary_time)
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
                    try:
                        message = live(data, client.keys, self.state.team, self.sender.general)
                    except Exception:
                        message = None
                    if message:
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
        messages = []
        checked = {}
        for channel, before in since.copy().items():
            start = self.state.started.setdefault(channel, before)
            try:
                items, now = await self.client.graph.history(self.state.team, channel, max(start, before - 600))
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as error:
                if channel == self.sender.general or status(error) == 401:
                    raise
                continue
            checked[channel] = before, now
            for item in items:
                with suppress(Exception):
                    if message := historical(channel, item, self.client.keys):
                        messages.append(message)
        for message in sorted(messages, key=lambda m: m.written):
            if since.get(message.channel) == checked[message.channel][0]:
                await self.bring(message)
        for channel, (before, now) in checked.items():
            if since.get(channel) == before:
                since[channel] = now
        self.sender.storage.save()

    async def bring(self, message: Message) -> None:
        channel, root = message.channel, message.root
        key = f"{channel}/{message.id}"
        if message.edit:
            key += "/edit"
        previous = self.state.brought.get(key)
        if previous or not all(isinstance(value, str) and MESSAGE_ID.fullmatch(value) for value in (message.id, root)):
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
        elif message.attachment or not message.text.strip():
            answer = "Send plain text without attachments."
        else:
            self.state.remember(channel, message.id, root)
            if topic:
                data["topic"] = topic
            if answers := self.state.last.get(f"{channel}/{root}"):
                data["answers"] = answers
            if message.forwarded:
                data["forwarded"] = True
            data["manifest"] = {"text": message.text}
            self.state.brought[key] = False
            self.sender.storage.save()
            receipt = await self.call("letter", data)
            if receipt.get("status") == "changed":
                self.state.last.pop(f"{channel}/{root}", None)
            if previous is not False or receipt.get("status") != "dropped":
                answer = receipt.get("answer")
        self.state.brought[key] = True
        if len(self.state.brought) > 4096:
            del self.state.brought[next(iter(self.state.brought))]
        self.sender.storage.save()
        if answer:
            with suppress(Exception):
                await self.sender.message(channel, root, answer, [], remember=False)
