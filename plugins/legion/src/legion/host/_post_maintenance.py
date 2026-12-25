import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI

from legion.core._launch_record import session_launches
from legion.core._stop_event import discard_crashed_launches
from legion.host._menu_replies import MenuReplies
from legion.host._post_notices import PostNotices
from legion.host._program_events import ProgramEvents
from legion.host._skill_channels import SkillChannels
from legion.services.post.letters import Work


@dataclass(eq=False)
class PostMaintenance:
    home: Path
    notices: PostNotices
    work: Work
    maintain_post: Callable[[], None] | None
    events: ProgramEvents
    replies: MenuReplies
    skills: SkillChannels

    @asynccontextmanager
    async def lifespan(self, _app: FastAPI) -> AsyncIterator[None]:
        self.events.start()
        self.replies.start()
        await self.skills.start()
        self.notices.lines.start()
        task = asyncio.create_task(self.maintain())
        try:
            yield
        finally:
            self.stop_events()
            await self.skills.stop()
            self.replies.stop()
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    def stop_events(self) -> None:
        self.events.stop()
        self.notices.lines.stop()

    async def maintain(self) -> None:
        loop = asyncio.get_running_loop()
        next_launch_check = loop.time() + 60
        while True:
            await asyncio.sleep(5)
            if loop.time() >= next_launch_check:
                next_launch_check = loop.time() + 60
                lines = self.notices.lines
                if launches := lines.open_launches():
                    with suppress(OSError):
                        live = await self.work(self.live_launches)
                        lines.close_launches(launches - live)
            await self.skills.expire()
            if self.maintain_post is not None:
                try:
                    await self.work(self.maintain_post)
                except Exception:
                    logging.getLogger("legion.host").info("Post maintenance could not finish")

    def live_launches(self) -> set[str]:
        home = self.home
        discard_crashed_launches(home)
        return {launch.launch_id for launch in session_launches(home, strict_io=True)}
