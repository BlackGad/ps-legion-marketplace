import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from secrets import token_hex
from typing import BinaryIO

import httpx
from legion.services.post import Part
from legion.services.post.skill import Delivery


@dataclass
class Upload:
    item: Part
    stream: BinaryIO

    async def send(self, client: httpx.AsyncClient, method: str, fields: dict) -> httpx.Response:
        boundary = token_hex(16)
        name = self.item.display_name.replace('"', "%22") or "file"
        mime = self.item.type.split(";")[0].strip()
        if not mime.isprintable() or not mime.isascii():
            mime = "application/octet-stream"
        start = "".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n' for key, value in fields.items())
        field = method.removeprefix("send").lower()
        start += f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{name}"\r\nContent-Type: {mime}\r\n\r\n'
        header = start.encode()
        end = f"\r\n--{boundary}--\r\n".encode()
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}", "Content-Length": str(len(header) + self.item.size + len(end))}
        await asyncio.to_thread(self.stream.seek, 0)

        async def blocks() -> AsyncIterator[bytes]:
            yield header
            while block := await asyncio.to_thread(self.stream.read, Delivery.block_bytes):
                yield block
            yield end

        return await client.post(method, content=blocks(), headers=headers)
