import os
import sys
from collections.abc import Callable
from importlib.metadata import version
from typing import Optional

import httpx
from ps.service import Service, ServiceError, ServiceStatus

from legion.core._run import CommandTimeoutError, run_command
from legion.core import _service_cli
from legion.host._host import (
    ALREADY_STOPPED,
    STOPPED,
    Host,
    Result,
)


LOGIN_LABELS = {
    ServiceStatus.REGISTERED: "enabled",
    ServiceStatus.NOT_REGISTERED: "disabled",
    ServiceStatus.OUTDATED: "outdated",
    None: "unavailable",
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
        message = f"{result.message}\nStart at login: {LOGIN_LABELS[login_status]}"
        if result.code == 1 and login_status is ServiceStatus.REGISTERED:
            message += f"\nThe service may have been stopped or may have given up after repeated crashes. Run `{_service_cli.register_hint(self.host.paths.home)}` to start it again."
        return Result(code=result.code, message=message)

    def _login_status(self) -> Optional[ServiceStatus]:
        try:
            return self.service().status()
        except (ServiceError, ValueError):
            return None

    def check(self) -> Result:
        self.host.paths.check()
        status = self._login_status()
        # ps.service reads the launch agent file even when the GUI domain is absent.
        if status is not None and sys.platform == "darwin":
            try:
                if run_command("/bin/launchctl", ["print", f"gui/{os.getuid()}"], timeout=5).exit_code:
                    status = None
            except (OSError, CommandTimeoutError):
                status = None
        if status is None:
            return Result(code=_service_cli.CHECK_UNAVAILABLE, message="Legion service login start is unavailable")
        if status is not ServiceStatus.OUTDATED and self.host.lock.held():
            return Result(code=_service_cli.CHECK_CURRENT, message="Legion service is running or starting")
        return Result(code=_service_cli.CHECK_REGISTER, message="Legion service registration would help")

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
