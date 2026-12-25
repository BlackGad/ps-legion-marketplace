from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Generator,
)
from functools import partial
from zipfile import ZIP_STORED, ZipFile

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from legion.services.post import Part
from legion.services.post._attachment import Attachment
from legion.services.post._manifest import BLOCK_BYTES


class PostZip(StreamingResponse):
    def __init__(
        self,
        parts: dict[int, Part],
        attachment: Callable[[int, Part], Attachment],
        work: Callable[[Callable[[], bytes | None]], Awaitable[bytes | None]],
    ) -> None:
        self.buffer = bytearray()
        self.work = work
        self.chunks = self.archive(parts, attachment)
        super().__init__(self.stream_chunks(), media_type="application/zip")

    def write(self, data: bytes) -> int:
        self.buffer.extend(data)
        return len(data)

    # ZipFile writes to this unseekable sink. Each yield drains what it wrote.
    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.buffer.clear()

    def drain(self) -> bytes:
        data = bytes(self.buffer)
        self.buffer.clear()
        return data

    def archive(self, parts: dict[int, Part], attachment: Callable[[int, Part], Attachment]) -> Generator[bytes]:
        with ZipFile(self, "w", compression=ZIP_STORED) as archive:
            for index, part in parts.items():
                name = f"{part.part_id}~{index + 1}-{part.display_name}".encode()[:65535].decode(errors="ignore")
                with attachment(index, part).stream as source, archive.open(name, "w", force_zip64=True) as output:
                    yield self.drain()
                    chunks = iter(lambda: source.read(BLOCK_BYTES), b"")
                    for chunk in part.checked_chunks(chunks):
                        output.write(chunk)
                        yield self.drain()
                yield self.drain()
        yield self.drain()

    async def stream_chunks(self) -> AsyncIterator[bytes]:
        while (chunk := await self.work(partial(next, self.chunks, None))) is not None:
            yield chunk

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.work(self.chunks.close)
            self.close()
