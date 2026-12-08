# Docker transport for one named run, with a host-side writer barrier.

import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import IO, Literal

import psutil
from filelock import Timeout

from legion.core import _home, _stop_event
from legion.core._atomic_write import atomic_write, atomic_write_bytes
from legion.core._detach import DetachError, spawn_detached
from legion.core._settings_models import Agent
from legion.services.dispatch import (
    _contained,
    _exchange,
    _journal,
)
from legion.services.dispatch._admit import guest_account
from legion.services.dispatch._contained import GUEST_USER
from legion.services.dispatch._contained_engine import (
    CONTAINER_ID,
    GUEST_ACCOUNT,
    GUEST_TOOLS,
    UP_RESULT,
    UP_SECONDS,
    AccountMount,
    GuestPaths,
    Owner,
    RecordedLaunch,
    run_folder,
    verify,
    warm_key,
)
from legion.services.dispatch._exchange import CollectError
from legion.services.dispatch._security import SecurityError
from legion.services.limits.limit_probes import (
    CLEANUP_SECONDS,
    Measurement,
    probe_environment,
    probe_stdio,
)
from legion.services.runs._named_run import RESULT

GUEST_HELPER = "/opt/legion/guest.py"
GUEST_PYTHON = "/opt/legion/uv/bin/python"
UP_WAIT_SECONDS = _contained.CHECK_SECONDS + UP_SECONDS + 15


