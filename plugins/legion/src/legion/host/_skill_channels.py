import asyncio
import logging
from collections.abc import Callable
from functools import partial
from time import monotonic

from fastapi import FastAPI, Request

from legion.host._menu_replies import MenuQuestion, MenuReplies
from legion.host._post_door import PostDoor
from legion.host._post_metadata import read_post_data
from legion.services.post import PostError, ReportAction
from legion.services.post._pair_data import PairPage, PairRequest
from legion.services.post._pairing import Pairing
from legion.services.post._skill_calls import problem
from legion.services.post._topic_data import Binding
from legion.services.post._safe import SafeLockedError
from legion.services.post._skill_storage import CLEANUP_WARNING, SkillStorage
from legion.services.post._skill_library import Kind, SkillLibrary
from legion.services.post._skill_runner import SkillRunner


async def stop_task(task: asyncio.Task[None]) -> None:
    if not task.cancelling():
        task.cancel()
    await asyncio.gather(task, return_exceptions=True)


class SkillChannels:
    def __init__(self, door: PostDoor, replies: MenuReplies, library: SkillLibrary, storage: SkillStorage, clock: Callable[[], float] = monotonic) -> None:
        self.door = door
        self.replies = replies
        self.library = library
        self.storage = storage
        self.clock = clock
        self.pairings: dict[str, Pairing] = {}
        self.runners: dict[str, SkillRunner] = {}

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/post/owner/channels/kinds", self.kinds, methods=["GET"])
        app.add_api_route("/post/owner/channels/pairing", self.pair, methods=["POST"])

    def kinds(self) -> list[Kind]:
        return list(self.library.kinds().values())

    async def start(self) -> None:
        if self.door.available:
            channels = await self.door.work(self.door.require_post().catalog.channel_list)
            await self.door.work(partial(self.storage.clean_folders, {channel.id for channel in channels if channel.binding}))
            for channel in channels:
                if channel.binding:
                    self.launch(channel.id)

    def launch(self, channel: str) -> None:
        self.runners[channel] = SkillRunner(self.door.require_post(), channel, self.library, self.storage, self.answer, self.door.work)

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
        key, folder = await asyncio.gather(asyncio.to_thread(self.storage.delete_key, binding), self.door.work(partial(self.storage.remove_folder, channel)))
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
        catalog = self.door.require_post().catalog
        await self.expire()
        if data.action == "start":
            kinds = await self.door.work(self.library.kinds)
            kind = kinds.get(data.kind)
            if not kind or not data.id:
                raise PostError("Choose a channel kind and ID")
            await self.door.work(partial(catalog.check_pairing, data.id, data.kind, replace_key=data.replace))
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
        pairing.task = asyncio.create_task(self.door.work(partial(self.storage.save, self.door.require_post().catalog, channel, pairing.secrets, pairing.request.replace)))
        resume = pairing.request.replace
        try:
            await pairing.task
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
        return PairPage(session=session, step="connected")
