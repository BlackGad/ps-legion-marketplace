# Proofs use what files and states cannot show. They stay on this computer, use no quota and leave nothing that anyone can see.
import os
import shutil
import tempfile
import time
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4

import anyio
import httpx

import legion
from legion.core._launch_record import LAUNCH_ID, GuardianLaunch
from legion.core._launch_writer import publish_launch
from legion.core._home import same_path
from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import CommandTimeoutError, launch_environment, run_command
from legion.core._service_contract import MANUAL_RESTART
from legion.host._host_client import read_service
from legion.host._post_client import PostClient, post_http
from legion.services.installation._update import older_version
from legion.services.installation._uv_tool import bin_directory, bootstrap_recovery, find_uv
from legion.services.post.letters import PostError
from legion.services.status._legion import outdated_service
from legion.services.status._models import Proof

PROGRESS = "Testing Post, the start hook and Legion's tools..."
POST_SECONDS = 10
HOOK_SECONDS = 30
TOOLS_SECONDS = 60


# A known failure: a fixed sentence and the step that helps.
class _ProofError(Exception):
    def __init__(self, problem: str, fix: str) -> None:
        super().__init__(problem)
        self.fix = fix


def run_proofs(home: Path, command: str) -> list[Proof]:
    return [post_proof(home, command), hook_proof(command), tools_proof(command)]


def proof_line(proof: Proof) -> str:
    note = f". {proof.problem}." if proof.problem else ""
    return f"{proof.name}: works{note}" if proof.works else f"{proof.name}: {proof.problem}. {proof.fix}."


def post_proof(home: Path, command: str) -> Proof:
    return _proof("Post", lambda: _post(home, command), command)


def hook_proof(command: str) -> Proof:
    return _proof("Start hook", lambda: _hook(command), command)


def tools_proof(command: str) -> Proof:
    return _proof("Legion's tools", lambda: _tools(command), command)


def _again(command: str) -> str:
    return f"Try again with `{command} status --test`"


# No error's own text reaches the line: it can hold paths.
def _proof(name: str, check: Callable[[], str | None], command: str) -> Proof:
    try:
        note = check()
    except _ProofError as failure:
        return Proof(name=name, works=False, problem=str(failure), fix=failure.fix)
    except (TimeoutError, CommandTimeoutError):
        return Proof(name=name, works=False, problem="It did not answer in time", fix=_again(command))
    except Exception:  # A proof reports every failure and never stops the command.
        return Proof(name=name, works=False, problem="The test could not run", fix=_again(command))
    return Proof(name=name, works=True, problem=note)


def _post(home: Path, command: str) -> None:
    deadline = time.monotonic() + POST_SECONDS
    # A service that was just started needs a moment until it answers.
    while (reading := read_service(home)).service.state != "running" and time.monotonic() < deadline:
        time.sleep(0.2)
    if reading.service.state == "unknown":
        raise _ProofError("The Legion service does not answer", _again(command))
    if reading.service.state == "unavailable":
        # `legion install` cannot start a service where login start is unavailable.
        raise _ProofError("The Legion service is not running and cannot start at login here", "Start it in a terminal with the installed command")
    if reading.service.state != "running":
        raise _ProofError("The Legion service is not running", f"Run `{command} install`")
    if (left := deadline - time.monotonic()) <= 0:
        raise TimeoutError
    try:
        with post_http(left) as http, PostClient(http, home).request("POST", "/post/proof"):
            pass
    except PostError as error:
        if isinstance(error.__context__, httpx.TimeoutException):
            raise TimeoutError from None
        installed, running = version("legion"), reading.service.version
        if error.code == "missing":  # The running service does not have this test.
            fix = f"Run `{command} service register`" if reading.login_start_available else MANUAL_RESTART.rstrip(".")
            problem = outdated_service(installed, running) if older_version(running, installed) else "The running Legion service must be restarted for this test"
            raise _ProofError(problem, fix) from None
        if not reading.post_available:
            raise _ProofError("The service reports that Post is unavailable", f"Run `{command} status` to see why") from None
        raise _ProofError("The service could not write and read a test letter", _again(command)) from None


# A Guardian session in an empty home: the hook must answer with that session's call ID.
def _hook(command: str) -> None:
    if (uv := find_uv()) is None:
        raise _ProofError("uv was not found", bootstrap_recovery(updating=False).rstrip("."))
    with tempfile.TemporaryDirectory(prefix="legion-proof-", ignore_cleanup_errors=True) as folder:
        home = Path(folder)
        launch = GuardianLaunch("claude", "proof", uuid4().hex, "proof", home, session_id=uuid4().hex[:4])
        publish_launch(home, launch)
        env = {name: value for name, value in os.environ.items() if name not in ("LEGION_ROLE", "LEGION_TASK")}
        # The hook runs under a bare Python, as the coding tools start it, and finds only this release's code.
        env |= {LAUNCH_ID: launch.launch_id, "LEGION_HOME": folder, "PYTHONPATH": str(Path(legion.__file__).parents[1])}
        arguments = ["run", "--no-project", "--no-python-downloads", "--offline", "--quiet", "--python", ">=3.12", str(PLUGIN_ROOT / "hooks" / "session_start.py")]
        # A uv that is a .cmd file would read `>=3.12` as a redirect unless the runner quotes it.
        result = run_command(uv, arguments, timeout=HOOK_SECONDS, env=env, cwd=home)
    if result.timed_out:
        raise TimeoutError
    if result.exit_code and "No interpreter found" in result.error:
        raise _ProofError("uv found no Python 3.12 or newer", "Install Python 3.12 or newer")
    if result.exit_code or f"session {launch.call_id}." not in result.output:
        raise _ProofError("The start hook did not give the expected answer", f"Run `{command} install`")


# The installed command serves an empty home, so no setting, account or container engine of the owner is touched.
def _tools(command: str) -> str | None:
    from legion.mcp.proof import status_answers

    install = f"Run `{command} install`"
    # The launcher in uv's tool folder is the installed release, whatever PATH finds first.
    if (uv := find_uv()) is None or (folder := bin_directory(uv)) is None or (installed := shutil.which(str(folder / "legion"))) is None:
        raise _ProofError("No installed Legion command was found in uv's tool folder, so its tools were not tested", bootstrap_recovery(updating=False).rstrip("."))
    env = {name: value for name, value in launch_environment().items() if name not in (LAUNCH_ID, "LEGION_ROLE", "LEGION_TASK", "PYTHONPATH")}
    with tempfile.TemporaryDirectory(prefix="legion-proof-", ignore_cleanup_errors=True) as folder, open(os.devnull, "w", encoding="utf-8") as quiet:
        env["LEGION_HOME"] = folder
        try:
            answered = anyio.run(status_answers, [installed, "--home", folder, "mcp"], env, folder, TOOLS_SECONDS, quiet)
        except TimeoutError:
            raise
        except Exception:
            answered = False
    if not answered:
        raise _ProofError("The tools server did not start and answer", install)
    found = shutil.which("legion", path=launch_environment().get("PATH", ""))
    if found and not same_path(Path(found).parent, Path(installed).parent):
        return "Another `legion` comes first on PATH, so a terminal may run that one"
    return None
