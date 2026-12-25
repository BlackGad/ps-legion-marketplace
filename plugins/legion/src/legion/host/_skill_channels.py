import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial

from fastapi import FastAPI, Request

from legion.host._menu_replies import MenuQuestion, MenuReplies
from legion.host._post_metadata import read_post_data
from legion.services.post.channels import (
    CLEANUP_WARNING,
    Binding,
    ChannelMailbox,
    Channels,
    Delivery,
    Kind,
    Pairing,
    PairPage,
    PairRequest,
    Queue,
    ReportAction,
    SafeLockedError,
    SkillLibrary,
    SkillRunner,
    SkillStorage,
    problem,
)
from legion.services.post.letters import PostError, Work


async def stop_task(task: asyncio.Task[bool | None]) -> None:
    if not task.cancelling():
        task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@dataclass(eq=False)
class SkillChannels:
    channels: Callable[[], Channels]
    mailbox: Callable[[], ChannelMailbox]
    queue: Callable[[], Queue]
    delivery: Callable[[], Delivery]
    work: Work
    available: Callable[[], bool]
    replies: MenuReplies
    library: SkillLibrary
    storage: SkillStorage
    change: Callable[[str], asyncio.Event]
    clock: Callable[[], float]
    pairings: dict[str, Pairing] = field(default_factory=dict, init=False)
    runners: dict[str, SkillRunner] = field(default_factory=dict, init=False)

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/post/owner/channels/kinds", self.kinds, methods=["GET"])
        app.add_api_route("/post/owner/channels/pairing", self.pair, methods=["POST"])

    def kinds(self) -> list[Kind]:
        return list(self.library.kinds().values())

    async def start(self) -> None:
        if self.available():
            channels = await self.work(self.channels().channel_list)
            await self.work(partial(self.storage.clean_folders, {channel.id for channel in channels if channel.binding}))
            for channel in channels:
                if channel.binding:
                    self.launch(channel.id)

    def launch(self, channel: str) -> None:
        self.runners[channel] = SkillRunner(self.channels(), self.mailbox(), self.queue(), self.delivery(), channel, self.library, self.storage, self.answer, self.work, self.change)

    def answer(self, channel: str, topic: str | None, epoch: str | None, action: ReportAction) -> None:
        self.replies.ask(MenuQuestion(channel, topic, epoch, action))

    def state(self, channel: str) -> str:
        runner = self.runners.get(channel)
        return runner.state if runner else "Connecting"

    async def stop(self) -> None:
        tasks = [runner.task for runner in self.runners.values()] + [pairing.task for pairing in self.pairings.values()]
        for pairing in self.pairings.values():
            pairing.secrets.clear()
        self.runners.clear()
        self.pairings.clear()
        await asyncio.gather(*(stop_task(task) for task in tasks))

    async def pause(self, channel: str) -> None:
        # Keep the task visible until its last provider call and close have ended.
        while True:
            runner = self.runners.get(channel)
            if runner:
                await stop_task(runner.task)
                if self.runners.get(channel) is runner:
                    del self.runners[channel]
                continue
            previous = next((item for item in self.pairings.values() if item.request.id == channel and item.page.step != "error"), None)
            if previous is None:
                return
            await self.cancel(previous, resume=False)

    async def remove(self, channel: str, binding: Binding) -> str | None:
        await self.pause(channel)
        key, folder = await asyncio.gather(asyncio.to_thread(self.storage.delete_key, binding), self.work(partial(self.storage.remove_folder, channel)))
        return None if key and folder else CLEANUP_WARNING

    async def expire(self) -> None:
        for pairing in list(self.pairings.values()):
            if self.clock() >= pairing.expires:
                await self.cancel(pairing)

    async def cancel(self, pairing: Pairing, *, resume: bool = True) -> None:
        # A confirmed save must finish before the channel can start again.
        if not pairing.task.done():
            if pairing.channel is not None:
                await asyncio.gather(pairing.task, return_exceptions=True)
            else:
                await stop_task(pairing.task)
        pairing.secrets.clear()
        if self.pairings.pop(pairing.page.session, None) and resume and pairing.request.replace and pairing.page.step != "error":
            self.launch(pairing.request.id)

    def begin(self, data: PairRequest, kind: Kind, secrets: dict[str, str] | None = None) -> PairPage:
        def failed(session: str) -> None:
            if data.replace and session in self.pairings:
                self.launch(data.id)

        pairing = Pairing(data, kind, self.clock, self.library, self.storage.safe, failed, secrets)
        self.pairings[pairing.page.session] = pairing
        return pairing.page

    async def pair(self, request: Request) -> PairPage:
        data = await read_post_data(request, PairRequest)
        channels = self.channels()
        await self.expire()
        if data.action == "start":
            kinds = await self.work(self.library.kinds)
            kind = kinds.get(data.kind)
            if not kind or not data.id:
                raise PostError("Choose a channel kind and ID")
            await self.work(partial(channels.check_pairing, data.id, data.kind, replace_key=data.replace))
            if data.replace:
                await self.pause(data.id)
            return self.begin(data, kind)
        pairing = self.pairings.get(data.session)
        if data.action == "cancel":
            if pairing:
                await self.cancel(pairing)
            return PairPage(session=data.session)
        if not pairing:
            raise PostError("The pairing expired. Start again.")
        if data.action == "answer" and data.answer:
            pairing.answer(data.answer.get_secret_value())
        elif data.action == "again" and pairing.page.step == "confirm":
            del self.pairings[data.session]
            secrets, pairing.secrets = pairing.secrets, {}
            return self.begin(pairing.request, pairing.kind, secrets)
        elif data.action == "confirm":
            return await self.confirm(pairing)
        return pairing.page

    async def confirm(self, pairing: Pairing) -> PairPage:
        channel = pairing.channel
        if pairing.page.step not in {"confirm", "locked"} or channel is None:
            raise PostError("Wait for the person and place")
        session = pairing.page.session
        pairing.page = PairPage(session=session)
        save = partial(self.storage.save, self.channels(), channel, pairing.secrets.copy(), pairing.request.replace)
        pairing.task = asyncio.create_task(self.work(save))
        resume = pairing.request.replace
        try:
            removed = await pairing.task
            resume = True
        except SafeLockedError as error:
            pairing.page = PairPage(session=session, step="locked", text=problem(error))
            return pairing.page
        except PostError:
            raise
        except Exception as error:
            raise PostError(problem(error, pairing.secrets.values())) from None
        finally:
            if pairing.page.step != "locked":
                pairing.secrets.clear()
                if self.pairings.pop(session, None) and resume:
                    self.launch(channel.id)
        logging.getLogger("legion.post").info("Channel paired")
        return PairPage(session=session, step="connected", text="" if removed else CLEANUP_WARNING)
