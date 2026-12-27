import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial

from fastapi import FastAPI, Request

from legion.host._menu_replies import MenuQuestion, MenuReplies
from legion.host._pairing import Pairing
from legion.host._skill_runner import MenuAnswer, SkillRunner
from legion.host._post_metadata import read_post_data
from legion.services.installation._skill_environment import SkillEnvironment
from legion.services.post.channels import (
    CLEANUP_WARNING,
    CONNECTING,
    Binding,
    ChannelSave,
    Channels,
    Kind,
    PairPage,
    PairRequest,
    ReportAction,
    SafeLockedError,
    SkillLibrary,
    SkillStorage,
    channel_values,
    problem,
)
from legion.services.post.letters import PostError, Work


async def stop_task(task: asyncio.Task[ChannelSave | None]) -> None:
    if not task.cancelling():
        task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@dataclass(eq=False)
class SkillChannels:
    channels: Channels
    work: Work
    replies: MenuReplies
    library: SkillLibrary
    storage: SkillStorage
    environment: SkillEnvironment
    start_runner: Callable[[str, MenuAnswer], SkillRunner]
    clock: Callable[[], float]
    pairings: dict[str, Pairing] = field(default_factory=dict, init=False)
    runners: dict[str, SkillRunner] = field(default_factory=dict, init=False)

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/post/owner/channels/kinds", self.kinds, methods=["GET"])
        app.add_api_route("/post/owner/channels/pairing", self.pair, methods=["POST"], response_model_exclude_none=True)

    def kinds(self) -> list[Kind]:
        return list(self.library.kinds().values())

    async def start(self) -> None:
        channels = await self.work(self.channels.channel_list)
        await self.work(partial(self.storage.clean_folders, {channel.id for channel in channels if channel.binding}))
        kinds = await self.work(self.library.kinds)
        kept = set()
        for channel in channels:
            if channel.binding and (kind := kinds.get(channel.binding.kind)) and kind.dependencies:
                kept.add(self.environment.folder(kind.id, kind.dependencies))
        await asyncio.to_thread(self.environment.clean, kept)
        for channel in channels:
            if channel.binding:
                self.launch(channel.id)

    def launch(self, channel: str) -> None:
        self.runners[channel] = self.start_runner(channel, self.answer)

    def answer(self, channel: str, topic: str | None, epoch: str | None, action: ReportAction) -> None:
        self.replies.ask(MenuQuestion(channel, topic, epoch, action))

    def state(self, channel: str) -> str:
        runner = self.runners.get(channel)
        return runner.state if runner else CONNECTING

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
            previous = next((item for item in self.pairings.values() if item.request.replace == channel and item.page.step != "error"), None)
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
        if self.pairings.pop(pairing.page.session, None) and pairing.page.step != "error" and resume and pairing.request.replace:
            self.launch(pairing.request.replace)

    def begin(self, data: PairRequest, kind: Kind, options: dict[str, str], secrets: dict[str, str]) -> PairPage:
        def failed(session: str) -> None:
            if data.replace and session in self.pairings:
                self.launch(data.replace)

        pairing = Pairing(data, kind, self.clock, self.library, self.storage.safe, self.environment, failed, options, secrets)
        self.pairings[pairing.page.session] = pairing
        return pairing.page

    async def start_pairing(self, data: PairRequest) -> PairPage:
        kinds = await self.work(self.library.kinds)
        kind = kinds.get(data.kind)
        if not kind:
            raise PostError("Choose a channel kind")
        if kind.schema_error:
            raise PostError(kind.schema_error)
        values = channel_values(kind.fields, kind.required, data.values)
        secrets = {name: value for name, value in values.items() if kind.fields[name].write_only}
        options = {name: value for name, value in values.items() if not kind.fields[name].write_only}
        if data.replace:
            name = await self.work(partial(self.channels.replacement_name, data.replace, kind.id))
            await self.pause(data.replace)
            data = data.model_copy(update={"name": name})
        if not data.name:
            raise PostError("Enter a name")
        return self.begin(data.model_copy(update={"values": {}}), kind, options, secrets)

    async def pair(self, request: Request) -> PairPage:
        data = await read_post_data(request, PairRequest)
        await self.expire()
        if data.action == "start":
            return await self.start_pairing(data)
        pairing = self.pairings.get(data.session)
        if data.action == "cancel":
            if pairing:
                await self.cancel(pairing)
            return PairPage(session=data.session)
        if not pairing:
            raise PostError("The pairing expired. Start again.")
        if data.action == "install":
            pairing.approve()
        elif data.action == "again" and pairing.page.step == "confirm":
            del self.pairings[data.session]
            secrets, pairing.secrets = pairing.secrets, {}
            return self.begin(pairing.request, pairing.kind, pairing.options, secrets)
        elif data.action == "confirm":
            return await self.confirm(pairing)
        return pairing.page

    async def confirm(self, pairing: Pairing) -> PairPage:
        channel = pairing.channel
        if pairing.page.step not in {"confirm", "locked"} or channel is None:
            raise PostError("Wait for the person and place")
        session = pairing.page.session
        pairing.page = PairPage(session=session)
        save = partial(self.storage.save, self.channels, channel, pairing.secrets.copy(), pairing.request.replace)
        pairing.task = asyncio.create_task(self.work(save))
        resume = pairing.request.replace
        try:
            saved = await pairing.task
            assert saved is not None
            resume = saved.id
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
                    self.launch(resume)
        logging.getLogger("legion.post").info("Channel paired")
        return PairPage(session=session, id=saved.id, step="connected", text=saved.warning)
