# Reserve a dispatch the way admission will: every field the request record carries.
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

from legion.cli import main
from legion.services.dispatch import _journal


def reserve(
    home: Path,
    id: str = "task-1",
    *,
    account: str = "claude-a",
    repo: Path | None = None,
    expected: int | None = None,
    launch_id: str = "",
    requested_at: float | None = None,
    claim_seconds: float = 60,
    launch: dict[str, object] | None = None,
) -> bool:
    worktree = home / "wt"
    temp = worktree / ".legion" / "temp"
    return _journal.reserve(
        home,
        id,
        repo=str(repo if repo is not None else home / "repo"),
        worktree=str(worktree),
        worktree_key="wt",
        brief=str(temp / "brief.md"),
        task="Task 4 · Journal",
        report=str(temp / "report.md"),
        stdout=str(temp / "report.md.stdout.md"),
        log=str(temp / "report.md.log"),
        fallback=str(temp / "report.md.last.md"),
        temp=str(temp),
        account=account,
        tool="claude",
        model=None,
        mode="build",
        caller="guardian-a",
        launch_id=launch_id,
        expected_minutes=expected,
        requested_at=requested_at,
        claim_seconds=claim_seconds,
        launch=launch,
    )


# Run the real MCP server with one external I/O failure or a replacement planner.
def serve(home: Path, action: str, value: str) -> None:
    real_run = subprocess.run
    real_popen = subprocess.Popen.__init__
    real_open = Path.open

    def planner(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        if str(command[-1]).endswith("plan.py"):
            assert command[1:4] == ["-I", "-X", "utf8"]
            expected = {"SYSTEMROOT": os.environ["SYSTEMROOT"]} if sys.platform == "win32" and "SYSTEMROOT" in os.environ else {}
            assert kwargs["env"] == expected
            command = [*command[:-1], value]
        return real_run(command, **kwargs)

    def spawner(process: subprocess.Popen[Any], command: list[str], *args: Any, **kwargs: Any) -> None:
        if command[1:] == ["-I", "-m", "legion.core._detach"]:
            command = [sys.executable, "-I", "-c", f"import sys; sys.stdin.buffer.read(); print({value!r})"]
        real_popen(process, command, *args, **kwargs)

    def open_output(path: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if mode == "xb" and path == Path(value):
            raise FileExistsError(path)
        return real_open(path, mode, *args, **kwargs)

    external = {
        "planner": patch.object(subprocess, "run", planner),
        "spawner": patch.object(subprocess.Popen, "__init__", spawner),
        "deny-open": patch.object(Path, "open", open_output),
    }
    with external[action]:
        main(["--home", str(home), "mcp"])


if __name__ == "__main__":
    serve(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
