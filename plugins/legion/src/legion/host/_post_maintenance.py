import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from legion.host._post_door import PostDoor
from legion.host._program_door import ProgramDoor


class PostMaintenance:
    def __init__(self, door: PostDoor, programs: ProgramDoor) -> None:
        self.door = door
        self.programs = programs

    @asynccontextmanager
    async def lifespan(self, _app: FastAPI) -> AsyncIterator[None]:
        self.programs.start()
        task = asyncio.create_task(self.maintain())
        try:
            yield
        finally:
            self.programs.stop()
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def maintain(self) -> None:
        while True:
            await asyncio.sleep(5)
            if self.door.available:
                try:
                    await self.door.work(self.door.require_post().maintain)
                except Exception:
                    logging.getLogger("legion.host").info("Post maintenance could not finish")
