import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass

from fastapi import FastAPI

from legion.host._menu_replies import MenuReplies
from legion.host._program_events import ProgramEvents
from legion.host._skill_channels import SkillChannels
from legion.services.post.letters import Work


@dataclass(eq=False)
class PostMaintenance:
    work: Work
    maintain_post: Callable[[], None]
    stop_post: Callable[[], None]
    events: ProgramEvents
    replies: MenuReplies
    skills: SkillChannels

    @asynccontextmanager
    async def lifespan(self, _app: FastAPI) -> AsyncIterator[None]:
        self.events.start()
        self.replies.start()
        await self.skills.start()
        task = asyncio.create_task(self.maintain())
        try:
            yield
        finally:
            self.stop_post()
            self.events.stop()
            await self.skills.stop()
            self.replies.stop()
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def maintain(self) -> None:
        while True:
            await asyncio.sleep(5)
            await self.skills.expire()
            try:
                await self.work(self.maintain_post)
            except Exception:
                logging.getLogger("legion.host").info("Post maintenance could not finish")
