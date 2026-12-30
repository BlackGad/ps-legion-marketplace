import os
from collections.abc import Callable
from importlib.metadata import version
from time import monotonic, sleep
from typing import Optional

from ps.service import Service, ServiceError, ServiceStatus

from legion.core import _service_contract
from legion.host._host import Host
from legion.host._health import Health
from legion.host._host_client import HostClient
from legion.host._result import ALREADY_STOPPED, STOPPED, Result
from legion.host._service_folder import ServiceFolder
from legion.services.installation._update import installed_service_outdated


LOGIN_LABELS = {
    ServiceStatus.REGISTERED: "enabled",
    ServiceStatus.NOT_REGISTERED: "disabled",
    ServiceStatus.OUTDATED: "outdated",
    None: "unavailable",
}


class HostCommands:
    def __init__(self, host: Host, client: HostClient, folder: ServiceFolder, service: Callable[[], Service]) -> None:
        self.host = host
        self.client = client
        self.folder = folder
        self.service = service

    def run(self) -> Result:
        return self.host.run(pid=os.getpid(), version=version("legion"))

    def status(self) -> Result:
        result = self.client.status()
        login_status = self._login_status()
        message = f"{result.message}\nStart at login: {LOGIN_LABELS[login_status]}"
        if result.code == 1 and login_status is ServiceStatus.REGISTERED:
            message += f"\nThe service may have been stopped or may have given up after repeated crashes. Run `{_service_contract.register_hint(self.folder.home)}` to start it again."
        return Result(code=1 if result.code == _service_contract.PORT_UNAVAILABLE else result.code, message=message)

    def _login_status(self) -> Optional[ServiceStatus]:
        try:
            return self.service().status()
        except (ServiceError, ValueError):
            return None

    def check(self) -> Result:
        self.folder.check()
        status = self._login_status()
        if status is None:
            return Result(code=_service_contract.CHECK_UNAVAILABLE, message="Legion service login start is unavailable")
        if status is not ServiceStatus.OUTDATED and self.folder.held():
            return Result(code=_service_contract.CHECK_CURRENT, message="Legion service is running or starting")
        return Result(code=_service_contract.CHECK_REGISTER, message="Legion service registration would help")

    def register(self) -> Result:
        self.folder.check()
        failure_code = _service_contract.CHECK_UNAVAILABLE
        try:
            service = self.service()
            status = service.status()
            failure_code = _service_contract.COMMAND_FAILED
            restart = status is ServiceStatus.OUTDATED
            if self.folder.held() and not restart:
                if status in (ServiceStatus.REGISTERED, ServiceStatus.NOT_REGISTERED):
                    health = self.client.health()
                    restart = isinstance(health, Health) and installed_service_outdated(health.version, version("legion"))
                if not restart and status is ServiceStatus.REGISTERED:
                    return Result(code=0, message="skip: Legion service login entry (already registered)")
                if not restart and status is ServiceStatus.NOT_REGISTERED:
                    return Result(code=_service_contract.COMMAND_FAILED, message="Stop the running Legion service before registering login start")
            if restart:
                stopped = self.client.stop() if status is ServiceStatus.NOT_REGISTERED else self._stop_login(service)
                if stopped.code != 0:
                    return stopped
            if problem := self.client.port_problem():
                return problem
            service.register()
        except ValueError:
            return Result(code=failure_code, message="The login manager cannot store the Legion service command. Check the home and Python paths.")
        except ServiceError:
            if failure_code == _service_contract.CHECK_UNAVAILABLE and isinstance(health := self.client.health(), Health) and installed_service_outdated(health.version, version("legion")):
                return Result(code=failure_code, message=_service_contract.MANUAL_RESTART)
            return Result(code=failure_code, message="Legion service could not be registered to start at login")
        return Result(code=0, message="Legion service registered to start at login")

    def restart_port(self) -> Result:
        unconfirmed = Result(code=_service_contract.COMMAND_FAILED, message=_service_contract.PORT_UNCONFIRMED)
        status = self._login_status()
        if status is ServiceStatus.NOT_REGISTERED or (status is None and self.folder.held()):
            return Result(code=0, message=_service_contract.MANUAL_RESTART)
        if status is None or self._stop_login().code:
            return unconfirmed
        started = self.register()
        if started.code:
            return started if started.code == _service_contract.PORT_UNAVAILABLE else unconfirmed
        deadline = monotonic() + 5
        while monotonic() < deadline:
            health = self.client.health()
            if isinstance(health, Health):
                return Result(code=0, message=f"Legion restarted on port {self.folder.read().port}.")
            if health.code == _service_contract.PORT_UNAVAILABLE:
                return health
            sleep(0.1)
        return unconfirmed

    def stop(self) -> Result:
        self.folder.check()
        if self._login_status() not in (ServiceStatus.REGISTERED, ServiceStatus.OUTDATED):
            return self.client.stop()
        return self._stop_login()

    def _stop_login(self, service: Optional[Service] = None) -> Result:
        was_running = self.folder.held()
        try:
            (service if service is not None else self.service()).stop()
        except (ServiceError, ValueError):
            return Result(code=_service_contract.COMMAND_FAILED, message="Legion service login stop could not be confirmed")
        stopped = self._confirm_stopped(was_running)
        if stopped is ALREADY_STOPPED:
            return Result(code=0, message="skip: Legion service (already stopped, any pending restart is cancelled)")
        return stopped

    def unregister(self) -> Result:
        self.folder.check()
        status = self._login_status()
        if status is None:
            return Result(code=_service_contract.COMMAND_FAILED, message="Legion service could not be removed from login start")
        if status is ServiceStatus.NOT_REGISTERED:
            stopped = self.client.stop()
        else:
            was_running = self.folder.held()
            try:
                removed = self.service().unregister()
            except (ServiceError, ValueError):
                if was_running and not self.folder.held():
                    return Result(code=_service_contract.COMMAND_FAILED, message="Legion service stopped but could not be removed from login start")
                return Result(code=_service_contract.COMMAND_FAILED, message="Legion service could not be removed from login start")
            stopped = self._confirm_stopped(was_running)
            if stopped.code == 0 and removed:
                return Result(code=0, message="Legion service removed from login start")
        if stopped.code != 0:
            return stopped
        if stopped is STOPPED:
            return Result(code=0, message="Legion service stopped (login entry already removed)")
        return Result(code=0, message="skip: Legion service login entry (already removed)")

    def _confirm_stopped(self, was_running: bool) -> Result:
        if self.folder.held():
            return Result(code=_service_contract.COMMAND_FAILED, message="Legion service did not stop in time")
        return STOPPED if was_running else ALREADY_STOPPED
