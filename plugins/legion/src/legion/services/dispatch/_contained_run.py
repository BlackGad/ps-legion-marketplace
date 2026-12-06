# Stage private inputs and run a member only after checking the actual container.

import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Iterator
from contextlib import (
    AbstractContextManager,
    contextmanager,
    nullcontext,
)
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, TypedDict

from filelock import Timeout

from legion.core import _home, _stop_event
from legion.core._attachment_inbox import DELIVERY_FAILED
from legion.core._detach import DetachError, spawn_detached
from legion.core._exchange_archive import INPUT_PACK, MAX_BUNDLE_BYTES, MAX_REPORT_BYTES
from legion.core._run import _native_command, hidden_creation_flags
from legion.services.dispatch import (
    _attachments,
    _contained,
    _contained_git,
    _exchange,
    _journal,
)
from legion.services.dispatch._contained import GUEST_USER
from legion.services.dispatch._contained_engine import (
    GUEST_ACCOUNT,
    GUEST_TOOLS,
    AccountMount,
    GuestPaths,
    Owner,
    RecordedLaunch,
    UP_RESULT,
    UP_SECONDS,
    verify,
    warm_key,
)
from legion.services.dispatch._security import SecurityError
from legion.services.limits.limit_probes import (
    ARGUMENTS,
    CLEANUP_SECONDS,
    Measurement,
    probe_environment,
    probe_stdio,
)

GUEST_HELPER = "/opt/legion/guest.py"
# Allow for the engine check, the timed startup and process teardown.
UP_WAIT_SECONDS = _contained.CHECK_SECONDS + UP_SECONDS + 15
AttachmentTransferStoppedError = _exchange.AttachmentTransferStoppedError


class RecordedRequest(TypedDict):
    repo: str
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


