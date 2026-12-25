import asyncio
from collections.abc import Callable
from pathlib import Path


from legion.core._home import owner_path_safe
from legion.services.post._error import PostError
from legion.services.post._skill_calls import bounded, close_part, problem
from legion.services.post._post import Post
from legion.services.post._safe import Safe
from legion.services.post._skill_library import SkillLibrary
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
    def __init__(self, post: Post, channel: Channel, library: SkillLibrary, safe: Safe, root: Path, answer: MenuAnswer) -> None:
        assert channel.binding is not None
        self.post = post
        self.channel = channel.id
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
                    await bounded(part.open(key, config.place or "", self.folder))
                    self.state = ""
                    await self.serve(part, key)
                finally:
                    await close_part(part)
            except KeyRefusedError as error:
                self.state = problem(error)
                return
            except Exception as error:
                self.state = problem(error)
            await asyncio.sleep(delay)
            delay = min(60, delay * 2)

    async def serve(self, part: ChannelPart, key: str) -> None:
        reading = asyncio.create_task(self.receive(part, key))
        try:
            while not reading.done():
                entries = await asyncio.to_thread(self.post.outgoing.ready, self.channel)
                if entries:
                    delivery = await asyncio.to_thread(self.prepare, entries[0])
                    result = await bounded(part.send(delivery))
                    if any(key in value or len(value) > 256 for value in [*result.message_ids, result.topic_id or ""]):
                        raise ValueError
                    self.post.outgoing.record(self.channel, delivery.entry.id, result)
                else:
                    await asyncio.wait([reading], timeout=1)
            await reading
        finally:
            reading.cancel()
            await asyncio.gather(reading, return_exceptions=True)

    def prepare(self, entry: Entry) -> Delivery:
        entry = entry.model_copy(update={"sender_session": None})
        if entry.kind != "message":
            return Delivery(entry)
        outgoing = self.post.outgoing
        manifest = outgoing.manifest(self.channel, entry.id)
        files = {}
        for item in manifest.parts:
            with outgoing.file(self.channel, entry.id, item.part_id) as stream:
                files[item.part_id] = stream.read()
        return Delivery(entry, manifest, files)

    async def receive(self, part: ChannelPart, key: str) -> None:
        while True:
            incoming = await bounded(part.read())
            if incoming is None:
                await asyncio.sleep(0.25)
                continue
            message = incoming.message
            values = [message.id, message.writer, message.place, message.topic, message.sender, message.answers, message.menu]
            for item in incoming.manifest.parts:
                values.extend([item.part_id, item.display_name, item.type, item.digest])
            invalid = any(value and (len(value) > 256 or key in value) for value in values)
            if invalid or key in incoming.manifest.text or any(key.encode() in data for data in incoming.files.values()):
                receipt = OutsideReceipt(status="dropped")
            else:
                receipt = await asyncio.to_thread(self.bring, incoming)
            if receipt.action:
                self.answer(self.channel, message.topic, receipt.epoch, receipt.action)
            await bounded(part.acknowledge(message, OutsideReceipt(status=receipt.status, answer=receipt.answer)))

    def bring(self, incoming: Incoming) -> OutsideReceipt:
        try:
            with self.post.channel.bring(self.channel, incoming.message, incoming.manifest, revision=self.binding.revision) as submission:
                if submission.receipt is None:
                    for name, data in incoming.files.items():
                        submission.upload.start(name)
                        submission.upload.write(data)
                        submission.upload.end()
            assert submission.receipt
            return submission.receipt
        except PostError as error:
            if error.code not in {"invalid", "forbidden", "conflict"}:
                raise
            return OutsideReceipt(status="dropped")
