import asyncio
import logging
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass, field
from functools import partial

from legion.services.post._channel_mailbox import ChannelMailbox
from legion.services.post._channels import Channels
from legion.services.post._delivery import Delivery as PostDelivery
from legion.services.post._error import PostError
from legion.services.post._queue import Queue
from legion.services.post._skill_calls import call_part, close_part, problem
from legion.services.post._skill_inbox import SkillInbox
from legion.services.post._skill_library import Kind, SkillLibrary
from legion.services.post._skill_storage import SkillStorage
from legion.services.post._submission import Work
from legion.services.post._topic_data import (
    Entry,
    OutsideReceipt,
    ReportAction,
    Result,
)
from legion.services.post.skill import (
    ChannelPart,
    Delivery,
    Incoming,
    KeyRefusedError,
)

type MenuAnswer = Callable[[str, str | None, str | None, ReportAction], None]


@dataclass(eq=False)
class SkillRunner:
    channels: Channels
    mailbox: ChannelMailbox
    queue: Queue
    delivery: PostDelivery
    channel: str
    library: SkillLibrary
    storage: SkillStorage
    answer: MenuAnswer
    work: Work
    change: Callable[[str], asyncio.Event]
    state: str = field(default="Connecting", init=False)
    task: asyncio.Task[None] = field(init=False)

    def __post_init__(self) -> None:
        self.task = asyncio.create_task(self.run())

    def healthy(self) -> None:
        self.delay = 1
        self.state = ""

    async def run(self) -> None:
        self.delay = 1
        while True:
            secrets: dict[str, str] = {}
            try:
                await self.work(partial(self.delivery.interrupted, self.channel))
                channel = await self.work(partial(self.channels.configuration, self.channel))
                assert channel.binding
                kinds = await self.work(self.library.kinds)
                kind = kinds.get(channel.binding.kind)
                if kind is None:
                    self.state = "Install the channel skill"
                    await asyncio.sleep(2)
                    continue
                config = await self.work(partial(self.channels.update_capabilities, self.channel, kind.capabilities))
                if config.mode not in kind.capabilities.modes:
                    self.state = "Choose a supported mode"
                    await asyncio.sleep(2)
                    continue
                secrets = await asyncio.to_thread(self.storage.read, channel.binding.reference)
                self.inbox = SkillInbox(self.mailbox, config, self.work)
                await self.connect(kind, secrets, config.place or "")
            except Exception as error:
                state = problem(error, secrets.values())
                if self.state != state:
                    logging.getLogger("legion.post").warning("Channel %s: %s", self.channel, type(error).__name__)
                    self.state = state
                if isinstance(error, KeyRefusedError) or (isinstance(error, PostError) and error.code == "missing"):
                    return
            await asyncio.sleep(self.delay)
            self.delay = min(60, self.delay * 2)

    async def connect(self, kind: Kind, secrets: Mapping[str, str], place: str) -> None:
        folder = await self.work(partial(self.storage.folder, self.channel))
        part = await self.work(partial(self.library.load, kind))
        try:
            await call_part(part.open(secrets, place, folder), seconds=60)
            await self.serve(part, secrets)
        finally:
            await close_part(part)

    async def serve(self, part: ChannelPart, secrets: Mapping[str, str]) -> None:
        reading = asyncio.create_task(self.receive(part, secrets))
        sending: dict[str | None, asyncio.Task[None]] = {}
        try:
            while True:
                # Subscribe before reading so a write during the scan wakes us too.
                change = self.change(self.channel)
                entries = await self.work(partial(self.queue.ready, self.channel))
                for entry in entries:
                    if entry.topic not in sending:
                        sending[entry.topic] = asyncio.create_task(self.send(part, entry))
                wake = asyncio.create_task(change.wait())
                try:
                    done, _ = await asyncio.wait([wake, reading, *sending.values()], return_when=asyncio.FIRST_COMPLETED)
                finally:
                    wake.cancel()
                    await asyncio.gather(wake, return_exceptions=True)
                for task in done - {wake}:
                    task.result()
                sending = {topic: task for topic, task in sending.items() if task not in done}
        except Exception:
            # Reading noticed the lost connection first. Each delivery knows itself how far it came.
            if sending:
                await asyncio.wait(sending.values(), timeout=60)
            raise
        finally:
            tasks = [reading, *sending.values()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.work(partial(self.delivery.interrupted, self.channel))

    async def send(self, part: ChannelPart, entry: Entry) -> None:
        sender = self.delivery
        with ExitStack() as files:
            try:
                delivery = await self.work(partial(self.prepare, entry, files))
                if entry.kind == "message":
                    await self.work(partial(sender.hand_over, self.channel, entry.id))
            except PostError:
                # Only this entry waits, for example for a file that Legion cannot read now.
                await self.work(partial(sender.record, self.channel, entry.id, Result(status="retry")))
                return
            result = await call_part(part.send(delivery))
        await self.work(partial(sender.record, self.channel, entry.id, result))
        if result.status != "retry":
            self.healthy()

    def prepare(self, entry: Entry, files: ExitStack) -> Delivery:
        entry = entry.model_copy(update={"sender_session": None})
        if entry.kind != "message":
            return Delivery(entry)
        pack = self.delivery.pack(self.channel, entry.id, hand_over=False)
        streams = {item.part_id: files.enter_context(pack.open_part(index, item).stream) for index, item in enumerate(pack.manifest.parts)}
        return Delivery(entry, pack.manifest, streams)

    async def receive(self, part: ChannelPart, secrets: Mapping[str, str]) -> None:
        while True:
            incoming = await call_part(part.read())
            self.healthy()
            if incoming is None:
                await asyncio.sleep(0.25)
                continue
            while True:
                try:
                    receipt = await self.inbox.bring(incoming, secrets.values())
                    break
                except PostError as error:
                    if error.code != "rate":
                        raise
                    await asyncio.sleep(1)
            message = incoming.message if isinstance(incoming, Incoming) else incoming
            if receipt.action and isinstance(incoming, Incoming):
                self.answer(self.channel, incoming.message.topic, receipt.epoch, receipt.action)
            await call_part(part.acknowledge(message, OutsideReceipt(status=receipt.status, answer=receipt.answer)), seconds=60)
