import asyncio
import secrets
from collections.abc import Callable
from uuid import uuid4

from legion.services.post._clean_text import one_line, short_name
from legion.services.post._error import PostError
from legion.services.post._pair_data import PairPage, PairRequest
from legion.services.post._safe import Safe, SafeLockedError
from legion.services.post._skill_calls import (
    LOCKED,
    call_part,
    close_part,
    problem,
)
from legion.services.post._skill_library import Kind, SkillLibrary
from legion.services.post._topic_data import Binding, Channel
from legion.services.post.skill import Steps


class Pairing:
    def __init__(self, request: PairRequest, kind: Kind, clock: Callable[[], float]) -> None:
        self.kind = kind
        self.request = request.model_copy(update={"answer": None})
        self.page = PairPage(session=uuid4().hex)
        self.clock = clock
        self.expires = clock() + 600
        self.pending: asyncio.Future[str] | None = None
        self.key = ""
        self.channel: Channel | None = None

    def plain(self, text: str) -> str:
        return one_line(text.replace(self.key, "[hidden]") if self.key else text)[:500]

    async def ask(self, label: str, help_text: str, *, secret: bool = False) -> str:
        if secret and self.key:
            return self.key
        self.pending = asyncio.get_running_loop().create_future()
        self.page = self.page.model_copy(update={"step": "ask", "label": self.plain(label), "text": self.plain(help_text), "secret": secret})
        return await self.pending

    def answer(self, value: str) -> None:
        if self.pending is None or self.pending.done() or self.page.step != "ask" or not value:
            raise PostError("This question has ended")
        if self.page.secret:
            self.key = value
        self.pending.set_result(value)
        self.page = self.page.model_copy(update={"step": "wait", "label": "", "text": "Checking…", "secret": False})

    def show(self, text: str) -> None:
        self.page = self.page.model_copy(update={"shown": self.plain(text)})

    def code(self, instructions: str) -> str:
        self.expires = self.clock() + 600
        digits = f"{secrets.randbelow(1_000_000):06}"
        self.page = self.page.model_copy(update={"code": f"{digits[:3]} {digits[3:]}", "instructions": self.plain(instructions)})
        return digits

    def wait(self, text: str) -> None:
        self.page = self.page.model_copy(update={"step": "wait", "text": self.plain(text)})

    async def run(self, library: SkillLibrary, safe: Safe) -> None:
        try:
            # Find out whether the safe is usable before asking for a key.
            while True:
                try:
                    await asyncio.to_thread(safe.read, self.page.session)
                    break
                except SafeLockedError:
                    self.wait(LOCKED)
                    await asyncio.sleep(2)
            part = await asyncio.to_thread(library.load, self.kind)
            try:
                proof = await call_part(part.pair(Steps(self.ask, self.show, self.code, self.wait)), 1200)
            finally:
                await close_part(part)
            if self.clock() >= self.expires or not self.page.code or proof.code.replace(" ", "") != self.page.code.replace(" ", ""):
                self.page = PairPage(session=self.page.session, step="error", text="The code is wrong or has expired. Start again.")
                return
            fields = [proof.account, proof.address, proof.writer, proof.person, proof.place]
            if not self.key or any(not value.strip() or len(value) > 256 or one_line(value) != value or self.key in value for value in fields):
                raise ValueError
            binding = Binding(kind=self.kind.id, title=self.kind.name, account=proof.account, address=short_name(proof.address), reference=self.page.session, revision=uuid4().hex)
            self.channel = Channel(
                id=self.request.id,
                name=self.request.name or self.request.id,
                binding=binding,
                writer=proof.writer,
                place=proof.place,
                capabilities=self.kind.capabilities,
                mode="simple" if "simple" in self.kind.capabilities.modes else "topics",
            )
            self.page = PairPage(session=self.page.session, step="confirm", address=binding.address, person=f"{proof.person} ({proof.writer})", place=proof.place)
        except Exception as error:
            self.page = PairPage(session=self.page.session, step="error", text=problem(error))
