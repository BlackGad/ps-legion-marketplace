from collections.abc import Callable, Iterator
from contextlib import contextmanager
from socket import socket
from typing import Optional

import uvicorn


class Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, ready: Callable[[], None]) -> None:
        super().__init__(config)
        self.ready = ready

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        # Keep the runner's handlers installed through state cleanup and lock release.
        yield

    async def startup(self, sockets: Optional[list[socket]] = None) -> None:
        await super().startup(sockets)
        if self.started and not self.should_exit:
            self.ready()
            print("Legion service started", flush=True)
