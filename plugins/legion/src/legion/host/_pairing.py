import asyncio
import secrets
from collections.abc import Callable
from uuid import uuid4

from legion.host._channel_pipe import ChannelPipe
from legion.services.installation._skill_environment import SkillEnvironment
from legion.services.post.channels import (
    LOCKED,
    Binding,
    ChannelSave,
    ChannelSetup,
    Kind,
    PairPage,
    PairRequest,
    Safe,
    SafeLockedError,
    SkillLibrary,
    plain,
    problem,
)
from legion.services.post.letters import (
    PostData,
    PostError,
    one_line,
    short_name,
)


class Proof(PostData):
    account: str
    address: str
    writer: str
    person: str
    place: str
    code: str


class Pairing:
    def __init__(
        self,
        request: PairRequest,
        kind: Kind,
        clock: Callable[[], float],
        library: SkillLibrary,
        safe: Safe,
        environment: SkillEnvironment,
        failed: Callable[[str], None],
        options: dict[str, str],
        secrets: dict[str, str],
    ) -> None:
        self.kind = kind
        self.request = request
        self.page = PairPage(session=uuid4().hex)
        self.clock = clock
        self.expires = clock() + 600  # A code starts them again. A closed window ends here.
        self.approval: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.options = options
        self.secrets = secrets
        self.channel: ChannelSetup | None = None
        self.task: asyncio.Task[ChannelSave | None] = asyncio.create_task(self.run(library, safe, environment, failed))

    def approve(self) -> None:
        if self.page.step != "packages" or self.approval.done():
            raise PostError("This question has ended")
        self.expires = self.clock() + 600
        self.page = PairPage(session=self.page.session, text="Installing packages…")
        self.approval.set_result(None)

    def show(self, text: str) -> None:
        self.page = self.page.model_copy(update={"shown": plain(text, self.secrets.values())})

    def code(self, instructions: str) -> str:
        self.expires = self.clock() + 600
        digits = f"{secrets.randbelow(1_000_000):06}"
        self.page = self.page.model_copy(update={"code": f"{digits[:3]} {digits[3:]}", "instructions": plain(instructions, self.secrets.values())})
        return digits

    def wait(self, text: str) -> None:
        self.page = self.page.model_copy(update={"step": "wait", "text": plain(text, self.secrets.values())})

    async def step(self, name: str, data: object, paths: object) -> object:
        if not isinstance(data, dict):
            raise TypeError
        if name == "code":
            return self.code(**data)
        if name == "show":
            self.show(**data)
        elif name == "wait":
            self.wait(**data)
        else:
            raise ValueError
        return None

    async def run(self, library: SkillLibrary, safe: Safe, environment: SkillEnvironment, failed: Callable[[str], None]) -> None:
        try:
            python = environment.installed(self.kind.id, self.kind.dependencies)
            if python is None:
                if self.request.replace:
                    self.wait("Installing packages…")
                else:
                    self.page = PairPage(session=self.page.session, step="packages", packages=self.kind.dependencies)
                    await self.approval
                python = await environment.python(self.kind.id, self.kind.dependencies)
                self.expires = self.clock() + 600
                self.wait("Connecting…")
            # Check the safe before opening the provider when there are hidden fields.
            while self.secrets:
                try:
                    await asyncio.to_thread(safe.read, self.page.session)
                    break
                except SafeLockedError:
                    self.wait(LOCKED)
                    await asyncio.sleep(2)
            pipe = await ChannelPipe.start(library.program(self.kind), self.step, python=python)
            try:
                proof = Proof.model_validate(await pipe.call("pair", {"options": self.options, "secrets": self.secrets}))
            finally:
                await pipe.close()
            if self.clock() >= self.expires or not self.page.code or proof.code.replace(" ", "") != self.page.code.replace(" ", ""):
                self.page = PairPage(session=self.page.session, step="error", text="The code is wrong or has expired. Start again.")
                return
            secrets_used = self.secrets.values()
            fields = [proof.account, proof.writer, proof.place]
            if any(not value.strip() or len(value) > 256 or one_line(value) != value or any(secret in value for secret in secrets_used) for value in fields):
                raise ValueError
            binding = Binding(
                kind=self.kind.id,
                title=self.kind.name,
                account=proof.account,
                address=short_name(plain(proof.address, secrets_used)),
                reference=uuid4().hex if self.secrets else None,
                revision=uuid4().hex,
            )
            assert self.request.name is not None
            self.channel = ChannelSetup(
                name=self.request.name,
                options=self.options,
                binding=binding,
                writer=proof.writer,
                place=proof.place,
                capabilities=self.kind.capabilities,
                mode="simple" if "simple" in self.kind.capabilities.modes else "topics",
            )
            person = short_name(plain(proof.person, secrets_used))
            self.page = PairPage(session=self.page.session, step="confirm", address=binding.address, person=f"{person} ({proof.writer})", place=proof.place)
        except Exception as error:
            self.page = PairPage(session=self.page.session, step="error", text=problem(error, self.secrets.values(), pairing=not self.request.replace))
        finally:
            if self.channel is None:
                self.secrets.clear()
            if self.page.step == "error":
                failed(self.page.session)
