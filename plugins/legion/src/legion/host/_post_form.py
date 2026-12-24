import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager, ExitStack
from functools import partial

from fastapi import Request
from pydantic import ValidationError
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.requests import ClientDisconnect

from legion.host._post_submission import PostSubmission
from legion.services.post import PostError, Upload


_BOUNDARY = re.compile(rb"[a-zA-Z0-9'()+_,./:=? -]{0,69}[a-zA-Z0-9'()+_,./:=?-]")
_PART_HEADERS_BYTES = 16 * 1024
_BLOCK_BYTES = 128 * 1024
_PARSER_LOG = logging.getLogger("legion.post.multipart")
_PARSER_LOG.setLevel(logging.CRITICAL + 1)


class PostForm:
    def __init__(self, request: Request, begin: Callable[[PostSubmission], AbstractContextManager[Upload]]) -> None:
        self.request = request
        self.begin = begin
        self.resources = ExitStack()
        self.upload: Upload | None = None
        self.metadata = bytearray()
        self.headers: dict[bytes, bytes] = {}
        self.field = bytearray()
        self.value = bytearray()
        self.header_bytes = 0
        self.ended = False
        self.received = 0

    async def parse(
        self,
        work: Callable[[Callable[[], object]], Awaitable[object]],
        verify: Callable[[], None],
    ) -> str:
        boundary = self.boundary()
        length = self.length()
        parser = MultipartParser(
            boundary,
            {
                "on_part_begin": self.part_begin,
                "on_header_field": self.header_field,
                "on_header_value": self.header_value,
                "on_header_end": self.header_end,
                "on_headers_finished": self.headers_finished,
                "on_part_data": self.part_data,
                "on_part_end": self.part_end,
                "on_end": self.end,
            },
        )
        parser.logger = _PARSER_LOG

        def accept() -> None:
            verify()
            self.resources.close()

        try:
            async for chunk in self.request.stream():
                self.received += len(chunk)
                for offset in range(0, len(chunk), _BLOCK_BYTES):
                    await work(partial(parser.write, chunk[offset : offset + _BLOCK_BYTES]))
            if not self.ended or self.upload is None or (length is not None and length != self.received):
                raise PostError("Incomplete Post multipart form")
            await work(accept)
        except BaseException as error:
            await work(partial(self.resources.__exit__, type(error), error, error.__traceback__))
            if isinstance(error, (MultipartParseError, ClientDisconnect)):
                raise PostError("Invalid Post multipart form") from None
            raise
        assert self.upload.letter_id is not None
        return self.upload.letter_id

    def boundary(self) -> bytes:
        types = self.request.headers.getlist("content-type")
        if len(types) == 1 and len(types[0]) <= 256 and "content-encoding" not in self.request.headers:
            media, options = parse_options_header(types[0])
            boundary = options.get(b"boundary", b"")
            if media.lower() == b"multipart/form-data" and _BOUNDARY.fullmatch(boundary) and options.get(b"charset", b"utf-8").lower() == b"utf-8":
                return boundary
        raise PostError("Post needs a multipart form with a valid boundary")

    def length(self) -> int | None:
        lengths = self.request.headers.getlist("content-length")
        if not lengths:
            return None
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,20}", lengths[0]) or "transfer-encoding" in self.request.headers:
            raise PostError("Post needs a valid Content-Length")
        return int(lengths[0])

    def part_begin(self) -> None:
        self.headers.clear()
        self.header_bytes = 0

    def add_header_bytes(self, target: bytearray, data: bytes, start: int, end: int) -> None:
        self.header_bytes += end - start
        if self.header_bytes > _PART_HEADERS_BYTES:
            raise PostError("Post multipart headers are too large")
        target.extend(data[start:end])

    def header_field(self, data: bytes, start: int, end: int) -> None:
        self.add_header_bytes(self.field, data, start, end)

    def header_value(self, data: bytes, start: int, end: int) -> None:
        self.add_header_bytes(self.value, data, start, end)

    def header_end(self) -> None:
        field = bytes(self.field).lower()
        if field in self.headers:
            raise PostError("Post multipart header is repeated")
        self.headers[field] = bytes(self.value)
        self.field.clear()
        self.value.clear()

    def headers_finished(self) -> None:
        disposition, options = parse_options_header(self.headers.get(b"content-disposition", b""))
        name = options.get(b"name", b"")
        if disposition != b"form-data" or b"content-transfer-encoding" in self.headers:
            raise PostError("Invalid Post multipart part")
        if self.upload is None:
            if name != b"metadata" or b"filename" in options:
                raise PostError("Post metadata must be the first part")
            return
        if b"filename" not in options or not name.isascii():
            raise PostError("Invalid Post attachment field")
        self.upload.start(name.decode("ascii"))

    def part_data(self, data: bytes, start: int, end: int) -> None:
        if self.upload is None:
            self.metadata.extend(data[start:end])
        else:
            self.upload.write(data[start:end])

    def part_end(self) -> None:
        if self.upload is not None:
            self.upload.end()
            return
        try:
            submission = PostSubmission.model_validate_json(self.metadata)
        except ValidationError:
            raise PostError("Invalid Post metadata") from None
        self.metadata.clear()
        self.upload = self.resources.enter_context(self.begin(submission))

    def end(self) -> None:
        self.ended = True
