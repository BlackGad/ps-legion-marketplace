import re
import ssl
from urllib.request import getproxies, proxy_bypass

import httpx
import truststore

from .options import BOT_KEY_FORMAT


class KeyRefusedError(Exception):
    pass


class BotTransport(httpx.AsyncBaseTransport):
    def __init__(self, key: str, transport: httpx.AsyncBaseTransport | None) -> None:
        if not re.fullmatch(BOT_KEY_FORMAT, key):
            raise KeyRefusedError
        self.key = key
        if transport is None:
            proxies = getproxies()
            proxy = None if proxy_bypass("api.telegram.org") else proxies.get("https") or proxies.get("all")
            if proxy and "://" not in proxy:
                proxy = f"http://{proxy}"
            transport = httpx.AsyncHTTPTransport(verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT), proxy=proxy)
        self.transport = transport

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
