import re

import httpx
from legion.core._http import system_certificates, system_proxy
from legion.services.post.skill import KeyRefusedError


class BotTransport(httpx.AsyncBaseTransport):
    def __init__(self, key: str, transport: httpx.AsyncBaseTransport | None) -> None:
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", key):
            raise KeyRefusedError
        self.key = key
        self.transport = transport or httpx.AsyncHTTPTransport(verify=system_certificates(), proxy=system_proxy("api.telegram.org"))

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        # HTTPX logs the request after the transport returns. Restore even on errors.
        safe = request.url
        request.url = safe.copy_with(path=safe.path.replace("/bot/", f"/bot{self.key}/", 1))
        try:
            response = await self.transport.handle_async_request(request)
            # HTTPX also logs the server's free-form reason phrase.
            response.extensions.pop("reason_phrase", None)
            return response
        finally:
            request.url = safe

    async def aclose(self) -> None:
        await self.transport.aclose()
