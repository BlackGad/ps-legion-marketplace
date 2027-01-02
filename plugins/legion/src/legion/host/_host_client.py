from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from re import fullmatch

import httpx
from filelock import Timeout as LockTimeout

from legion.core._service_contract import (
    CHECK,
    CHECK_CURRENT,
    CHECK_REGISTER,
    CHECK_UNAVAILABLE,
    COMMAND_FAILED,
    SHUTDOWN_SECONDS,
    PortUnavailableError,
    listen,
    register_hint,
)
from legion.core._settings_io import service_port
from legion.host._health import Health
from legion.host._result import ALREADY_STOPPED, STOPPED, Result
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.reports._limits_view import DashboardLimits
from legion.services.installation._update import installed_service_outdated
from legion.services.status._models import ServiceReading, ServiceStatus


class HostClient:
    def __init__(self, folder: ServiceFolder) -> None:
        self.folder = folder

    def health(self) -> Health | Result:
        stopped = Result(code=1, message="Legion service is not running")
        state = self._published_state(stopped)
        if isinstance(state, Result):
            return state
        try:
            with httpx.Client(timeout=1, trust_env=False) as client:
                response = client.get(f"http://{state.address}/status", headers={"Authorization": state.authorization})
                response.raise_for_status()
                return Health.model_validate_json(response.content)
        except (OSError, ValueError, httpx.HTTPError):
            return self._unanswered(stopped)

    def dashboard_limits(self) -> DashboardLimits | None:
        unavailable = DashboardLimits(failed=True)
        state = self._published_state(ALREADY_STOPPED)
        if isinstance(state, Result):
            return unavailable
        try:
            with httpx.Client(timeout=1, trust_env=False) as client:
                response = client.get(f"http://{state.address}/limits", headers={"Authorization": state.authorization})
                if response.status_code == 202:
                    return None
                response.raise_for_status()
                return DashboardLimits.model_validate_json(response.content)
        except (OSError, ValueError, httpx.HTTPError):
            return unavailable

    def _needs_service(self, what: str) -> Result:
        return Result(code=1, message=f"{what} needs the Legion service. Run `{register_hint(self.folder.home)}` to start it.")

    def dashboard_url(self) -> str | Result:
        stopped = self._needs_service("The dashboard")
        state = self._published_state(stopped)
        if isinstance(state, Result):
            return state
        base = f"http://{state.address}/dashboard"
        try:
            with httpx.Client(timeout=1, trust_env=False) as client:
                response = client.post(f"{base}/code", headers={"Authorization": state.authorization})
                response.raise_for_status()
                body = response.json()
            code = body.get("code") if isinstance(body, dict) else None
            if isinstance(code, str) and fullmatch(r"dc-[0-9a-f]{64}", code):
                return f"{base}#code={code}"
        except (OSError, ValueError, httpx.HTTPError):
            pass
        return self._unanswered(stopped)

    def page_url(self, path: str) -> str | Result:
        state = self._published_state(self._needs_service("This page"))
        return state if isinstance(state, Result) else f"http://{state.address}{path}"

    def status(self) -> Result:
        health = self.health()
        if isinstance(health, Result):
            return health
        post = "available" if health.post_available else "unavailable"
        lines = [f"Legion service is running since {health.started_at.isoformat()} (version {health.version}, PID {health.pid})", f"Post: {post}"]
        return Result(code=0, message="\n".join(lines))

    def port_problem(self) -> str | None:
        port = service_port(self.folder.home)
        try:
            if port is not None and self.folder.prepare():
                with self.folder.acquire(), listen(port):
                    pass
        except PortUnavailableError as error:
            return str(error)
        except (OSError, LockTimeout):
            pass
        return None

    def stop(self) -> Result:
        state = self._published_state(ALREADY_STOPPED)
        if isinstance(state, Result):
            return state
        try:
            with httpx.Client(timeout=1, trust_env=False) as client:
                response = client.post(f"http://{state.address}/stop", headers={"Authorization": state.authorization})
            response.raise_for_status()
            if response.status_code != 204:
                return self._unanswered(ALREADY_STOPPED)
            with self.folder.acquire(timeout=SHUTDOWN_SECONDS + 2):
                return STOPPED
        except LockTimeout:
            return Result(code=COMMAND_FAILED, message="Legion service did not stop in time")
        except (OSError, httpx.HTTPError):
            return self._unanswered(ALREADY_STOPPED)

    def _published_state(self, stopped: Result) -> ServiceState | Result:
        try:
            self.folder.check()
            if not self.folder.held():
                return stopped
        except OSError:
            return Result(code=COMMAND_FAILED, message="Legion service state is unavailable")
        try:
            return self.folder.read()
        except FileNotFoundError:
            return self._unanswered(stopped, "Legion service is starting. Try again.")
        except (OSError, ValueError):
            return self._unanswered(stopped)

    def _unanswered(self, stopped: Result, message: str = "Legion service is running but does not answer") -> Result:
        try:
            return Result(code=COMMAND_FAILED, message=message) if self.folder.held() else stopped
        except OSError:
            return Result(code=COMMAND_FAILED, message="Legion service state is unavailable")


def read_service(home: Path) -> ServiceReading:
    client = HostClient(ServiceFolder(home))
    health = client.health()
    if isinstance(health, Health):
        return ServiceReading(
            service=ServiceStatus(state="running", started_at=health.started_at, version=health.version),
            login_start_available=not installed_service_outdated(health.version, version("legion")) or _login_check(home).code != CHECK_UNAVAILABLE,
            post_available=health.post_available,
            post_error=health.post_error,
            channels=health.channels,
        )
    if health.code != 1:
        return ServiceReading(service=ServiceStatus(), message=health.message)
    if problem := client.port_problem():
        return ServiceReading(service=ServiceStatus(state="stopped"), message=problem, port_unavailable=True)

    registration = _login_check(home)
    if registration.code == CHECK_UNAVAILABLE:
        return ServiceReading(service=ServiceStatus(state="unavailable"))
    if registration.code == CHECK_REGISTER:
        return ServiceReading(service=ServiceStatus(state="stopped"), message=health.message)
    message = "Legion service is starting. Try again." if registration.code == CHECK_CURRENT else registration.message
    return ServiceReading(service=ServiceStatus(), message=message)


def _login_check(home: Path) -> Result:
    try:
        host = import_module("legion.host._container")
    except ModuleNotFoundError:
        return Result(code=CHECK_UNAVAILABLE, message="Legion service login start is unavailable")
    return host.execute(CHECK, home)
