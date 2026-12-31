import asyncio
import os
import sys
import threading
from pathlib import Path

# Isolated Python starts this folder as a script. Load its sibling package explicitly.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from channel import TelegramProgram


async def main() -> None:
    loop = asyncio.get_running_loop()
    lines: asyncio.Queue[bytes] = asyncio.Queue()
    source, output = sys.stdin.buffer, sys.stdout.buffer

    def read() -> None:
        while line := source.readline():
            loop.call_soon_threadsafe(lines.put_nowait, line)
        loop.call_soon_threadsafe(lines.put_nowait, b"")

    def write(line: bytes) -> None:
        output.write(line)
        output.flush()

    threading.Thread(target=read, daemon=True).start()
    await TelegramProgram(lines.get, write).run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except BaseException:
        # A daemon still in a pipe read must not hold the interpreter's stdio lock.
        os._exit(1)
