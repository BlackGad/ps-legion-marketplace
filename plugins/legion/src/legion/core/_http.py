# Clients use the operating system certificate store. Only follow redirects over HTTPS.

import ssl
from pathlib import Path
from urllib.request import getproxies, proxy_bypass
from typing import Optional

import httpx
import truststore


class HttpsError(Exception):
    pass


# Plain words for a failed transfer, or None when the error is not one of this helper's.
def failure_text(error: Exception) -> Optional[str]:
    if isinstance(error, HttpsError):
        return str(error)
    if isinstance(error, httpx.HTTPStatusError):
        return f"HTTP {error.response.status_code}"
    if isinstance(error, httpx.HTTPError):
        return str(error) or type(error).__name__
    return None


# Runs before every request, including each redirect hop, so a hop to plain http never connects.
def _require_https(request: httpx.Request) -> None:
    if request.url.scheme != "https":
        raise HttpsError(f"refusing a URL that is not https: {request.url}")


def system_certificates() -> ssl.SSLContext:
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def system_proxy(host: str) -> Optional[str]:
    # A client with its own transport does not look for the proxy itself.
    proxies = getproxies()
    proxy = None if proxy_bypass(host) else proxies.get("https") or proxies.get("all")
    return f"http://{proxy}" if proxy and "://" not in proxy else proxy


def https_client(timeout: float, transport: Optional[httpx.BaseTransport] = None) -> httpx.Client:
    return httpx.Client(
        verify=system_certificates(),
        follow_redirects=True,
        timeout=timeout,
        transport=transport,
        event_hooks={"request": [_require_https]},
    )


def get_bytes(url: str, timeout: float) -> bytes:
    with https_client(timeout) as client:
        response = client.get(url)
        response.raise_for_status()
        return response.content


def download(url: str, path: Path, timeout: float) -> None:
    with https_client(timeout) as client, client.stream("GET", url) as response:
        response.raise_for_status()
        with path.open("wb") as file:
            for block in response.iter_bytes():
                file.write(block)
