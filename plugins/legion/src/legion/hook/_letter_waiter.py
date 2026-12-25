import asyncio
from ssl import PROTOCOL_TLS_CLIENT, SSLContext

import httpx

from legion.core._letter_notice import LETTER_EVENTS, LetterEvent
from legion.core._stop_event import registered, stop_raised
from legion.host._service_folder import ServiceFolder

RETRY_SECONDS = 5


class LetterWaiter:
    def __init__(self, service: ServiceFolder, call_id: str) -> None:
        self.service = service
        self.call_id = call_id

    async def wait(self) -> bool:
        home = self.service.home
        if stop_raised(home):
            return False
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        assert task is not None

        def stop() -> None:
            loop.call_soon_threadsafe(task.cancel)

        try:
            with registered(home, stop, wait_for_stop=True):
                return not stop_raised(home) and await self.listen() and not stop_raised(home)
        except asyncio.CancelledError:
            return False

    async def listen(self) -> bool:
        timeout = httpx.Timeout(5, read=None)
        async with httpx.AsyncClient(timeout=timeout, trust_env=False, verify=SSLContext(PROTOCOL_TLS_CLIENT)) as http:
            while True:
                try:
                    self.service.check()
                    state = self.service.read()
                    headers = {"Authorization": state.authorization, "Legion-Call-Id": self.call_id}
                    async with http.stream("GET", f"http://{state.address}{LETTER_EVENTS}", headers=headers) as response:
                        if response.status_code == 403:
                            return False
                        if response.status_code == 200:
                            async for line in response.aiter_lines():
                                if line in {LetterEvent.WAKE, LetterEvent.CLOSE}:
                                    return line == LetterEvent.WAKE
                except (httpx.HTTPError, OSError, ValueError):
                    pass
                await asyncio.sleep(RETRY_SECONDS)
