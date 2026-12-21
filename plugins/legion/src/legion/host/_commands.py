import os
from collections.abc import Callable
from importlib.metadata import version
from typing import Optional

import httpx
from ps.service import Service, ServiceError, ServiceStatus

from legion.core._service_cli import LOGIN_ENABLED
from legion.host._host import (
    ALREADY_STOPPED,
    STOPPED,
    Host,
    Result,
)


LOGIN_LABELS = {
    ServiceStatus.REGISTERED: LOGIN_ENABLED,
    ServiceStatus.NOT_REGISTERED: "Start at login: disabled",
    ServiceStatus.OUTDATED: "Start at login: outdated",
    None: "Start at login: unavailable",
}


class HostCommands:
    def __init__(self, host: Host, service: Callable[[], Service]) -> None:
        self.host = host
        self.service = service

    def run(self) -> Result:
        return self.host.run(pid=os.getpid(), version=version("legion"))

    def status(self) -> Result:
        with httpx.Client(timeout=1, trust_env=False) as client:
            result = self.host.status(client)
        login_status = self._login_status()
        message = f"{result.message}\n{LOGIN_LABELS[login_status]}"
        if result.code == 1 and login_status is ServiceStatus.REGISTERED:
            message += "\nThe service may have been stopped or may have given up after repeated crashes. Run 'legion service register' to start it again."
        return Result(code=result.code, message=message)

    def _login_status(self) -> Optional[ServiceStatus]:
        try:
            return self.service().status()
        except (ServiceError, ValueError):
            return None

    def register(self) -> Result:
        self.host.paths.check()
        try:
            service = self.service()
            if self.host.lock.held():
                status = service.status()
                if status is ServiceStatus.REGISTERED:
                    return Result(code=0, message="skip: Legion service login entry (already registered)")
                if status is ServiceStatus.NOT_REGISTERED:
                    return Result(code=2, message="Stop the running Legion service before registering login start")
                stopped = self.stop()
                if stopped.code != 0:
                    return stopped
            service.register()
        except ValueError:
            return Result(code=2, message="The login manager cannot store the Legion service command. Check the home and Python paths.")
        except ServiceError:
            return Result(code=2, message="Legion service could not be registered to start at login")
        return Result(code=0, message="Legion service registered to start at login")

    def stop(self) -> Result:
        stopped = self._ask_host_to_stop()
        try:
            self.service().stop()
        except (ServiceError, ValueError):
            # A hand-started host can finish even without a usable login entry.
            if stopped.code != 0 or self._login_status() in (ServiceStatus.REGISTERED, ServiceStatus.OUTDATED):
                return Result(code=2, message="Legion service login stop could not be confirmed")
            return stopped
        failure = self._confirm_lock_is_free(stopped)
        if failure is not None:
            return failure
        if stopped is ALREADY_STOPPED and self._login_status() in (ServiceStatus.REGISTERED, ServiceStatus.OUTDATED):
            return Result(code=0, message="skip: Legion service (already stopped, any pending restart is cancelled)")
        return stopped if stopped.code == 0 else STOPPED

    def unregister(self) -> Result:
        stopped = self._ask_host_to_stop()
        try:
            removed = self.service().unregister()
        except (ServiceError, ValueError):
            if stopped is STOPPED:
                return Result(code=2, message="Legion service stopped but could not be removed from login start")
            return Result(code=2, message="Legion service could not be removed from login start")
        failure = self._confirm_lock_is_free(stopped)
        if failure is not None:
            return failure
        if removed:
            return Result(code=0, message="Legion service removed from login start")
        if stopped is STOPPED:
            return Result(code=0, message="Legion service stopped (login entry already removed)")
        return Result(code=0, message="skip: Legion service login entry (already removed)")

    def _ask_host_to_stop(self) -> Result:
        self.host.paths.check()
        with httpx.Client(timeout=1, trust_env=False) as client:
            return self.host.stop(client)

    def _confirm_lock_is_free(self, stopped: Result) -> Optional[Result]:
        if self.host.lock.held():
            return stopped if stopped.code != 0 else Result(code=2, message="Legion service did not stop in time")
        return None
