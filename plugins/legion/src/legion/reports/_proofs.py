# Proofs use what files and states cannot show. They stay on this computer, use no quota and touch no real session.
import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import anyio

import legion
from legion.core._launch_record import LAUNCH_ID
from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import CommandTimeoutError, run_command
from legion.hook._hook import MEMBER
from legion.host._host_client import read_service
from legion.host._post_client import PostClient, post_http
from legion.services.status._models import Proof

PROGRESS = "Testing Post, the start hook and Legion's tools..."
POST_SECONDS = 10
HOOK_SECONDS = 30
TOOLS_SECONDS = 60


class _ProofError(Exception):
    pass


def run_proofs(home: Path, command: str) -> list[Proof]:
    fix = f"Run `{command} install`"
    return [
        _proof("Post", lambda: _post(home), fix),
        _proof("Start hook", _hook, fix),
        _proof("Legion's tools", lambda: _tools(home), fix),
    ]


def proof_line(proof: Proof) -> str:
    return f"{proof.name}: works" if proof.works else f"{proof.name}: {proof.problem}. {proof.fix}."


def _proof(name: str, check: Callable[[], None], fix: str) -> Proof:
    try:
        check()
    except (TimeoutError, CommandTimeoutError):
        problem = "It did not answer in time"
    except Exception as error:  # A proof reports every failure and never stops the command.
        problem = " ".join(str(error).split()).rstrip(".") or type(error).__name__
    else:
        return Proof(name=name, works=True)
    return Proof(name=name, works=False, problem=problem, fix=fix)


def _post(home: Path) -> None:
    if read_service(home).service.state != "running":
        raise _ProofError("The Legion service is not running")
    with post_http(POST_SECONDS) as http, PostClient(http, home).request("POST", "/post/proof"):
        pass


def _hook() -> None:
    if (uv := shutil.which("uv")) is None:
        raise _ProofError("uv was not found")
    # The hook runs under a bare Python, as the coding tools start it. It finds this release's code on PYTHONPATH.
    code = str(Path(legion.__file__).parents[1])
    env = {name: value for name, value in os.environ.items() if name != LAUNCH_ID}
    env |= {"LEGION_ROLE": "member", "PYTHONPATH": os.pathsep.join(filter(None, [env.get("PYTHONPATH"), code]))}
    arguments = ["run", "--no-project", "--no-python-downloads", "--offline", "--quiet", "--python", ">=3.12", str(PLUGIN_ROOT / "hooks" / "session_start.py"), "--format", "text"]
    # A uv that is a .cmd file would read `>=3.12` as a redirect unless the runner quotes it.
    result = run_command(uv, arguments, timeout=HOOK_SECONDS, env=env)
    if result.timed_out:
        raise TimeoutError
    # Only the first sentence: during an update this code can be older than the hook.
    if result.exit_code or not result.output.startswith(MEMBER.partition(".")[0]):
        raise _ProofError("The start hook did not give the expected answer")


def _tools(home: Path) -> None:
    from legion.mcp.proof import status_answers

    # A member session gets no tools, and a launch ID would tie the server to a real session.
    env = {name: value for name, value in os.environ.items() if name not in (LAUNCH_ID, "LEGION_ROLE", "LEGION_TASK")}
    with open(os.devnull, "w", encoding="utf-8") as quiet:
        if not anyio.run(status_answers, [sys.executable, "-m", "legion.cli", "--home", str(home), "mcp"], env, TOOLS_SECONDS, quiet):
            raise _ProofError("The tools server did not answer `status`")