@dataclass
class Guest:
    owner: Owner
    id: str
    exchange: _contained_git.Exchange
    target: _contained_git.Target
    brief: Path
    paths: GuestPaths
    inbox: Path | None
    reusable: bool = False

    def probe(self, tool: str, deadline: float) -> Measurement:
        directory = PurePosixPath("/")
        account_variable = "CLAUDE_CONFIG_DIR" if tool == "claude" else "CODEX_HOME"
        environment = probe_environment(directory) | {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": "/home/member",
            account_variable: GUEST_ACCOUNT,
        }
        cutoff = time.time() + (deadline - time.monotonic()) - CLEANUP_SECONDS
        command = self.owner.docker_command(
            "exec",
            "--interactive",
            "--user",
            GUEST_USER,
            "--workdir",
            str(directory),
            self.id,
            "/usr/bin/env",
            "-i",
            *(f"{key}={value}" for key, value in environment.items()),
            "python3",
            "-I",
            GUEST_HELPER,
            "probe",
            self.paths.token,
            str(cutoff),
            GUEST_TOOLS[tool],
            *ARGUMENTS[tool],
        )
        return probe_stdio(tool, command, self.owner.environment(), self.exchange.root, deadline, wait_for_exit=True)

    def command(self, tool: str, args: list[str]) -> list[str]:
        account_variable = "CLAUDE_CONFIG_DIR" if tool == "claude" else "CODEX_HOME"
        environment = {
            "HOME": "/home/member",
            "LEGION_ROLE": "member",
            "LEGION_PRIVATE_CHECKOUT": "1",
            "TZ": "UTC",
            "LEGION_TASK": self.paths.brief,
            "LEGION_HOME": "/home/member",
            "UV_PROJECT_ENVIRONMENT": "/home/member/.legion-venv",
            account_variable: GUEST_ACCOUNT,
        }
        if self.inbox is not None:
            environment["LEGION_INBOX"] = self.paths.inbox
        flags = [flag for name, value in environment.items() for flag in ("--env", f"{name}={value}")]
        command = self.owner.docker_command("exec", "--interactive", "--user", GUEST_USER, "--workdir", "/work", *flags, self.id)
        return [*command, "python3", "-I", GUEST_HELPER, "member", self.paths.token, self.target.commit, *_contained_git.author(self.target), GUEST_TOOLS[tool], *args]

    def stdin(self, plan: str) -> AbstractContextManager[IO[bytes] | int]:
        return self.brief.open("rb") if plan == "brief" else nullcontext(subprocess.DEVNULL)

    def bundle_result(self) -> bool:
        command = self.owner.docker_command("exec", "--user", GUEST_USER, self.id, "git", "-C", self.paths.repo)
        env = self.owner.environment()
        tip = _contained.run([*command, "rev-parse", "--verify", f"{_contained_git.RESULT_REF}^{{commit}}"], env=env)
        if tip.exit_code:
            raise SecurityError("the Contained build could not read the legion-result commit")
        if tip.output.strip() == self.target.commit:
            print("Contained build has no changes to import.", file=sys.stderr, flush=True)
            return False
        print("Packaging the Contained build result...", file=sys.stderr, flush=True)
        destination = f"{self.paths.out}/{_contained_git.RESULT_BUNDLE}"
        result = _contained.run([*command, *_contained_git.result_bundle_args(self.target.commit, destination)], env=env)
        if result.exit_code:
            raise SecurityError("the Contained build could not create its Git bundle")
        return True

    def collect(self, request: RecordedRequest) -> None:
        _copy(self.exchange.out / "report.md", self.exchange.root, Path(request["report"]), self.target.worktree, optional=True)
        if request["fallback"] not in (request["report"], request["stdout"]):
            _copy(self.exchange.out / "report.md.last.md", self.exchange.root, Path(request["fallback"]), self.target.worktree, optional=True)

    def helper(self, action: str, *args: str, user: str = GUEST_USER, interactive: bool = False) -> list[str]:
        flags = ["--interactive"] if interactive else []
        return self.owner.docker_command("exec", *flags, "--user", user, self.id, "python3", "-I", GUEST_HELPER, action, self.paths.token, *args)

    def stage(self, home: Path, launch_id: str) -> None:
        print("Preparing the private Contained checkout...", file=sys.stderr, flush=True)
        objects = self.exchange.root / INPUT_PACK
        _exchange.pack_objects(self.target, objects)
        command = self.helper("stage", user="root", interactive=True)
        directory = self.inbox.parent if self.inbox is not None else self.exchange.root
        label = "attachments to the Contained member" if self.inbox is not None else "inputs to the Contained member"
        try:
            # Keep attachment-bearing bytes beside the private host inbox for the duration of this transfer.
            with tempfile.TemporaryFile(dir=directory) as archive:
                _exchange.pack(home, archive, self.brief, objects, inbox=self.inbox)
                _exchange.send_archive(home, launch_id, command, archive, environment=self.owner.environment(), label=label)
        except AttachmentTransferStoppedError:
            raise
        except (OSError, tarfile.TarError, _attachments.AttachmentError):
            if self.inbox is None:
                raise SecurityError("the Contained exchange failed") from None
            raise _attachments.AttachmentError(DELIVERY_FAILED) from None

    def receive(self, bundle: bool, *, clean: bool) -> None:
        limits = {"report.md": MAX_REPORT_BYTES, "report.md.last.md": MAX_REPORT_BYTES}
        if bundle:
            limits[_contained_git.RESULT_BUNDLE] = MAX_BUNDLE_BYTES
        archive = self.exchange.root / "output.tar"
        with archive.open("xb") as target:
            self.transfer(self.helper("collect", *limits), stdout=target)
        if clean:
            self.transfer(self.helper("cleanup"))
            self.transfer(self.helper("discard", user="root"))
        # Treat the archive as guest data and open it only after Docker has stopped its writers.
        self.stop()
        try:
            with tarfile.open(archive, "r:") as incoming:
                for entry in incoming:
                    limit = limits.pop(entry.name, None)
                    if not entry.isfile() or limit is None or not 0 <= entry.size <= limit:
                        raise SecurityError("the Contained output is not a bounded regular file")
                    source = incoming.extractfile(entry)
                    assert source is not None
                    with source, (self.exchange.out / entry.name).open("xb") as target:
                        shutil.copyfileobj(source, target)
        except tarfile.TarError as error:
            raise SecurityError("the Contained output archive is unreadable") from error

    def transfer(self, command: list[str], *, stdout: IO[bytes] | int = subprocess.DEVNULL) -> None:
        try:
            result = subprocess.run(
                _native_command(command[0], command[1:]),
                env=self.owner.environment(),
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=subprocess.PIPE,
                creationflags=hidden_creation_flags(),
                timeout=_contained.CHECK_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise SecurityError("the Contained exchange did not finish") from None
        if result.returncode:
            detail = " ".join(result.stderr.decode("utf-8", "replace").split())[-300:]
            print(detail, file=sys.stderr, flush=True)
            raise SecurityError("the Contained exchange failed")

    def stop(self) -> None:
        command = self.owner.docker_command("stop", "--time", "0", self.id)
        if _contained.run(command, env=self.owner.environment()).exit_code:
            raise SecurityError("Docker could not stop the Contained container")


def _render(root: Path, image: str, mount: AccountMount) -> None:
    config = json.loads((_contained.DEFINITION / "devcontainer.json").read_text(encoding="utf-8"))
    if issues := _contained.definition_profile_issues(config):
        raise SecurityError("; ".join(issues))
    config.update(image=image, workspaceFolder="/work", workspaceMount=mount.argument())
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
        except (FileNotFoundError, PermissionError):
            # Windows can deny the read briefly while the startup process publishes its receipt.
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
    check = 'uid=$(id -u) && test "$uid" -gt 0 || exit 1; for tool in "$@"; do test -x "$tool" || exit 1; done'
    command = owner.docker_command("exec", "--user", GUEST_USER, container_id, "/bin/sh", "-c", check, "sh", *GUEST_TOOLS.values())
    if _contained.run(command, env=owner.environment()).exit_code:
        raise SecurityError(f"the Contained image cannot run {tool} as its non-root member")


@contextmanager
def ready(home: Path, id: str, request: RecordedRequest, launch: RecordedLaunch, account: Path) -> Iterator[Guest]:
    owner = Owner.from_launch(launch)
    target = _contained_git.Target(Path(request["worktree"]), launch["commit"], launch["ref"])
    paths = GuestPaths(launch["run_token"])
    repo = Path(request["repo"])
    inbox = _attachments.inbox_path(home, launch.get("attachment_directory"))
    if warm_key(repo, account, launch["tag"], launch["image"]) != launch["warm_key"]:
        raise SecurityError("the Contained repository or account folder changed during admission")
    root = Path(request["temp"]) / f"contained-{owner.token}"
    exchange = _contained_git.staging(target, root)
    (root / "workspace").mkdir()
    (root / "docker-config").mkdir()
    brief = root / "brief.md"
    _copy(Path(request["brief"]), target.worktree, brief, root)
    mount = AccountMount(account)
    _render(root, launch["image"], mount)
    parked = False
    try:
        reused = _reuse(home, id, launch, repo, mount)
        if reused:
            owner, container_id = reused
            if _contained.run(owner.docker_command("start", container_id), env=owner.environment()).exit_code:
                raise SecurityError("Docker could not start the idle Contained container")
        else:
            try:
                container_id = _start(home, id, root)
            except (DetachError, OSError, SecurityError, ValueError):
                _journal.cancel_container_start(home, id)
                raise
            if not _journal.record_container(home, id, container_id):
                raise SecurityError("the runner no longer holds the Contained dispatch")
        verify(owner, container_id, launch["image"], mount, warm=launch["warm_key"])
        _check_tool(owner, container_id, request["tool"])
        guest = Guest(owner, container_id, exchange, target, brief, paths, inbox)
        guest.stage(home, launch["launch_id"])
        yield guest
        if guest.reusable and not _stop_event.stop_raised(home, launch_id=launch["launch_id"]):
            spawn_detached(
                [sys.executable, "-I", "-B", "-m", "legion.services.dispatch._contained_up", str(home), id, "idle"],
                cwd=home.parent,
                stdin=None,
                stdout=None,
                stderr=None,
                environment=os.environ,
            )
            if not _stop_event.stop_raised(home, launch_id=launch["launch_id"]):
                _journal.leave_idle(home, id, owner, launch["idle_seconds"])
                parked = True
    finally:
        if not parked:
            try:
                _journal.remove_container(home, id, owner)
            except (OSError, SecurityError, Timeout) as error:
                raise SecurityError("the guest account stays reserved until Docker confirms removal of the Contained container") from error


def _reuse(home: Path, id: str, launch: RecordedLaunch, repo: Path, mount: AccountMount) -> tuple[Owner, str] | None:
    row = _journal.idle_container(home, repo, mount.source)
    if row is None:
        return None
    previous = json.loads(row["launch"])
    owner = Owner.from_launch(previous)
    try:
        with owner.lock(home, timeout=5):
            current = _journal.get(home, row["id"])
            deadline = json.loads(current["launch"]).get("container_idle") if current is not None else None
            if deadline is None:
                return None
            docker = _home.resolve_directory(Path(launch["docker"]))
            compatible = _home.same_path(_home.resolve_directory(owner.docker), docker) and all(previous[key] == launch[key] for key in ("warm_key", "engine", "endpoint"))
            if deadline > time.time() and compatible:
                container_id = previous["container_id"]
                try:
                    verify(owner, container_id, launch["image"], mount, warm=launch["warm_key"], running=False)
                except SecurityError:
                    pass
                else:
                    if _journal.claim_idle_container(home, row["id"], id, owner, container_id):
                        return owner, container_id
    except Timeout:
        raise SecurityError("the idle Contained container is being stopped; dispatch again") from None
    _journal.stop_idle_container(home, row["id"])
    return None
