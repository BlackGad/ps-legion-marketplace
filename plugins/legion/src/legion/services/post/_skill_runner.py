import asyncio
import logging
from collections.abc import Callable
from contextlib import ExitStack, aclosing
from functools import partial
from pathlib import Path

from legion.core._home import owner_path_safe
from legion.services.post._error import PostError
from legion.services.post._manifest import BLOCK_BYTES
from legion.services.post._post import Post
from legion.services.post._safe import Safe
from legion.services.post._skill_calls import call_part, close_part, problem
from legion.services.post._skill_library import SkillLibrary
from legion.services.post._submission import Work
from legion.services.post._topic_data import (
    Channel,
    Entry,
    OutsideReceipt,
    ReportAction,
)
from legion.services.post.skill import (
    ChannelPart,
    Delivery,
    Incoming,
    KeyRefusedError,
)

type MenuAnswer = Callable[[str, str | None, str | None, ReportAction], None]


class SkillRunner:
    def __init__(self, post: Post, channel: Channel, library: SkillLibrary, safe: Safe, root: Path, answer: MenuAnswer, work: Work) -> None:
        assert channel.binding is not None
        self.post = post
        self.channel = channel.id
        self.writer = channel.writer
        self.place = channel.place
        self.work = work
        self.binding = channel.binding
        self.library = library
        self.safe = safe
        self.root = root
        self.folder = root / self.binding.reference
        self.answer = answer
        self.state = "Connecting"
        self.task = asyncio.create_task(self.run())

    async def run(self) -> None:
        delay = 1
        while True:
            try:
                await asyncio.to_thread(self.post.outgoing.interrupted, self.channel)
                kind = self.library.kinds().get(self.binding.kind)
                if kind is None:
                    self.state = "Install the channel skill"
                    return
                config = self.post.catalog.configuration(self.channel)
                if config.capabilities != kind.capabilities:
                    config = config.model_copy(update={"capabilities": kind.capabilities})
                    self.post.catalog.save_channel(config)
                if config.mode not in kind.capabilities.modes:
                    self.state = "Choose a supported mode"
                    await asyncio.sleep(2)
                    continue
                key = await asyncio.to_thread(self.safe.read, self.binding.reference)
                if not key:
                    raise KeyRefusedError
                if not owner_path_safe(self.folder, self.root):
                    raise OSError
                self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                part = await asyncio.to_thread(self.library.load, kind)
                try:
                    await call_part(part.open(key, config.place or "", self.folder), seconds=60)
                    self.state = ""
                    await self.serve(part, key)
                finally:
                    await close_part(part)
            except Exception as error:
                state = problem(error)
                if self.state != state:
                    logging.getLogger("legion.post").warning("Channel %s: %s", self.channel, type(error).__name__)
                    self.state = state
                if isinstance(error, KeyRefusedError):
                    return
            await asyncio.sleep(delay)
            delay = min(60, delay * 2)

    async def serve(self, part: ChannelPart, key: str) -> None:
        reading = asyncio.create_task(self.receive(part, key))
        try:
            while not reading.done():
                entries = await asyncio.to_thread(self.post.outgoing.ready, self.channel)
                if entries:
                    with ExitStack() as files:
                        delivery = await self.work(partial(self.prepare, entries[0], files))
                        result = await call_part(part.send(delivery))
                    if any(key in value or len(value) > 256 for value in [*result.message_ids, result.topic_id or ""]):
                        raise ValueError
                    self.post.outgoing.record(self.channel, delivery.entry.id, result)
                else:
                    await asyncio.wait([reading], timeout=1)
            await reading
        finally:
            reading.cancel()
            await asyncio.gather(reading, return_exceptions=True)

    def prepare(self, entry: Entry, files: ExitStack) -> Delivery:
        entry = entry.model_copy(update={"sender_session": None})
        if entry.kind != "message":
            return Delivery(entry)
        outgoing = self.post.outgoing
        manifest = outgoing.manifest(self.channel, entry.id)
        streams = {item.part_id: files.enter_context(outgoing.file(self.channel, entry.id, item.part_id)) for item in manifest.parts}
        return Delivery(entry, manifest, streams)

    async def receive(self, part: ChannelPart, key: str) -> None:
        while True:
            incoming = await call_part(part.read())
            if incoming is None:
                await asyncio.sleep(0.25)
                continue
            message = incoming.message
            receipt = await self.bring(incoming, key)
            if receipt.action:
                self.answer(self.channel, message.topic, receipt.epoch, receipt.action)
            await call_part(part.acknowledge(message, OutsideReceipt(status=receipt.status, answer=receipt.answer)), seconds=60)

    async def bring(self, incoming: Incoming, key: str) -> OutsideReceipt:
        message = incoming.message
        manifest = incoming.manifest
        values = [message.id, message.writer, message.place, message.topic, message.sender, message.answers, message.menu]
        for item in manifest.parts:
            values.extend([item.part_id, item.display_name, item.type, item.digest])
        try:
            if any(value and (len(value) > 256 or key in value) for value in values):
                raise PostError("Invalid message details")
            if key in manifest.text:
                manifest = manifest.model_copy(update={"text": manifest.text.replace(key, "[hidden]")})
            with ExitStack() as stage:
                context = self.post.channel.bring(self.channel, message, manifest, revision=self.binding.revision)
                submission = await self.work(partial(stage.enter_context, context))
                if submission.receipt is None:
                    upload = submission.upload
                    for name, download in incoming.files.items():
                        await self.work(partial(upload.start, name))
                        async with aclosing(download(BLOCK_BYTES)) as chunks:
                            async for chunk in chunks:
                                await self.work(partial(upload.write, chunk))
                        await self.work(upload.end)
                await self.work(stage.close)
            assert submission.receipt
            return submission.receipt
        except PostError as error:
            if error.code not in {"invalid", "forbidden", "conflict"}:
                raise
            answer = None
            if message.writer == self.writer and message.place == self.place:
                answer = "Post could not accept this message. Please check the topic, text and files."
            return OutsideReceipt(status="dropped", answer=answer)