@dataclass
class ContainedRun:
    home: Path
    dispatch_id: str
    _previous_token: str | None = field(default=None, init=False)

    location = "the Contained container"
    owes_cleanup_from_probe = True
    cleanup_label = "Docker cleanup"
    poll_seconds = 1
    worker_identity = None

    def _record(self) -> tuple[RecordedLaunch, Owner, str | None]:
        row = _journal.get(self.home, self.dispatch_id)
        if row is None:
            raise CollectError(f"unknown dispatch {self.dispatch_id}")
        launch = json.loads(row["launch"])
        return launch, Owner.from_launch(launch), launch.get("container_id") if launch.get("container_pending") else None

    @property
    def _scratch(self) -> Path:
        launch, _, _ = self._record()
        return run_folder(self.home, launch)

    def prepare(self, agent: Agent, repo: Path, worktree: Path) -> None:
        folder = guest_account(self.home, agent, repo, worktree)
        launch, owner, _ = self._record()
        if warm_key(repo, folder, launch["tag"], launch["image"]) != launch["warm_key"]:
            raise SecurityError("the Contained repository or account folder changed during admission")
        root = self._scratch
        root.mkdir(mode=0o700)
        (root / "workspace").mkdir()
        (root / "docker-config").mkdir()
        # A reused container can still hold a prior seal for this worktree token.
        atomic_write_bytes(root / "staging-incomplete", b"staging\n")
        mount = AccountMount(folder)
        _render(root, launch["image"], mount)
        reused = _reuse(self.home, self.dispatch_id, launch, repo, mount)
        if reused:
            owner, container, self._previous_token = reused
            _docker(owner, "start", container)
        else:
            try:
                container = _start(self.home, self.dispatch_id, root)
            except (DetachError, OSError, SecurityError, ValueError):
                _journal.cancel_container_start(self.home, self.dispatch_id)
                raise
        verify(owner, container, launch["image"], mount, warm=launch["warm_key"])
        _check_tool(owner, container, agent.tool)
        if not _journal.record_container(self.home, self.dispatch_id, container):
            raise SecurityError("the runner no longer holds the Contained dispatch")

    def _destination(self) -> tuple[RecordedLaunch, Owner, str]:
        launch, owner, container = self._record()
        if container is None or not CONTAINER_ID.fullmatch(container):
            raise CollectError("the Contained run has no verified container")
        self._check_engine(owner)
        return launch, owner, container

    @staticmethod
    def _check_engine(owner: Owner) -> None:
        try:
            owner.require_engine()
        except (OSError, SecurityError) as error:
            raise CollectError(str(error), exit_code=4) from None

    @staticmethod
    def _helper(owner: Owner, container: str, action: str, token: str, *args: str, user: str = GUEST_USER, interactive: bool = False) -> list[str]:
        flags = ["--interactive"] if interactive else []
        return owner.docker_command("exec", *flags, "--user", user, container, GUEST_PYTHON, "-I", "-B", GUEST_HELPER, action, token, *args)

    def probe(self, agent: Agent, cwd: Path, deadline: float) -> Measurement:
        launch, owner, container = self._destination()
        account_variable = "CLAUDE_CONFIG_DIR" if agent.tool == "claude" else "CODEX_HOME"
        environment = probe_environment(PurePosixPath("/")) | {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": "/home/member",
            account_variable: GUEST_ACCOUNT,
        }
        cutoff = time.time() + (deadline - time.monotonic()) - CLEANUP_SECONDS
        command = owner.docker_command(
            "exec",
            "--interactive",
            "--user",
            GUEST_USER,
            "--workdir",
            "/",
            container,
            "/usr/bin/env",
            "-i",
            *(f"{key}={value}" for key, value in environment.items()),
            GUEST_PYTHON,
            "-I",
            "-B",
            GUEST_HELPER,
            "probe",
            launch["run_token"],
            str(cutoff),
            GUEST_TOOLS[agent.tool],
        )
        return probe_stdio(agent.tool, command, owner.environment(), cwd, deadline, wait_for_exit=True)

    def stage(self, home: Path, commit: str, archive: IO[bytes]) -> None:
        launch, owner, container = self._destination()
        previous = [self._previous_token] if self._previous_token is not None else []
        command = self._helper(owner, container, "stage-inputs", launch["run_token"], *previous, user="root", interactive=True)
        inputs = "attachments" if launch.get("attachment_directory") else "inputs"
        deadline = _exchange.send_archive(home, command, archive, environment=owner.environment(), label=f"{inputs} to the Contained member")
        command = self._helper(owner, container, "checkout", launch["run_token"], commit)
        with tempfile.TemporaryFile(dir=self._scratch) as empty:
            _exchange.send_archive(home, command, empty, environment=owner.environment(), label="the Contained checkout plan", finish_seconds=deadline - time.monotonic())
        (self._scratch / "staging-incomplete").unlink()

    def _call(self, action: str, *args: str, timeout: float = 30) -> bytes:
        launch, owner, container = self._destination()
        reply = BytesIO()
        command = self._helper(owner, container, action, launch["run_token"], *args)
        self._receive(owner, command, reply, limit=_exchange.PROGRESS_WIRE_LIMIT if action == "progress" else 512, timeout=timeout)
        return reply.getvalue()

    def _receive(self, owner: Owner, command: list[str], output: IO[bytes], *, limit: int, timeout: float) -> None:
        try:
            code, detail = _exchange.receive_bytes(command, owner.environment(), output, limit=limit, timeout=timeout, label="the Contained reply")
        except (OSError, subprocess.TimeoutExpired):
            raise CollectError("the Contained exchange did not finish; try again later", exit_code=4) from None
        if code:
            if detail:
                print(" ".join(detail.decode("utf-8", "replace").split())[-300:], file=sys.stderr, flush=True)
            raise CollectError("the Contained exchange failed")

    def start(self, account: str) -> None:
        row = _journal.get(self.home, self.dispatch_id)
        assert row is not None
        self._call("start", json.loads(row["request"])["tool"])

    def state(self, *, deadline: float | None = None) -> str:
        scratch = self._scratch
        if (scratch / "result-ready").is_file() or (scratch / "result.tar").is_file():
            return "finished"
        if (scratch / "staging-incomplete").is_file() or self._record()[2] is None:
            return "absent"
        timeout = 30 if deadline is None else min(30, max(0.001, deadline - time.monotonic()))
        return _exchange.read_state(self._call("state", timeout=timeout), self.location)

    def stop(self) -> Literal["sealed", "unknown"]:
        if not self._record()[2]:
            return "unknown"
        scratch = self._scratch
        if (scratch / "writers-stopped").is_file() and not (scratch / "result.tar").is_file():
            # The copy never completed. A missing container cannot supply a result.
            _, owner, container = self._destination()
            return "unknown" if self._running(owner, container) is None else "sealed"
        state = self.state()
        if state == "finished":
            return "sealed"
        if state != "absent" and self._call("stop", timeout=45).strip() == b"sealed":
            return "sealed"
        _, owner, container = self._destination()
        self._stop_container(owner, container)
        return "unknown"

    def _stop_container(self, owner: Owner, container: str) -> bool:
        # A missing stop reply is recoverable by inspecting the same ID on the recorded engine.
        running = self._running(owner, container)
        if running:
            with suppress(SecurityError):
                _contained.run(owner.docker_command("stop", "--time", "0", container), env=owner.environment())
            running = self._running(owner, container)
            if running:
                raise CollectError("Docker could not stop the Contained container", exit_code=4)
        return running is not None

    @staticmethod
    def _running(owner: Owner, container: str) -> bool | None:
        try:
            return owner.running(container)
        except (OSError, SecurityError) as error:
            raise CollectError(str(error), exit_code=4) from None

    def result(self, archive: IO[bytes]) -> None:
        scratch = self._scratch
        spool = scratch / "result.tar"
        barrier = scratch / "writers-stopped"
        confirmed = barrier.is_file()
        if not confirmed or not spool.is_file():
            launch, owner, container = self._destination()
            if not confirmed:
                # Keep the seal observation across a crash before the stopped receipt is written.
                atomic_write_bytes(scratch / "result-ready", b"ready\n")
                exists = self._stop_container(owner, container)
                atomic_write_bytes(barrier, b"stopped\n")
            else:
                running = self._running(owner, container)
                if running:
                    raise CollectError("Docker could not confirm the Contained container stopped", exit_code=4)
                exists = running is False
            if not exists and not spool.is_file():
                raise CollectError("the Contained run has no verified container", exit_code=4)
            if not spool.is_file():
                result = GuestPaths(launch["run_token"]).layout.directory / RESULT
                command = owner.docker_command("cp", f"{container}:{result}", "-")
                print("Receiving the Contained result...", file=sys.stderr, flush=True)
                atomic_write(spool, partial(self._receive, owner, command, limit=_exchange.RESULT_WIRE_LIMIT, timeout=900))
        with spool.open("rb") as source:
            _copy_result(source, archive)

    def discard(self) -> None:
        _, owner, _ = self._record()
        scratch = self._scratch
        try:
            with owner.lock(self.home, timeout=5):
                launch, owner, container = self._record()
                if container and (scratch / "writers-stopped").is_file():
                    try:
                        folder = launch["fingerprint"][2]
                        assert folder is not None
                        verify(owner, container, launch["image"], AccountMount(Path(folder)), warm=launch["warm_key"], running=False)
                    except (OSError, SecurityError):
                        _journal.remove_owned_container(self.home, self.dispatch_id, owner)
                    else:
                        _journal.leave_idle(self.home, self.dispatch_id)
                else:
                    _journal.remove_owned_container(self.home, self.dispatch_id, owner)
            _exchange.remove_scratch(scratch, scratch.parent)
        except (OSError, SecurityError, Timeout) as error:
            raise CollectError("Docker has not confirmed Contained cleanup; try again later", exit_code=4) from error

    def progress(self) -> str:
        scratch = self._scratch
        if (scratch / "writers-stopped").is_file():
            raise CollectError("the Contained run has stopped; collect its output tails")
        if (scratch / "staging-incomplete").is_file():
            raise CollectError("the Contained run has no verified container")
        return _exchange.read_progress(self._call("progress"), self.location)


