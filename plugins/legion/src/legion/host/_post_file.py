import os
import re
from collections.abc import Iterator
from typing import BinaryIO

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send


_BLOCK_BYTES = 128 * 1024
_RANGE = re.compile(r"bytes=([0-9]{0,20})-([0-9]{0,20})")


class PostFile(StreamingResponse):
    def __init__(self, stream: BinaryIO, ranges: list[str]) -> None:
        self.stream = stream
        try:
            size = os.fstat(stream.fileno()).st_size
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
            super().__init__(self.chunks(start, length), status_code=status, headers=headers, media_type="application/octet-stream")
        except BaseException:
            stream.close()
            raise

    def chunks(self, start: int, length: int) -> Iterator[bytes]:
        if length:
            self.stream.seek(start)
            while length:
                chunk = self.stream.read(min(length, _BLOCK_BYTES))
                if not chunk:
                    raise OSError("Post attachment became unreadable")
                length -= len(chunk)
                yield chunk

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.stream.close()
