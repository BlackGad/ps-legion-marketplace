from asyncio import to_thread
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from socket import socket
from typing import Optional

import uvicorn


class Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, ready: Callable[[], Callable[[], bool] | None], stop_events: Callable[[], None]) -> None:
        super().__init__(config)
        self.ready = ready
        self.stop_events = stop_events

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        # Keep the runner's handlers installed through state cleanup and lock release.
        yield

    async def shutdown(self, sockets: Optional[list[socket]] = None) -> None:
        self.stop_events()
        await super().shutdown(sockets)

    async def startup(self, sockets: Optional[list[socket]] = None) -> None:
        await super().startup(sockets)
        if self.started and not self.should_exit:
            retry_address = self.ready()
            if retry_address is not None:

                async def publish_address() -> None:
                    if await to_thread(retry_address):
                        self.config.callback_notify = None

                self.config.callback_notify = publish_address
            print("Legion service started", flush=True)
