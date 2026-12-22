import re
from collections.abc import AsyncGenerator

from fastapi import HTTPException, Request
from python_multipart.multipart import parse_options_header
from starlette.datastructures import FormData
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from legion.services.post._part import MAX_FILES, MAX_PACK_BYTES


MAX_REQUEST_BYTES = MAX_PACK_BYTES + 64 * 1024
_BOUNDARY = re.compile(rb"[a-zA-Z0-9'()+_,./:=? -]{0,69}[a-zA-Z0-9'()+_,./:=?-]")


class PostForm(MultiPartParser):
    # The door caps both body size and concurrent forms. Only Post writes attachment bytes to disk.
    spool_max_size = MAX_REQUEST_BYTES

    def __init__(self, request: Request) -> None:
        super().__init__(request.headers, self._bounded_body(request), max_files=MAX_FILES, max_fields=1, max_part_size=MAX_PACK_BYTES)
        self.complete = False
        self.header_bytes = 0

    @staticmethod
    async def _bounded_body(request: Request) -> AsyncGenerator[bytes, None]:
        received = 0
        async for chunk in request.stream():
            received += len(chunk)
            if received > MAX_REQUEST_BYTES:
                raise HTTPException(413, "Post request is too large")
            yield chunk

    async def parse(self) -> FormData:
        types = self.headers.getlist("content-type")
        if len(types) != 1 or len(types[0]) > 256 or "content-encoding" in self.headers:
            raise HTTPException(400, "Post needs a multipart form with a valid boundary")
        media, options = parse_options_header(types[0])
        if media.lower() != b"multipart/form-data" or not _BOUNDARY.fullmatch(options.get(b"boundary", b"")) or options.get(b"charset", b"utf-8").lower() != b"utf-8":
            raise HTTPException(400, "Post needs a multipart form with a valid boundary")
        lengths = self.headers.getlist("content-length")
        if lengths:
            if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,20}", lengths[0]) or "transfer-encoding" in self.headers:
                raise HTTPException(400, "Post needs a valid Content-Length")
            if int(lengths[0]) > MAX_REQUEST_BYTES:
                raise HTTPException(413, "Post request is too large")
        try:
            form = await super().parse()
        except (MultiPartException, ClientDisconnect):
            raise HTTPException(400, "Invalid Post multipart form") from None
        if not self.complete:
            await form.close()
            raise HTTPException(400, "Incomplete Post multipart form")
        return form

    def on_part_begin(self) -> None:
        self.header_bytes = 0
        super().on_part_begin()

    def _count_header(self, size: int) -> None:
        self.header_bytes += size
        if self.header_bytes > 4096:
            raise MultiPartException("Post part headers are too large")

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        self._count_header(end - start)
        super().on_header_field(data, start, end)

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        self._count_header(end - start)
        super().on_header_value(data, start, end)

    def on_header_end(self) -> None:
        self._count_header(3)
        super().on_header_end()

    def on_end(self) -> None:
        self.complete = True
