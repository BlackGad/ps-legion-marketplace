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

from legion.services.post._attachment import Attachment
from legion.services.post._outgoing import PackedPart


class PostZip(StreamingResponse):
    def __init__(
        self,
        parts: list[PackedPart],
        attachment: Callable[[PackedPart], Attachment],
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

    def archive(self, parts: list[PackedPart], attachment: Callable[[PackedPart], Attachment]) -> Generator[bytes]:
        with ZipFile(self, "w", compression=ZIP_STORED) as archive:
            for item in parts:
                part = item.part
                name = f"{part.part_id}-{part.display_name}".encode()[:65535].decode(errors="ignore")
                with attachment(item).stream as source, archive.open(name, "w", force_zip64=True) as output:
                    yield self.drain()
                    chunks = iter(lambda: source.read(128 * 1024), b"")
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
