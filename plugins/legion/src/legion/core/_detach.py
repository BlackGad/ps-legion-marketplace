"""Start a runner through a short-lived spawner that leaves the starter's tree."""

import json
import os
import subprocess
import sys
from collections.abc import Mapping
from contextlib import ExitStack
from pathlib import Path

import psutil


class DetachError(Exception):
    """The runner definitively did not start."""


def _flags() -> int:
    if sys.platform == "win32":
        return subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_BREAKAWAY_FROM_JOB
    return 0


def _launch_error(error: Exception, *, starting_process: bool) -> str:
    message = " ".join(str(error).splitlines())
    if starting_process and sys.platform == "win32" and getattr(error, "winerror", None) == 5:
        return f"this host does not let a run outlive it: {message}"
    return message


def spawn_detached(command: list[str], *, cwd: Path, stdin: Path | None, stdout: Path, stderr: Path, environment: Mapping[str, str]) -> psutil.Process | None:
    """Wait for the spawner's receipt, with None when the runner's identity is unreadable."""
    if not command:
        raise DetachError("runner command is empty")
    request = json.dumps([command, str(cwd), str(stdin) if stdin is not None else None, str(stdout), str(stderr), dict(environment)])
    try:
        spawner = subprocess.Popen(
            [sys.executable, "-I", "-m", "legion.core._detach"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=_flags(),
        )
    except (OSError, ValueError) as error:
        raise DetachError(_launch_error(error, starting_process=True)) from error

    # A lost receipt leaves the runner free to report its own identity.
    try:
        with spawner:
            receipt, _ = spawner.communicate(request.encode("ascii"))
    except OSError:
        return None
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
                receipt = f"failed {_launch_error(error, starting_process=True)}"
            else:
                receipt = f"started {runner.pid}"
    sys.stdout.buffer.write(receipt.encode("utf-8"))


if __name__ == "__main__":
    _spawn()
