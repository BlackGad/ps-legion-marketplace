import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from contextlib import suppress

import httpx

from .client import status
from .message import Message, historical, live, paired_team
from .sender import MESSAGE_ID, Sender

PLAIN_TEXT = "Send plain text without attachments."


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
                    joined = False
                    try:
                        source = data.get("channelData") or {}
                        if data.get("type") == "conversationUpdate" and source.get("eventType") == "teamMemberAdded":
                            joined = paired_team(source, self.state.team, self.sender.general)
                        message = live(data, client.keys, self.state.team, self.sender.general)
                    except Exception:
                        message = None
                    if joined:
                        await client.members(self.sender.general, self.writer)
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
                await self.bring(message, history=True)
        for channel, (before, now) in checked.items():
            if since.get(channel) == before:
                since[channel] = now
        self.sender.storage.save()

    def version(self, message: Message, history: bool) -> tuple[str, str]:
        key = f"{message.channel}/{message.id}"
        if not message.edit or message.writer != self.writer:
            return message.id, key

        digest = hashlib.sha256(f"{message.attachment}:{message.text}".encode()).hexdigest()

        def identifier(written: float, forwarded: bool) -> str:
            version = f"{message.id}:{written}:{forwarded}:{digest}"
            return "edit:" + hashlib.sha256(version.encode()).hexdigest()

        version = identifier(message.written, message.forwarded)
        seen = f"{message.channel}/{version}"
        if self.state.brought.get(seen):
            return version, seen

        latest = self.state.edits.get(key)
        if latest:
            # Socket Mode and Graph can disagree on the clock and on quote markup.
            # Retry with the first copy's ID, but remember both so neither can replay later.
            written, content, from_history, forwarded = latest
            if from_history is not None and history != from_history and digest == content and abs(written - message.written) <= 1:
                self.state.edits[key] = written, content, None, forwarded
                message.written = written
                message.forwarded = forwarded
                return identifier(written, forwarded), seen
            if message.written < written:
                # A delayed version must not restore a superseded order.
                message.forwarded = True
                return version, seen

        self.state.edits.pop(key, None)
        self.state.edits[key] = message.written, digest, history, message.forwarded
        if len(self.state.edits) > 4096:
            del self.state.edits[next(iter(self.state.edits))]
        return version, seen

    async def bring(self, message: Message, *, history: bool = False) -> None:
        channel, root = message.channel, message.root
        if not all(isinstance(value, str) and MESSAGE_ID.fullmatch(value) for value in (message.id, root)):
            return
        version, seen = self.version(message, history)
        key = f"{channel}/{version}"
        previous = self.state.brought.get(key)
        if previous:
            if key != seen:
                self.sender.storage.brought(seen)
            return
        data = {"id": version, "writer": message.writer, "place": self.state.team, "written_at": message.written, "manifest": {"text": ""}}
        topic = next((name for name, value in self.state.topics.items() if value == channel), None)
        unsupported = message.attachment or not message.text.strip()
        answer = None
        if message.writer != self.writer:
            await self.client.members(self.sender.general, self.writer)
            await self.call("letter", data)
        elif channel != self.sender.general and topic is None:
            answer = "Nobody reads this topic."
        elif unsupported and not message.edit:
            answer = PLAIN_TEXT
        else:
            self.state.remember(channel, message.id, root)
            if message.edit:
                data["edits"] = message.id
            if unsupported:
                data["informational"] = True
                answer = PLAIN_TEXT
            if topic:
                data["topic"] = topic
            answers = self.state.last.get(f"{channel}/{root}")
            if answers and int(answers) < int(message.id):
                data["answers"] = answers
            if message.forwarded:
                data["forwarded"] = True
            data["manifest"] = {"text": message.text or "(No text after edit.)"}
            self.state.brought[key] = False
            self.sender.storage.save()
            receipt = await self.call("letter", data)
            if receipt.get("status") == "changed":
                self.state.last.pop(f"{channel}/{root}", None)
            if not answer and (previous is not False or receipt.get("status") != "dropped"):
                answer = receipt.get("answer")
        self.sender.storage.brought(key, seen)
        if answer:
            with suppress(Exception):
                await self.sender.message(channel, root, answer, [], remember=False)
