import asyncio
from collections.abc import Callable
from concurrent.futures import Future
from threading import Thread
from time import monotonic

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.key_binding import KeyPressEvent


def start_read[T](load: Callable[[], T], result: Future[T]) -> None:
    def read() -> None:
        try:
            result.set_result(load())
        except Exception as error:
            result.set_exception(error)

    result.set_running_or_notify_cancel()
    Thread(target=read, daemon=True).start()


class PageReload[T]:
    def __init__(self, load: Callable[[], T] | None, publish: Callable[[T], None], interval: float | None, *, initial: bool) -> None:
        self.load = load
        self.publish = publish
        self.interval = interval
        self.attempted = not initial
        self.pending: Future[T] | None = None
        self.requested = False
        self.failed = False
        self.elapsed = 0.0
        self.pause: asyncio.Task[None] | None = None

    @property
    def loading(self) -> bool:
        return self.pending is not None and (self.interval is None or not self.attempted)

    def request(self, _event: KeyPressEvent | None = None) -> None:
        if self.load is None:
            return
        if self.pending is not None:
            self.requested = True
            return
        if self.pause is not None:
            self.pause.cancel()
            self.pause = None
        app = get_app()
        result: Future[T] = Future()
        self.pending = result
        result.add_done_callback(lambda _: app.invalidate() if app.is_running and not app.is_done else None)
        load = self.load

        def timed_load() -> T:
            started = monotonic()
            try:
                return load()
            finally:
                self.elapsed = monotonic() - started

        start_read(timed_load if self.interval is not None else load, result)
        if self.loading:
            app.invalidate()

    def watch[R](self, app: Application[R]) -> None:
        app.before_render += self._finish
        if self.interval is not None and self.attempted:
            # The page opened with fresh data.
            self.pause = app.create_background_task(self._after_pause(self.interval))
        else:
            self.request()

    def _finish[R](self, app: Application[R]) -> None:
        if app.is_done or self.pending is None or not self.pending.done():
            return
        result, self.pending = self.pending, None
        self.attempted = True
        self.failed = result.exception() is not None
        if not self.failed:
            self.publish(result.result())
        if self.requested:
            self.requested = False
            self.request()
        elif self.interval is not None:
            self.pause = app.create_background_task(self._after_pause(max(self.interval, 10 * self.elapsed)))

    async def _after_pause(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
        self.pause = None
        if not get_app().is_done:
            self.request()
