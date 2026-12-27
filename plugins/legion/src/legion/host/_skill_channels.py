import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from uuid import uuid4

from fastapi import FastAPI, Request
from pydantic import SecretStr

from legion.host._channel_pipe import ChannelPipe
from legion.host._menu_replies import MenuQuestion, MenuReplies
from legion.host._option_edit import OptionEdit
from legion.host._pairing import Pairing
from legion.host._skill_runner import MenuAnswer, SkillRunner
from legion.host._post_metadata import read_post_data
from legion.services.installation._skill_environment import SkillEnvironment
from legion.services.post.channels import (
    CLEANUP_WARNING,
    CONNECTING,
    OTHER_ACCOUNT,
    Binding,
    Channels,
    Kind,
    PairPage,
    PairRequest,
    ReportAction,
    SafeLockedError,
    SkillLibrary,
    SkillStorage,
    channel_values,
    plain,
    problem,
)
from legion.services.post.letters import PostError, Work, short_name


async def stop_task[T](task: asyncio.Task[T]) -> None:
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
        app.add_api_route("/post/owner/channels/{channel}/options", self.edit_options, methods=["PATCH"])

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

    async def remove(self, channel: str, binding: Binding) -> str | None:
        if runner := self.runners.pop(channel, None):
            await stop_task(runner.task)
        key, folder = await asyncio.gather(asyncio.to_thread(self.storage.delete_key, binding), self.work(partial(self.storage.remove_folder, channel)))
        return None if key and folder else CLEANUP_WARNING

    async def expire(self) -> None:
        for pairing in list(self.pairings.values()):
            if self.clock() >= pairing.expires:
                await self.cancel(pairing)

    async def cancel(self, pairing: Pairing) -> None:
        # A confirmed save must finish.
        if not pairing.task.done():
            if pairing.channel is not None:
                await asyncio.gather(pairing.task, return_exceptions=True)
            else:
                await stop_task(pairing.task)
        pairing.secrets.clear()
        self.pairings.pop(pairing.page.session, None)

    def begin(self, data: PairRequest, kind: Kind, options: dict[str, str], secrets: dict[str, str]) -> PairPage:
        pairing = Pairing(data, kind, self.clock, self.library, self.storage.safe, self.environment, options, secrets)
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
        save = partial(self.storage.save, channel.binding, pairing.secrets.copy(), partial(self.channels.connect, channel))
        pairing.task = asyncio.create_task(self.work(save))
        try:
            saved = await pairing.task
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
                self.pairings.pop(session, None)
        self.launch(saved.id)
        logging.getLogger("legion.post").info("Channel paired")
        return PairPage(session=session, id=saved.id, step="connected", text=saved.warning)

    async def edit_options(self, request: Request, channel: str) -> str:
        edit = await read_post_data(request, OptionEdit)
        config = await self.work(partial(self.channels.configuration, channel))
        binding = config.binding
        kinds = await self.work(self.library.kinds)
        kind = kinds.get(binding.kind) if binding else None
        if binding is None or kind is None or kind.schema_error:
            raise PostError("Channel options are unavailable.")
        if edit.field not in kind.fields:
            raise PostError("Choose a field from this channel's options")
        kind.fields[edit.field].check(edit.value.get_secret_value(), required=edit.field in kind.required)
        python = self.environment.installed(kind.id, kind.dependencies)
        if python is None:
            raise PostError("Wait for the channel's packages to be ready. Then try again.")
        old_secrets: dict[str, str] = {}
        secrets: dict[str, str] = {}
        try:
            old_secrets = await asyncio.to_thread(self.storage.read, binding.reference)
            fields = {name: SecretStr((old_secrets if option.write_only else config.options).get(name, "")) for name, option in kind.fields.items()}
            fields[edit.field] = edit.value
            values = channel_values(kind.fields, kind.required, fields)
            secrets = {name: value for name, value in values.items() if kind.fields[name].write_only}
            options = {name: value for name, value in values.items() if not kind.fields[name].write_only}
            pipe = await ChannelPipe.start(self.library.program(kind), reject_pair_prompt, python=python)
            try:
                proof = await pipe.call("pair", {"options": options, "secrets": secrets, "expected_account": binding.account}, seconds=60)
            finally:
                await pipe.close()
            if not isinstance(proof, dict) or not isinstance(proof.get("account"), str):
                raise TypeError
            if proof["account"] != binding.account:
                raise PostError(OTHER_ACCOUNT)
            address = proof.get("address", binding.address)
            if not isinstance(address, str):
                raise TypeError
            updated = binding.model_copy(
                update={
                    "address": short_name(plain(address, {*old_secrets.values(), *secrets.values()})),
                    "reference": uuid4().hex if secrets else None,
                    "revision": uuid4().hex,
                    "hidden_fields": frozenset(secrets),
                }
            )
            keep = binding if secrets == old_secrets else None
            commit = partial(self.channels.change_options, channel, updated, options, keep=keep)
            saved = await self.work(partial(self.storage.save, updated, secrets, commit))
        except PostError:
            raise
        except Exception as error:
            hidden = {edit.value.get_secret_value(), *old_secrets.values(), *secrets.values()} - {""}
            raise PostError(problem(error, hidden)) from None
        runner = self.runners.get(channel)
        if runner is not None:
            await stop_task(runner.task)
            if self.runners.get(channel) is runner:
                self.launch(channel)
        logging.getLogger("legion.post").info("Channel options saved")
        return saved.warning


async def reject_pair_prompt(_name: str, _data: object, _paths: object) -> object:
    raise PostError("Checking options does not use a pairing prompt.")
