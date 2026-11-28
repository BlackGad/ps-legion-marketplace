# HTTP transport for the self-update boundary tests and disposable playground.

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx


def install() -> None:
    original = httpx.Client.__init__

    def handle(request: httpx.Request) -> httpx.Response:
        version = os.environ.get("FAKE_STABLE_VERSION")
        if version and request.url.host == "raw.githubusercontent.com" and request.url.path.endswith("/stable/plugins/legion/plugin.json"):
            return httpx.Response(200, json={"name": "legion", "version": version})
        if request.url.host == "api.telegram.org" and request.url.path.endswith("/sendMessage"):
            output = Path(os.environ["FAKE_TELEGRAM_LOG"])
            output.write_text(json.dumps(parse_qs(request.content.decode())), encoding="utf-8")
            if os.environ.get("FAKE_TELEGRAM_FAIL"):
                return httpx.Response(503)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1, "chat": {"id": 1, "type": "private"}}})
        raise AssertionError("Unexpected request in the self-update fixture")

    def client(self: httpx.Client, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = httpx.MockTransport(handle)
        original(self, *args, **kwargs)

    httpx.Client.__init__ = client
