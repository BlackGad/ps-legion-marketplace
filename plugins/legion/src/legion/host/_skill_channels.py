import asyncio
import logging
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic

from fastapi import FastAPI, Request

from legion.core._home import owner_path_safe
from legion.core._service_contract import SERVICE_FOLDER
from legion.host._menu_replies import MenuQuestion, MenuReplies
from legion.host._post_door import PostDoor
from legion.host._post_metadata import read_post_data
from legion.services.post import Channel, PostError, ReportAction
from legion.services.post._pair_data import PairPage, PairRequest
from legion.services.post._pairing import Pairing
from legion.services.post._skill_calls import consume, problem
from legion.services.post._safe import Safe, SafeLockedError
from legion.services.post._skill_library import Kind, SkillLibrary
from legion.services.post._skill_runner import SkillRunner


@dataclass
class Attempt:
    pairing: Pairing
    task: asyncio.Task[None]


class SkillChannels:
    def __init__(self, door: PostDoor, replies: MenuReplies, library: SkillLibrary, safe: Safe, clock: Callable[[], float] = monotonic) -> None:
        self.door = door
        self.replies = replies
        self.library = library
        self.safe = safe
        self.clock = clock
        self.attempts: dict[str, Attempt] = {}
        self.runners: dict[str, SkillRunner] = {}
        self.root = door.stores.home / SERVICE_FOLDER / "post"

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/post/owner/channels/kinds", self.kinds, methods=["GET"])
        app.add_api_route("/post/owner/channels/pairing", self.pair, methods=["POST"])

    def kinds(self) -> list[Kind]:
        return list(self.library.kinds().values())

    def start(self) -> None:
        if self.door.available:
            for channel in self.door.require_post().catalog.channel_list():
                if channel.binding:
                    self.launch(channel)

    def launch(self, channel: Channel) -> None:
        self.runners[channel.id] = SkillRunner(self.door.require_post(), channel, self.library, self.safe, self.root, self.answer, self.door.work)

    def answer(self, channel: str, topic: str | None, epoch: str | None, action: ReportAction) -> None:
        self.replies.ask(MenuQuestion(channel, topic, epoch, action))

    def state(self, channel: str) -> str:
        runner = self.runners.get(channel)
        return runner.state if runner else "Connecting"

    async def stop(self) -> None:
        tasks = [runner.task for runner in self.runners.values()] + [attempt.task for attempt in self.attempts.values()]
        self.runners.clear()
        self.attempts.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def remove(self, channel: str) -> None:
        runner = self.runners.pop(channel, None)
        if runner:
            runner.task.cancel()
            await asyncio.gather(runner.task, return_exceptions=True)
            if runner.folder.exists() and owner_path_safe(runner.folder, self.root):
                shutil.rmtree(runner.folder)

    def expire(self) -> None:
        for session, attempt in list(self.attempts.items()):
            if self.clock() >= attempt.pairing.expires:
                self.cancel(session)

    def cancel(self, session: str) -> None:
        if attempt := self.attempts.pop(session, None):
            attempt.task.cancel()
            attempt.task.add_done_callback(consume)

    async def pair(self, request: Request) -> PairPage:
        data = await read_post_data(request, PairRequest)
        catalog = self.door.require_post().catalog
        self.expire()
        if data.action == "start":
            kind = self.library.kinds().get(data.kind)
            if not kind or not data.id:
                raise PostError("Choose a channel kind and ID")
            pairing = Pairing(data, kind, self.clock)
            task = asyncio.create_task(pairing.run(self.library, self.safe))
            self.attempts[pairing.page.session] = Attempt(pairing, task)
            return pairing.page
        if data.action == "cancel":
            self.cancel(data.session)
            return PairPage(session=data.session, step="closed")
        attempt = self.attempts.get(data.session)
        if not attempt:
            raise PostError("The pairing expired. Start again.")
        pairing = attempt.pairing
        if data.action == "answer" and data.answer:
            pairing.answer(data.answer.get_secret_value())
        elif data.action == "again" and pairing.page.step == "confirm":
            pairing.channel = None
            pairing.page = PairPage(session=data.session)
            attempt.task = asyncio.create_task(pairing.run(self.library, self.safe))
        elif data.action == "confirm":
            if pairing.page.step not in {"confirm", "locked"} or pairing.channel is None:
                raise PostError("Wait for the person and place")
            try:
                channel = catalog.connect(pairing.channel, replace_key=pairing.request.replace, safe=self.safe, key=pairing.key)
            except SafeLockedError as error:
                pairing.page = PairPage(session=data.session, step="locked", text=problem(error))
                return pairing.page
            except PostError:
                self.cancel(data.session)
                raise
            except Exception as error:
                self.cancel(data.session)
                raise PostError(problem(error)) from None
            self.cancel(data.session)
            old = self.runners.get(channel.id)
            if old:
                old.task.cancel()
            self.launch(channel)
            if old:
                await asyncio.gather(old.task, return_exceptions=True)
            logging.getLogger("legion.post").info("Channel paired")
            return PairPage(session=data.session, step="connected")
        return pairing.page
