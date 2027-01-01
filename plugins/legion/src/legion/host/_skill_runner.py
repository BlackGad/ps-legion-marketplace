import asyncio
import logging
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass, field
from functools import partial

from legion.host._channel_pipe import ChannelPipe, reported_error
from legion.host._program_data import channel_view, entry_view
from legion.host._skill_inbox import SkillInbox
from legion.services.installation._skill_environment import SkillEnvironment
from legion.services.post.channels import (
    CONNECTING,
    INSTALLING,
    SKILL_MISSING,
    UNSUPPORTED_MODE,
    Channel,
    ChannelMailbox,
    Channels,
    Delivery,
    Entry,
    KeyRefusedError,
    Kind,
    OwnerEmoji,
    Queue,
    ReportAction,
    Result,
    SkillLibrary,
    SkillSource,
    SkillStorage,
    problem,
)
from legion.services.post.letters import BLOCK_BYTES, PostError, Work

STEADY_SECONDS = 60

type MenuAnswer = Callable[[str, str | None, str | None, ReportAction], None]


@dataclass(frozen=True)
class EntryCall:
    data: dict[str, object]
    paths: list[dict[str, str]] = field(default_factory=list)


@dataclass(eq=False)
class SkillRunner:
    channels: Channels
    mailbox: ChannelMailbox
    queue: Queue
    delivery: Delivery
    channel: str
    library: SkillLibrary
    storage: SkillStorage
    environment: SkillEnvironment
    answer: MenuAnswer
    work: Work
    file_work: Work
    change: Callable[[str], asyncio.Event]
    state: str = field(default=CONNECTING, init=False)
    connection_failed: bool = field(default=False, init=False)
    task: asyncio.Task[None] = field(init=False)

    def __post_init__(self) -> None:
        self.task = asyncio.create_task(self.run())

    def healthy(self) -> None:
        self.connection_failed = False
        self.warning = ""
        self.delay = 1
        self.state = ""

    async def run(self) -> None:
        self.delay = 1
        self.warning = ""
        while True:
            secrets: dict[str, str] = {}
            try:
                await self.work(partial(self.delivery.interrupted, self.channel))
                channel = await self.work(partial(self.channels.configuration, self.channel))
                assert channel.binding
                kinds = await self.work(self.library.kinds)
                kind = kinds.get(channel.binding.kind)
                if kind is None or kind.schema_error:
                    self.connection_failed = False
                    self.state = kind.schema_error if kind else SKILL_MISSING
                    await asyncio.sleep(2)
                    continue
                config = await self.work(partial(self.channels.update_capabilities, self.channel, kind.capabilities))
                if config.mode not in kind.capabilities.modes:
                    self.connection_failed = False
                    self.state = UNSUPPORTED_MODE
                    await asyncio.sleep(2)
                    continue
                assert config.binding
                secrets = await asyncio.to_thread(self.storage.read, config.binding.reference)
                if kind.missing_secrets(secrets):
                    raise KeyRefusedError
                await self.connect(kind, secrets, config)
            except Exception as error:
                state = problem(error, secrets.values())
                if self.warning != state:
                    logging.getLogger("legion.post").warning("Channel %s: %s", self.channel, type(error).__name__)
                    self.warning = state
                connecting = isinstance(error, ConnectionError) and not self.connection_failed
                self.connection_failed = isinstance(error, ConnectionError)
                self.state = CONNECTING if connecting else state
                if isinstance(error, KeyRefusedError) or (isinstance(error, PostError) and error.code == "missing"):
                    return
            await asyncio.sleep(self.delay)
            self.delay = min(60, self.delay * 2)

    async def connect(self, kind: Kind, secrets: Mapping[str, str], config: Channel) -> None:
        python = self.environment.installed(kind.id, kind.dependencies)
        if python is None:
            self.state = INSTALLING
            python = await self.environment.python(kind.id, kind.dependencies)
            self.state = CONNECTING
        folder = await self.work(partial(self.storage.folder, self.channel))
        inbox = SkillInbox(self.mailbox, config, folder)
        assert config.binding
        source = SkillSource(self.channel, config.binding.revision)
        lost: asyncio.Future[Exception] = asyncio.get_running_loop().create_future()

        async def receive(name: str, data: object, paths: object) -> object:
            if name == "problem" and isinstance(data, dict):
                if not lost.done():
                    lost.set_result(reported_error(data))
                return None
            if name == "channel":
                return await self.work(partial(channel_view, self.channels, self.mailbox.topics, self.channel))
            if name == "emoji":
                reaction = OwnerEmoji.model_validate(data)
                if not any(secret in value for secret in secrets.values() for value in (reaction.message, reaction.emoji or "", reaction.topic or "")):
                    await self.work(partial(self.mailbox.owner_emoji, source, reaction))
                return None
            if name != "letter":
                raise PostError("Unknown channel call")
            receipt = await self.file_work(partial(inbox.bring, data, paths, secrets.values()))
            self.healthy()
            if receipt.action and isinstance(data, dict):
                self.answer(self.channel, data.get("topic"), receipt.epoch, receipt.action)
            return receipt.model_dump(mode="json", exclude={"action", "epoch"}, exclude_none=True)

        pipe = await ChannelPipe.start(self.library.program(kind), receive, python=python)
        steady = None
        try:
            opened = await pipe.call("open", {"secrets": dict(secrets), "options": config.options, "folder": str(folder), "writer": config.writer, "place": config.place}, seconds=60)
            if opened is not None:
                raise ConnectionError
            self.state = ""
            # A quiet channel also counts as healthy once its connection has held.
            steady = asyncio.get_running_loop().call_later(STEADY_SECONDS, self.healthy)
            await self.serve(pipe, lost, secrets)
        finally:
            if steady:
                steady.cancel()
            await pipe.close()
            await self.work(partial(self.delivery.interrupted, self.channel))

    async def serve(self, pipe: ChannelPipe, lost: asyncio.Future[Exception], secrets: Mapping[str, str]) -> None:
        sending: dict[str | None, asyncio.Task[None]] = {}
        mode_change: asyncio.Task[None] | None = None
        try:
            while True:
                # Subscribe before reading so a write during the scan wakes us too.
                change = self.change(self.channel)
                entries = await self.work(partial(self.queue.ready, self.channel))
                mode = next((entry for entry in entries if entry.command and entry.command.kind == "mode_update"), None)
                if mode is not None and None not in sending:
                    mode_change = sending[None] = asyncio.create_task(self.send(pipe, mode, secrets))
                for entry in entries:
                    if entry.topic is not None and (mode is not None or mode_change is not None):
                        continue
                    if entry.topic not in sending:
                        sending[entry.topic] = asyncio.create_task(self.send(pipe, entry, secrets))
                wake = asyncio.create_task(change.wait())
                try:
                    done, _ = await asyncio.wait([wake, lost, pipe.reading, *sending.values()], return_when=asyncio.FIRST_COMPLETED)
                finally:
                    wake.cancel()
                    await asyncio.gather(wake, return_exceptions=True)
                if lost in done:
                    raise lost.result()
                if pipe.reading in done:
                    raise ConnectionError
                for task in done - {wake}:
                    task.result()
                sending = {topic: task for topic, task in sending.items() if task not in done}
                if mode_change in done:
                    mode_change = None
        except Exception:
            # Allow deliveries already in flight to report how far they got.
            if sending:
                await asyncio.wait(sending.values(), timeout=60)
            raise
        finally:
            for task in sending.values():
                task.cancel()
            await asyncio.gather(*sending.values(), return_exceptions=True)

    async def send(self, pipe: ChannelPipe, entry: Entry, secrets: Mapping[str, str]) -> None:
        sender = self.delivery
        with ExitStack() as files:
            try:
                call = await self.file_work(partial(self.prepare, entry, files))
                if entry.kind == "message":
                    await self.work(partial(sender.hand_over, self.channel, entry.id))
            except PostError:
                await self.work(partial(sender.record, self.channel, entry.id, Result(status="retry")))
                return
            result = Result.model_validate(await pipe.call("entry", call.data, paths=call.paths))
        if any(secret in value for value in [*result.message_ids, result.topic_id or "", result.reason or ""] for secret in secrets.values()):
            raise ConnectionError
        await self.work(partial(sender.record, self.channel, entry.id, result))
        # A menu refresh can succeed while the channel still cannot read messages.
        if result.status != "retry" and not (entry.command and entry.command.kind == "menu_update"):
            self.healthy()

    def prepare(self, entry: Entry, files: ExitStack) -> EntryCall:
        if entry.kind != "message":
            return EntryCall(entry_view(entry))
        pack = self.delivery.pack(self.channel, entry.id, hand_over=False)
        paths = []
        for index, item in enumerate(pack.manifest.parts):
            attachment = pack.open_part(index, item)
            stream = files.enter_context(attachment.stream)
            try:
                for _ in item.checked_chunks(iter(partial(stream.read, BLOCK_BYTES), b"")):
                    pass
            except OSError:
                raise PostError("Letter pack has a missing or damaged attachment", code="unavailable") from None
            paths.append({"id": item.part_id, "path": str(attachment.path)})
        return EntryCall(entry_view(entry, pack.manifest), paths)
