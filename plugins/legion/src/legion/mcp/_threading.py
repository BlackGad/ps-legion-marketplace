from collections.abc import Callable

import anyio


async def finish_in_thread[T](operation: Callable[[], T]) -> T:
    try:
        return await anyio.to_thread.run_sync(operation, abandon_on_cancel=False)
    finally:
        # The operation must finish, but the SDK already answered a cancelled request.
        await anyio.lowlevel.checkpoint_if_cancelled()
