# Stage private inputs and run a member only after checking the actual container.

import json
import os
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import IO, TypedDict

from filelock import Timeout

from legion.core import _home, _stop_event
from legion.core._detach import DetachError, spawn_detached
from legion.services.dispatch import _contained, _contained_git, _journal
from legion.services.dispatch._contained import GUEST_USER
from legion.services.dispatch._contained_engine import (
    GUEST_ACCOUNT,
    GUEST_BRIEF,
    GUEST_OUT,
    GUEST_REPO,
    GUEST_TOOLS,
    Mount,
    Owner,
    RecordedLaunch,
    UP_RESULT,
    UP_SECONDS,
    verify,
)
from legion.services.dispatch._security import SecurityError

MAX_REPORT_BYTES = 8 * 1024 * 1024
# Allow for the engine check, the timed startup and process teardown.
UP_WAIT_SECONDS = _contained.CHECK_SECONDS + UP_SECONDS + 15


class RecordedRequest(TypedDict):
    worktree: str
    temp: str
    brief: str
    tool: str
    report: str
    stdout: str
    fallback: str


def _copy(source: Path, source_root: Path, destination: Path, destination_root: Path, *, optional: bool = False) -> None:
    for path, root in ((source, source_root), (destination, destination_root)):
        if not _home.owner_path_safe(path, root):
            raise SecurityError(_home.link_refusal(path))
    try:
        info = source.lstat()
    except FileNotFoundError:
        if optional:
            return
        raise
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_REPORT_BYTES:
        raise SecurityError("the Contained brief or report is not a bounded regular file")
    with source.open("rb") as incoming:
        if not os.path.samestat(info, os.fstat(incoming.fileno())):
            raise SecurityError("the Contained brief or report changed while opening it")
        data = incoming.read(MAX_REPORT_BYTES + 1)
    if len(data) > MAX_REPORT_BYTES:
        raise SecurityError("the Contained brief or report is too large")
    with destination.open("xb") as outgoing:
        outgoing.write(data)


@dataclass(frozen=True)
class Guest:
    owner: Owner
    id: str
    exchange: _contained_git.Exchange
    target: _contained_git.Target
    brief: Path

    def command(self, tool: str, args: list[str]) -> list[str]:
        account_variable = "CLAUDE_CONFIG_DIR" if tool == "claude" else "CODEX_HOME"
        environment = {
            "HOME": "/home/member",
            "LEGION_ROLE": "member",
            "LEGION_CONTAINED": "1",
            "LEGION_TASK": GUEST_BRIEF,
            "LEGION_HOME": "/home/member",
            account_variable: GUEST_ACCOUNT,
        }
        flags = [flag for name, value in environment.items() for flag in ("--env", f"{name}={value}")]
        return self.owner.docker_command("exec", "--interactive", "--user", GUEST_USER, "--workdir", GUEST_REPO, *flags, self.id, GUEST_TOOLS[tool], *args)

    def stdin(self, plan: str) -> AbstractContextManager[IO[bytes] | int]:
        return self.brief.open("rb") if plan == "brief" else nullcontext(subprocess.DEVNULL)

    def bundle_result(self) -> bool:
        command = self.owner.docker_command("exec", "--user", GUEST_USER, self.id, "git", "-C", GUEST_REPO)
        env = self.owner.environment()
        tip = _contained.run([*command, "rev-parse", "--verify", f"{_contained_git.RESULT_REF}^{{commit}}"], env=env)
        if tip.exit_code:
            raise SecurityError("the Contained build could not read the legion-result commit")
        if tip.output.strip() == self.target.commit:
            print("Contained build has no changes to import.", file=sys.stderr, flush=True)
            return False
        print("Packaging the Contained build result...", file=sys.stderr, flush=True)
        result = _contained.run([*command, *_contained_git.result_bundle_args(self.target.commit)], env=env)
        if result.exit_code:
            raise SecurityError("the Contained build could not create its Git bundle")
        return True

    def collect(self, request: RecordedRequest) -> None:
        _copy(self.exchange.out / "report.md", self.exchange.root, Path(request["report"]), self.target.worktree, optional=True)
        if request["fallback"] not in (request["report"], request["stdout"]):
            _copy(self.exchange.out / "report.md.last.md", self.exchange.root, Path(request["fallback"]), self.target.worktree, optional=True)


