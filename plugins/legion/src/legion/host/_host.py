import logging
from collections.abc import Callable, Iterator
from contextlib import (
    ExitStack,
    contextmanager,
    suppress,
)
from datetime import UTC, datetime
from functools import partial
from logging.handlers import RotatingFileHandler
from secrets import token_hex

from filelock import Timeout as LockTimeout
from pydantic import SecretStr, ValidationError

from legion.core._service_contract import PortUnavailableError
from legion.core._settings_io import service_port
from legion.host._health import Health
from legion.host._result import STOPPED, Result
from legion.host._runner import Runner
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState


class Host:
    def __init__(self, folder: ServiceFolder, runner: Runner) -> None:
        self.folder = folder
        self.runner = runner

    def run(self, *, pid: int, version: str) -> Result:
        try:
            with self.runner.handle_interrupts():
                if not self.folder.prepare():
                    return Result(code=1, message="Legion service needs a directory owned by you and writable only by you")
                # A status or stop command can briefly hold the lock while probing it.
                with self.folder.acquire(timeout=1), self._logging() as log:

                    def ready(state: ServiceState) -> Callable[[], bool] | None:
                        publish_address = partial(self.folder.publish_address, state.address)
                        retry_address = None if publish_address() else publish_address
                        self.folder.publish(state)
                        log.info("Legion service started")
                        return retry_address

                    self.folder.remove()
                    try:
                        health = Health(pid=pid, started_at=datetime.now(UTC), version=version)
                        key = SecretStr(token_hex(32))

                        def make_state(port: int) -> ServiceState:
                            return ServiceState(port=port, health=health, key=key)

                        self.runner.serve(make_state, ready, service_port(self.folder.home))
                    except PortUnavailableError as error:
                        log.info("%s", error)
                        # A clean exit tells the login manager to leave the service stopped.
                        return Result(code=0, message=str(error))
                    finally:
                        self.folder.remove()
                    log.info("Legion service stopped")
        except LockTimeout:
            return Result(code=1, message="Legion service is already running")
        except (OSError, ValidationError):
            return Result(code=1, message="Legion service could not run")
        return STOPPED

    @contextmanager
    def _logging(self) -> Iterator[logging.Logger]:
        log = logging.getLogger("legion.host")
        with ExitStack() as scope:
            # The multipart parser's diagnostics can include bytes from a malformed request.
            parser_log = logging.getLogger("python_multipart.multipart")
            scope.callback(setattr, parser_log, "disabled", parser_log.disabled)
            parser_log.disabled = True
            with suppress(OSError):
                handler = RotatingFileHandler(self.folder.log, maxBytes=64 * 1024, backupCount=1, encoding="utf-8")
                handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
                scope.callback(handler.close)
                for target in (log, logging.getLogger("legion.post")):
                    scope.callback(target.removeHandler, handler)
                    scope.callback(target.setLevel, target.level)
                    target.addHandler(handler)
                    target.setLevel(logging.INFO)
            yield log
