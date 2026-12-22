import httpx
from filelock import Timeout as LockTimeout

from legion.core._service_contract import COMMAND_FAILED
from legion.host._health import Health
from legion.host._result import ALREADY_STOPPED, STOPPED, Result
from legion.host._server import SHUTDOWN_SECONDS
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState


class HostClient:
    def __init__(self, folder: ServiceFolder) -> None:
        self.folder = folder

    def status(self) -> Result:
        with httpx.Client(timeout=1, trust_env=False) as client:
            stopped = Result(code=1, message="Legion service is not running")
            state = self._published_state(stopped)
            if isinstance(state, Result):
                return state
            try:
                response = client.get(f"http://{state.address}/status", headers={"Authorization": state.authorization})
                response.raise_for_status()
                health = Health.model_validate_json(response.content)
            except (OSError, ValueError, httpx.HTTPError):
                return self._unanswered(stopped)
        post = "available" if health.post_available else "unavailable"
        return Result(code=0, message=f"Legion service is running since {health.started_at.isoformat()} (version {health.version}, PID {health.pid})\nPost: {post}")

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
