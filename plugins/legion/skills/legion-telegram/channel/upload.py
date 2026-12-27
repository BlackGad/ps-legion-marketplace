import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from secrets import token_hex
from pathlib import Path

import httpx

BLOCK_BYTES = 128 * 1024


@dataclass
class Upload:
    item: dict
    path: Path

    async def send(self, client: httpx.AsyncClient, method: str, fields: dict) -> httpx.Response:
        boundary = token_hex(16)
        name = self.item["name"].replace('"', "%22") or "file"
        mime = self.item["type"].split(";")[0].strip()
        if not mime.isprintable() or not mime.isascii():
            mime = "application/octet-stream"
        start = "".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{json.dumps(value) if isinstance(value, dict) else value}\r\n' for key, value in fields.items())
        field = method.removeprefix("send").lower()
        start += f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{name}"\r\nContent-Type: {mime}\r\n\r\n'
        header = start.encode()
        end = f"\r\n--{boundary}--\r\n".encode()
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}", "Content-Length": str(len(header) + self.item["size"] + len(end))}

        async def blocks() -> AsyncIterator[bytes]:
            yield header
            with self.path.open("rb") as stream:
                while block := await asyncio.to_thread(stream.read, BLOCK_BYTES):
                    yield block
            yield end

        return await client.post(method, content=blocks(), headers=headers)
