# Share the wait and its cancellation boundary between admission and image preparation.

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from anyio import from_thread
from filelock import FileLock, Timeout


def _check_cancelled() -> bool:
    # Ordinary synchronous callers have no AnyIO worker scope.
    with suppress(RuntimeError):
        from_thread.check_cancelled()
    return False


@contextmanager
def wait_for_lock(path: Path, message: str, progress: Callable[[str], None] | None) -> Iterator[None]:
    lock = FileLock(path)
    waiting = False
    try:
        acquired = lock.acquire(timeout=0)
    except Timeout:
        waiting = True
        _check_cancelled()
        if progress is None:
            print(message, file=sys.stderr, flush=True)
        else:
            progress(message)
        acquired = lock.acquire(cancel_check=_check_cancelled)
    with acquired:
        # Cancellation can arrive between filelock's last poll and acquisition.
        if waiting:
            _check_cancelled()
        yield
