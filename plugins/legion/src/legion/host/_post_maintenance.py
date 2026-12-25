import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from legion.core._launch_record import session_launches
from legion.core._stop_event import discard_crashed_launches
from legion.host._skill_channels import SkillChannels
from legion.host._menu_replies import MenuReplies
from legion.host._post_door import PostDoor
from legion.host._program_events import ProgramEvents


class PostMaintenance:
    def __init__(self, door: PostDoor, events: ProgramEvents, replies: MenuReplies, skills: SkillChannels) -> None:
        self.skills = skills
        self.door = door
        self.events = events
        self.replies = replies

    @asynccontextmanager
    async def lifespan(self, _app: FastAPI) -> AsyncIterator[None]:
        self.events.start()
        self.replies.start()
        await self.skills.start()
        self.door.notices.lines.start()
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
        self.door.notices.lines.stop()

    async def maintain(self) -> None:
        loop = asyncio.get_running_loop()
        next_launch_check = loop.time() + 60
        while True:
            await asyncio.sleep(5)
            if loop.time() >= next_launch_check:
                next_launch_check = loop.time() + 60
                lines = self.door.notices.lines
                if launches := lines.open_launches():
                    with suppress(OSError):
                        live = await self.door.work(self.live_launches)
                        lines.close_launches(launches - live)
            await self.skills.expire()
            if self.door.available:
                try:
                    await self.door.work(self.door.require_post().maintain)
                except Exception:
                    logging.getLogger("legion.host").info("Post maintenance could not finish")

    def live_launches(self) -> set[str]:
        home = self.door.stores.home
        discard_crashed_launches(home)
        return {launch.launch_id for launch in session_launches(home, strict_io=True)}
