import asyncio
import logging
from collections.abc import Callable
from contextlib import ExitStack
from functools import partial

from legion.services.post._error import PostError
from legion.services.post._skill_inbox import SkillInbox
from legion.services.post._post import Post
from legion.services.post._skill_storage import SkillStorage
from legion.services.post._skill_calls import call_part, close_part, problem
from legion.services.post._skill_library import Kind, SkillLibrary
from legion.services.post._submission import Work
from legion.services.post._topic_data import (
    Entry,
    OutsideReceipt,
    ReportAction,
    Result,
)
from legion.services.post.skill import (
    ChannelError,
    ChannelPart,
    Delivery,
    Incoming,
    KeyRefusedError,
)

type MenuAnswer = Callable[[str, str | None, str | None, ReportAction], None]


class SkillRunner:
    def __init__(self, post: Post, channel: str, library: SkillLibrary, storage: SkillStorage, answer: MenuAnswer, work: Work) -> None:
        self.post = post
        self.channel = channel
        self.work = work
        self.library = library
        self.storage = storage
        self.answer = answer
        self.state = "Connecting"
        self.task = asyncio.create_task(self.run())

    def healthy(self) -> None:
        self.delay = 1
        self.state = ""

    async def run(self) -> None:
        self.delay = 1
        while True:
            key = ""
            try:
                await self.work(partial(self.post.outgoing.interrupted, self.channel))
                channel = await self.work(partial(self.post.catalog.configuration, self.channel))
                assert channel.binding
                kinds = await self.work(self.library.kinds)
                kind = kinds.get(channel.binding.kind)
                if kind is None:
                    self.state = "Install the channel skill"
                    await asyncio.sleep(2)
                    continue
                config = await self.work(partial(self.post.catalog.update_capabilities, self.channel, kind.capabilities))
                if config.mode not in kind.capabilities.modes:
                    self.state = "Choose a supported mode"
                    await asyncio.sleep(2)
                    continue
                key = await asyncio.to_thread(self.storage.safe.read, channel.binding.reference) or ""
                if not key:
                    raise KeyRefusedError
                self.inbox = SkillInbox(self.post.channel, config, self.work)
                await self.connect(kind, key, config.place or "")
            except Exception as error:
                state = problem(error, key)
                if self.state != state:
                    logging.getLogger("legion.post").warning("Channel %s: %s", self.channel, type(error).__name__)
                    self.state = state
                if isinstance(error, KeyRefusedError) or (isinstance(error, PostError) and error.code == "missing"):
                    return
            finally:
                key = ""
            await asyncio.sleep(self.delay)
            self.delay = min(60, self.delay * 2)

    async def connect(self, kind: Kind, key: str, place: str) -> None:
        folder = await self.work(partial(self.storage.folder, self.channel))
        part = await self.work(partial(self.library.load, kind))
        try:
            await call_part(part.open(key, place, folder), seconds=60)
            await self.serve(part, key)
        finally:
            await close_part(part)

    async def serve(self, part: ChannelPart, key: str) -> None:
        reading = asyncio.create_task(self.receive(part, key))
        sending: dict[str | None, asyncio.Task[None]] = {}
        try:
            while True:
                entries = await self.work(partial(self.post.outgoing.ready, self.channel))
                for entry in entries:
                    if entry.topic not in sending:
                        sending[entry.topic] = asyncio.create_task(self.send(part, entry))
                done, _ = await asyncio.wait([reading, *sending.values()], timeout=1, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
                sending = {topic: task for topic, task in sending.items() if task not in done}
        finally:
            tasks = [reading, *sending.values()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.work(partial(self.post.outgoing.interrupted, self.channel))

    async def send(self, part: ChannelPart, entry: Entry) -> None:
        outgoing = self.post.outgoing
        with ExitStack() as files:
            try:
                delivery = await self.work(partial(self.prepare, entry, files))
                if entry.kind == "message":
                    await self.work(partial(outgoing.hand_over, self.channel, entry.id))
            except PostError:
                # Only this entry waits, for example for a file that Legion cannot read now.
                await self.work(partial(outgoing.record, self.channel, entry.id, Result(status="retry")))
                return
            try:
                result = await call_part(part.send(delivery))
            except ChannelError as error:
                if error.message_ids:
                    failed = Result(status="failed", reason="unavailable", message_ids=error.message_ids)
                    await self.work(partial(outgoing.record, self.channel, entry.id, failed))
                raise
        await self.work(partial(outgoing.record, self.channel, entry.id, result))
        self.healthy()

    def prepare(self, entry: Entry, files: ExitStack) -> Delivery:
        entry = entry.model_copy(update={"sender_session": None})
        if entry.kind != "message":
            return Delivery(entry)
        pack = self.post.outgoing.pack(self.channel, entry.id, hand_over=False)
        streams = {item.part_id: files.enter_context(pack.open_part(index, item).stream) for index, item in enumerate(pack.manifest.parts)}
        return Delivery(entry, pack.manifest, streams)

    async def receive(self, part: ChannelPart, key: str) -> None:
        while True:
            incoming = await call_part(part.read())
            self.healthy()
            if incoming is None:
                await asyncio.sleep(0.25)
                continue
            while True:
                try:
                    receipt = await self.inbox.bring(incoming, key)
                    break
                except PostError as error:
                    if error.code != "rate":
                        raise
                    await asyncio.sleep(1)
            message = incoming.message if isinstance(incoming, Incoming) else incoming
            if receipt.action and isinstance(incoming, Incoming):
                self.answer(self.channel, incoming.message.topic, receipt.epoch, receipt.action)
            await call_part(part.acknowledge(message, OutsideReceipt(status=receipt.status, answer=receipt.answer)), seconds=60)
