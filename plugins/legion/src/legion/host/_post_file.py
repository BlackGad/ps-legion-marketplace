import re
from collections.abc import Callable, Iterator
from contextlib import ExitStack

from starlette.requests import Request
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from legion.services.post.letters import BLOCK_BYTES, Attachment, Work

_MEDIA_TYPE = re.compile(r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+")
_RANGE = re.compile(r"bytes=([0-9]{0,20})-([0-9]{0,20})")


class PostFile(StreamingResponse):
    def __init__(self, attachment: Attachment, ranges: list[str], *, use_part_type: bool = False) -> None:
        self.stream = attachment.stream
        size = attachment.part.size
        headers = {"Accept-Ranges": "bytes"}
        start, stop, status = 0, size, 200
        if ranges:
            match = _RANGE.fullmatch(ranges[0]) if len(ranges) == 1 else None
            if match is not None and size:
                first, last = match.groups()
                if first:
                    start = int(first)
                    stop = min(size, int(last) + 1) if last else size
                elif last:
                    start = max(0, size - int(last))
                else:
                    match = None
            if not match or start >= stop:
                headers["Content-Range"] = f"bytes */{size}"
                stop, status = start, 416
            else:
                status = 206
                headers["Content-Range"] = f"bytes {start}-{stop - 1}/{size}"
        length = stop - start
        headers["Content-Length"] = str(length)
        chunks = self.chunks(start, length)
        content = attachment.part.checked_chunks(chunks) if status == 200 else chunks
        media_type = attachment.part.type if use_part_type and _MEDIA_TYPE.fullmatch(attachment.part.type) else "application/octet-stream"
        super().__init__(content, status_code=status, headers=headers, media_type=media_type)

    def chunks(self, start: int, length: int) -> Iterator[bytes]:
        if length:
            self.stream.seek(start)
            while length:
                chunk = self.stream.read(min(length, BLOCK_BYTES))
                if not chunk:
                    raise OSError("Post attachment became unreadable")
                length -= len(chunk)
                yield chunk

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.stream.close()


async def stream_file(request: Request, work: Work, open_file: Callable[[], Attachment], *, use_part_type: bool = False) -> PostFile:
    with ExitStack() as resources:

        def response() -> PostFile:
            attachment = open_file()
            resources.callback(attachment.stream.close)
            return PostFile(attachment, request.headers.getlist("range"), use_part_type=use_part_type)

        result = await work(response)
        resources.pop_all()
        return result