def _copy_result(source: IO[bytes], target: IO[bytes]) -> None:
    # Docker includes the result directory. Pass only its bounded regular files
    # to the shared manifest and result reader.
    refusal = "the result archive contains an unexpected or unbounded file"
    try:
        with tarfile.open(fileobj=source, mode="r|") as incoming, tarfile.open(fileobj=target, mode="w|") as outgoing:
            root = incoming.next()
            if root is None or root.name != RESULT or not root.isdir() or root.size != 0:
                raise CollectError(refusal)
            seen = set()
            while (entry := incoming.next()) is not None:
                directory, _, name = entry.name.partition("/")
                limit = _exchange.RESULT_LIMITS.get(name)
                if directory != RESULT or entry.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or entry.sparse is not None or limit is None or not 0 <= entry.size <= limit or name in seen:
                    raise CollectError(refusal)
                seen.add(name)
                stream = incoming.extractfile(entry)
                assert stream is not None
                clean = tarfile.TarInfo(name)
                clean.size = entry.size
                with stream:
                    outgoing.addfile(clean, stream)
    except (OSError, ValueError, tarfile.TarError, OverflowError):
        raise CollectError("the result archive is unreadable") from None


def _docker(owner: Owner, action: str, container: str) -> None:
    owner.require_engine()
    if _contained.run(owner.docker_command(action, container), env=owner.environment()).exit_code:
        raise SecurityError(f"Docker could not {action} the Contained container")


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
    check = 'test "$(id -u)" = 1000 || exit 1; for tool in "$@"; do test -x "$tool" || exit 1; done'
    command = owner.docker_command("exec", "--user", GUEST_USER, container_id, "/bin/sh", "-c", check, "sh", *GUEST_TOOLS.values())
    if _contained.run(command, env=owner.environment()).exit_code:
        raise SecurityError(f"the Contained image cannot run {tool} as its non-root member")


def _reuse(home: Path, id: str, launch: RecordedLaunch, repo: Path, mount: AccountMount) -> tuple[Owner, str, str] | None:
    row = _journal.idle_container(home, repo, mount.source, engine=launch["engine"], endpoint=launch["endpoint"])
    if row is None:
        return None
    previous = json.loads(row["launch"])
    owner = Owner.from_launch(previous)
    try:
        with owner.lock(home, timeout=5):
            current = _journal.get(home, row["id"])
            idle = json.loads(current["launch"]).get("container_idle") if current is not None else None
            if idle is None:
                return None
            docker = _home.resolve_directory(Path(launch["docker"]))
            compatible = _home.same_path(_home.resolve_directory(owner.docker), docker) and all(previous[key] == launch[key] for key in ("warm_key", "engine", "endpoint"))
            if compatible and abs(idle - psutil.boot_time()) < 2:
                container = previous["container_id"]
                try:
                    verify(owner, container, launch["image"], mount, warm=launch["warm_key"], running=False)
                except SecurityError:
                    pass
                else:
                    if _journal.claim_idle_container(home, row["id"], id, owner):
                        return owner, container, previous["run_token"]
            _journal.remove_idle_container(home, row["id"], owner)
    except Timeout:
        # A concurrent dispatch or owner command has this container. Start a separate one.
        pass
    return None