def _render(root: Path, image: str, mounts: tuple[Mount, ...]) -> None:
    config = json.loads((_contained.DEFINITION / "devcontainer.json").read_text(encoding="utf-8"))
    if issues := _contained.definition_profile_issues(config):
        raise SecurityError("; ".join(issues))
    config.update(image=image, workspaceFolder=GUEST_REPO, workspaceMount=mounts[0].argument(), mounts=[mount.argument() for mount in mounts[1:]])
    (root / "devcontainer.json").write_text(json.dumps(config), encoding="utf-8")


def _start(home: Path, id: str, root: Path) -> str:
    print("Starting the Contained member's Dev Container...", file=sys.stderr, flush=True)
    process = spawn_detached(
        [sys.executable, "-I", "-m", "legion.services.dispatch._contained_up", str(home), id],
        cwd=root,
        stdin=None,
        stdout=root / "up.stdout",
        stderr=root / "up.log",
        environment=os.environ,
    )
    result = root / UP_RESULT
    deadline = time.monotonic() + UP_WAIT_SECONDS
    while True:
        try:
            reply = json.loads(result.read_text(encoding="utf-8"))
        except FileNotFoundError:
            if process is not None and not _stop_event.still_running(process) and not result.exists():
                raise SecurityError("the Contained startup process ended without a result") from None
            if time.monotonic() >= deadline:
                raise SecurityError("the Contained startup is still pending; Docker cleanup will be retried") from None
            time.sleep(0.05)
        else:
            if "error" in reply:
                raise SecurityError(reply["error"])
            return reply["id"]


def _check_tool(owner: Owner, container_id: str, tool: str) -> None:
    # Check the actual uid and the image's stock tool without running the tool.
    command = owner.docker_command("exec", "--user", GUEST_USER, container_id, "/bin/sh", "-c", 'uid=$(id -u) && test "$uid" -gt 0 && test -x "$1"', "sh", GUEST_TOOLS[tool])
    if _contained.run(command, env=owner.environment()).exit_code:
        raise SecurityError(f"the Contained image cannot run {tool} as its non-root member")


@contextmanager
def ready(home: Path, id: str, request: RecordedRequest, launch: RecordedLaunch, account: Path) -> Iterator[Guest]:
    owner = Owner.from_launch(launch)
    target = _contained_git.Target(Path(request["worktree"]), launch["commit"], launch["ref"])
    root = Path(request["temp"]) / f"contained-{owner.token}"
    exchange = _contained_git.seed(target, root)
    (root / "workspace").mkdir()
    (root / "docker-config").mkdir()
    brief = root / "brief.md"
    _copy(Path(request["brief"]), target.worktree, brief, root)
    mounts = (
        Mount(exchange.repo, GUEST_REPO, target.ref is not None),
        Mount(exchange.out, GUEST_OUT, True),
        Mount(brief, GUEST_BRIEF, False),
        Mount(account, GUEST_ACCOUNT, True),
    )
    _render(root, launch["image"], mounts)
    try:
        try:
            container_id = _start(home, id, root)
        except (DetachError, OSError, SecurityError, ValueError):
            _journal.cancel_container_start(home, id)
            raise
        if not _journal.record_container(home, id, container_id):
            raise SecurityError("the runner no longer holds the Contained dispatch")
        verify(owner, container_id, launch["image"], mounts)
        _check_tool(owner, container_id, request["tool"])
        yield Guest(owner, container_id, exchange, target, brief)
    finally:
        try:
            _journal.remove_container(home, id, owner)
        except (OSError, SecurityError, Timeout) as error:
            raise SecurityError("the guest account stays reserved until Docker confirms removal of the Contained container") from error
