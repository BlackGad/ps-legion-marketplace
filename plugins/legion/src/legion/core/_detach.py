# Start a runner through a short-lived spawner that leaves the starter's tree.

import json
import os
import subprocess
import sys
import threading
from collections.abc import Mapping
from contextlib import ExitStack
from pathlib import Path

import psutil


# The runner definitively did not start.
class DetachError(Exception):
    # The runner definitively did not start.
    pass


def _flags() -> int:
    if sys.platform == "win32":
        return subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_BREAKAWAY_FROM_JOB
    return 0


def _launch_error(error: Exception, *, starting_process: bool) -> str:
    message = " ".join(str(error).splitlines())
    if starting_process and sys.platform == "win32" and getattr(error, "winerror", None) == 5:
        return f"this host does not let a run outlive it: {message}"
    return message


# Wait up to 10 seconds for the spawner's receipt and return its process or None.
# In a Windows virtual environment, the process may be the interpreter launcher.
# The runner records its own identity at claim.
def spawn_detached(command: list[str], *, cwd: Path, stdin: Path | None, stdout: Path, stderr: Path, environment: Mapping[str, str]) -> psutil.Process | None:
    # Wait up to 10 seconds for the spawner's receipt and return its process or None.
    # In a Windows virtual environment, the returned process may be the interpreter
    # launcher. The runner records its own identity at claim.
    if not command:
        raise DetachError("runner command is empty")
    request = json.dumps([command, str(cwd), str(stdin) if stdin is not None else None, str(stdout), str(stderr), dict(environment)])
    try:
        spawner = subprocess.Popen(
            [sys.executable, "-I", "-m", "legion.core._detach"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            creationflags=_flags(),
        )
    except (OSError, ValueError) as error:
        raise DetachError(_launch_error(error, starting_process=True)) from error

    # Windows can block while writing the request before communicate checks its timeout.
    # Let the exchange finish in the background if the caller has to return first.
    received: list[tuple[bytes, bytes]] = []

    def read_receipt() -> None:
        try:
            with spawner:
                result = spawner.communicate(request.encode("ascii"))
        except OSError:
            return
        received.append(result)

    reader = threading.Thread(target=read_receipt, daemon=True)
    reader.start()
    reader.join(10)
    if reader.is_alive() or not received:
        return None
    receipt, errors = received[0]
    kind, _, value = receipt.decode("utf-8", errors="replace").strip().partition(" ")
    if kind == "failed":
        raise DetachError(value)
    if kind == "started":
        try:
            identity = psutil.Process(int(value))
            identity.create_time()
            return identity
        except (ValueError, psutil.Error):
            pass
    if not kind and (spawner.returncode or 0) > 0 and (lines := errors.decode("utf-8", errors="replace").strip().splitlines()):
        raise DetachError(lines[-1].strip())
    return None


def _spawn() -> None:
    command, cwd, stdin, stdout, stderr, environment = json.load(sys.stdin)
    with ExitStack() as streams:
        try:
            source = streams.enter_context(open(stdin or os.devnull, "rb"))
            output = streams.enter_context(open(stdout, "ab"))
            errors = streams.enter_context(open(stderr, "ab"))
        except (OSError, ValueError) as error:
            receipt = f"failed {_launch_error(error, starting_process=False)}"
        else:
            try:
                runner = subprocess.Popen(
                    command,
                    cwd=cwd,
                    stdin=source,
                    stdout=output,
                    stderr=errors,
                    env=environment,
                    close_fds=True,
                    creationflags=_flags(),
                    start_new_session=sys.platform != "win32",
                )
            except (OSError, ValueError) as error:
                receipt = f"failed {_launch_error(error, starting_process=False)}"
            else:
                receipt = f"started {runner.pid}"
    sys.stdout.buffer.write(receipt.encode("utf-8"))


if __name__ == "__main__":
    _spawn()
