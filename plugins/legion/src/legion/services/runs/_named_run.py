# The destination-side operations for one named run.

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from functools import partial
from pathlib import Path
from typing import IO, Literal

import psutil
from pydantic import BaseModel, ConfigDict

from legion.core import _exchange_archive as exchange
from legion.core import _home, _lifetime
from legion.core._atomic_write import AtomicWriteError, atomic_write_bytes, retry_busy
from legion.core._attachment_inbox import INBOX
from legion.core._conversation_id import valid_conversation_id
from legion.core._limit_hit import Hit
from legion.core._line_stream import LineStream
from legion.core._plugin import PackagedToolsError
from legion.core._run import run_command
from legion.core._settings_models import ToolDescriptor
from legion.core._skill_limits import load_limits, load_output_stream, load_skill
from legion.core._validate import load_tool_descriptor

STAGED = "staged"
STARTED = "started"
SUPERVISOR = "supervisor"
HEARTBEAT = "heartbeat"
STOP = "stop"
RESULT = "result"
PROGRESS = "progress.log"
KEEP_CHECKOUT = "keep-checkout"
POLL_SECONDS = 0.1
_BEAT_SECONDS = 60
_UNKNOWN = "unknown"
_LIMIT = exchange.MAX_REPORT_BYTES


class Launch(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    args: list[str]
    stdin: bool
    mode: Literal["build", "review"]
    author: tuple[str, str]
    session: str | None = None
    environment: dict[str, str | None] = {}
    commit_title: str | None = None
    check: list[str] | None = None


@dataclass(frozen=True)
class MemberCommand:
    tool: str
    command: str | list[str]
    env: dict[str, str]
    # Provider-backed accounts print no subscription limits. The zone is the member's own clock for stated times.
    eligible: bool = True
    zone: tzinfo | None = UTC
    check: list[str] | None = None


class RunRefusalError(Exception):
    pass


@contextmanager
def checkout_diagnostics() -> Iterator[None]:
    try:
        yield
    except Exception as error:
        cause = (error.__context__ or error) if isinstance(error, RunRefusalError) else error
        failure = cause.failure if isinstance(cause, AtomicWriteError) else cause
        detail = ""
        if isinstance(failure, OSError) and failure.errno is not None:
            detail = f" [Errno {failure.errno}]"
        elif isinstance(failure, subprocess.CalledProcessError):
            detail = f" [exit {failure.returncode}]"
        print(f"checkout-error: {type(failure).__name__}{detail}", file=sys.stderr)
        raise


def require_session(folder: Path, account: str, tool: ToolDescriptor, session: str) -> None:
    resume = tool.member_resume
    if resume is not None and valid_conversation_id(session):
        path = folder / resume.directory / session
        if _home.owner_path_safe(path, folder) and path.is_dir():
            return
    raise RunRefusalError(f"{tool.id.capitalize()} session {session} is missing from account {account}; start a fresh dispatch")


def require_member_reopen(folder: Path, account: str, tool: ToolDescriptor, launch: Launch) -> None:
    resume = tool.member_resume
    if resume is None:
        return
    link_file = tool.login_files.get("link")
    if link_file is not None and _home.is_reparse(folder / link_file):
        raise RunRefusalError("The login file is linked; move the link out of the account folder")
    if launch.session and resume.argument_prefix + launch.session in launch.args:
        require_session(folder, account, tool, launch.session)


def _checked_path(boundary: Path, path: Path) -> Path:
    if not _home.owner_path_safe(path, boundary):
        raise RunRefusalError("run path contains a link")
    return path


def _commit_prefix(root: Path) -> str:
    return f"commit-{root.name}-"


class NamedRun:
    def __init__(self, root: Path, *, within: Path) -> None:
        self._root = _home.full_path(root)
        self._within = _home.full_path(within)
        if not _home.is_under(self._root, self._within):
            raise RunRefusalError("run path must be inside its run boundary")

    def _path(self) -> Path:
        return _checked_path(self._within, self._root)

    def _directory(self) -> Path:
        root = self._path()
        if root.exists() and not root.is_dir():
            raise RunRefusalError("run path is not a directory")
        return root

    def stage(self, commit: str, source: IO[bytes]) -> None:
        self.stage_inputs(source)
        self.checkout(commit)

    def stage_inputs(self, source: IO[bytes]) -> None:
        root = self._path()
        root.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            root.mkdir(mode=0o700)
        except FileExistsError:
            raise RunRefusalError("run folder already exists") from None
        try:
            exchange.unpack_input(root, source, launch=True)
        except (OSError, ValueError):
            raise RunRefusalError("could not stage the run") from None

    def checkout(self, commit: str) -> None:
        root = self._directory()
        try:
            stage_checkout(root, commit)
        except (OSError, ValueError, subprocess.CalledProcessError):
            raise RunRefusalError("could not stage the run") from None

    def start(self, supervisor: Callable[[], tuple[list[str], dict[str, str]]]) -> None:
        root = self._directory()
        marker = _checked_path(root, root / STARTED)
        if marker.exists():
            raise RunRefusalError("already started")
        if not _checked_path(root, root / STAGED).is_file():
            raise RunRefusalError("run is not staged")
        command, env = supervisor()
        try:
            marker.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            raise RunRefusalError("already started") from None
        try:
            _lifetime.start_detached(command, env=env)
        except _lifetime.BreakawayDeniedError as error:
            self.seal_failure(str(error))
            raise RunRefusalError(str(error)) from None
        except OSError:
            reason = "could not start the supervisor"
            self.seal_failure(reason)
            raise RunRefusalError(reason) from None

    def state(self) -> str:
        return _state(self._directory())

    def stop(self) -> Literal["sealed", "unknown"]:
        root = self._directory()
        state = _state(root)
        if state not in {"absent", "finished"}:
            _checked_path(root, root / STOP).touch(mode=0o600, exist_ok=True)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                state = _state(root)
                if state in {"absent", "finished", "staged"} or (state == "unknown" and (root / SUPERVISOR).exists()):
                    break
                time.sleep(POLL_SECONDS)
        return "sealed" if state == "finished" else "unknown"

    def result(self, target: IO[bytes]) -> None:
        root = self._directory()
        if _state(root) != "finished":
            raise RunRefusalError("result is not sealed")
        exchange.write_output_archive(root / RESULT, target, exchange.RESULT_LIMITS)

    def progress(self, target: IO[bytes]) -> None:
        root = self._directory()
        path = root / PROGRESS
        skipped, data = _tail(path, exchange.PROGRESS_BYTES) if _regular(root, path) else (0, b"")
        target.write(f"skipped {skipped} bytes\n".encode("ascii"))
        target.write(data.decode("utf-8", errors="replace").encode("utf-8"))

    def discard(self) -> bool:
        root = self._directory()
        if not root.is_dir():
            return False
        state = _state(root)
        if state.startswith("running "):
            raise RunRefusalError("the member is still running; stop it first")
        inbox = root / INBOX
        if not _home.is_reparse(inbox) and inbox.is_dir():
            inbox.chmod(0o700)
        # A supervisor that sealed a result owns the copy until it exits.
        if state != "finished":
            for private in root.parent.glob(f"{_commit_prefix(root)}*"):
                if _home.owner_path_safe(private, root.parent) and private.is_dir():
                    with suppress(FileNotFoundError):
                        shutil.rmtree(private, onexc=partial(_home.unlink_readonly, private))
        retry_busy(lambda: shutil.rmtree(root, onexc=partial(_home.unlink_readonly, root, allow_shared=True)))
        return True

    def seal_failure(self, reason: str) -> None:
        _seal(self._path(), code=1, failure=reason)

    def supervise(self, prepare: Callable[[Launch], MemberCommand]) -> None:
        root = self._directory()
        try:
            with ExitStack() as scope:
                _run(root, prepare, scope)
        except (OSError, ValueError, psutil.Error):
            with suppress(OSError):
                atomic_write_bytes(root / _UNKNOWN, b"supervision did not complete\n")


def _read_launch(root: Path) -> Launch:
    data = retry_busy(lambda: _read(root, exchange.INPUT_LAUNCH, _LIMIT + 1))
    if len(data) > _LIMIT:
        raise ValueError("launch exceeds the exchange limit")
    launch = Launch.model_validate_json(data)
    if any("\0" in argument for argument in [*launch.args, *(launch.check or [])]):
        raise ValueError("invalid launch argument")
    if launch.session is not None and not valid_conversation_id(launch.session):
        raise ValueError("invalid launch session")
    return launch


def stage_checkout(root: Path, commit: str) -> None:
    # Contained stages the protected inputs as root and creates the checkout as the guest UID.
    name, email = _read_launch(root).author
    exchange.build_repository(root, commit, stderr=subprocess.DEVNULL)
    exchange.git(root / "repo", "config", "--local", "user.name", name, stderr=subprocess.DEVNULL)
    exchange.git(root / "repo", "config", "--local", "user.email", email, stderr=subprocess.DEVNULL)
    if sys.platform == "win32":
        exchange.git(root / "repo", "config", "--local", "core.longpaths", "true", stderr=subprocess.DEVNULL)
    (root / "out").mkdir(mode=0o700)
    atomic_write_bytes(root / STAGED, f"{commit}\n".encode("ascii"))


def _regular(root: Path, path: Path) -> bool:
    if not _home.owner_path_safe(path, root):
        return False
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _read(root: Path, name: str, size: int) -> bytes:
    path = root / name
    if not _regular(root, path):
        return b""
    with path.open("rb") as source:
        return source.read(size)


def _state(root: Path) -> str:
    sealed = root / RESULT
    if _regular(root, sealed / exchange.RESULT_MANIFEST):
        return "finished"
    if not (root / STARTED).exists():
        return "staged" if root.is_dir() else "absent"
    try:
        pid, started = json.loads(_read(root, SUPERVISOR, 128))
        if type(pid) is int and pid > 0 and type(started) in (float, int):
            process = psutil.Process(pid)
            if process.create_time() == started and process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                try:
                    counter = _read(root, HEARTBEAT, 32).strip()
                except PermissionError:
                    if sys.platform == "win32":
                        # Windows can deny a read during replacement. Keep the run live without renewing its deadline.
                        return "running 0"
                    raise
                return f"running {int(counter) if counter.isdigit() else 0}"
    except (ValueError, TypeError, psutil.Error):
        pass
    return "finished" if _regular(root, sealed / exchange.RESULT_MANIFEST) else "unknown"


def _tail(path: Path, limit: int) -> tuple[int, bytes]:
    with path.open("rb") as source:
        size = os.fstat(source.fileno()).st_size
        skipped = max(0, size - limit)
        source.seek(skipped)
        return skipped, source.read(size - skipped)


def _bundle(repo: Path, admitted: str, destination: Path, private: Path | None) -> None:
    if private is None:
        if not _home.owner_path_safe(repo, repo.parent):
            raise ValueError("repository path contains a link")
        git = partial(exchange.git, repo)
    else:
        git = partial(exchange.git, private, f"--git-dir={private / '.git'}")
    # Every local branch with commits beyond the admitted commit, by full ref name, one per line.
    listing = git("for-each-ref", f"--no-merged={admitted}", "--format=%(refname)", "refs/heads/", stdout=subprocess.PIPE).stdout
    refs = [ref for ref in listing.decode("utf-8").split("\n") if ref]
    if not refs:
        return
    git(*exchange.result_bundle_args(admitted, str(destination), refs), stderr=subprocess.DEVNULL)
    if destination.stat().st_size > exchange.RESULT_LIMITS[exchange.RESULT_BUNDLE]:
        raise ValueError("result bundle exceeds the exchange limit")


def _keep_uncommitted(root: Path, reason: str) -> str:
    atomic_write_bytes(root / KEEP_CHECKOUT, b"", keep_mode=False)
    return f"Could not commit the member's changes. {reason}\nCopy the files out of {root / 'repo'} without running Git there."


def _linked_staged_path(repo: Path, changes: bytes) -> str | None:
    fields = changes.removesuffix(b"\0").split(b"\0")
    for metadata, name in zip(fields[::2], fields[1::2], strict=True):
        mode = metadata.split(b" ", 2)[1]
        if mode == b"000000":
            continue
        relative = os.fsdecode(name)
        path = repo / relative
        # A staged symlink records the link itself, but its parent must be inside the checkout.
        if not _home.owner_path_safe(path.parent if mode == b"120000" else path, repo):
            return relative
    return None


def commit_changes(root: Path, launch: Launch, private: Path | None) -> str | None:
    if launch.commit_title is None or launch.mode != "build":
        return None
    if private is None or not (private / ".git" / "index").is_file():
        return _keep_uncommitted(root, "Legion's Git folder is missing or damaged.")
    repo = root / "repo"
    git = partial(
        exchange.git,
        private,
        f"--git-dir={private / '.git'}",
        f"--work-tree={repo}",
        "-c",
        "maintenance.auto=false",
        stderr=subprocess.PIPE,
    )
    try:
        if not _home.owner_path_safe(repo, root) or not repo.is_dir():
            return _keep_uncommitted(root, "The member checkout is missing or linked.")
        excluded = []
        for entry in repo.iterdir():
            if entry.name.lower() != ".legion":
                continue
            # Some Git versions complain about ignored paths even in an exclusion pathspec.
            try:
                git("check-ignore", "--quiet", "--no-index", "--", entry.name)
            except subprocess.CalledProcessError as error:
                if error.returncode != 1:
                    raise
                excluded.append(f":(top,literal,exclude){entry.name}")
        git("add", "--all", "--", *excluded)
        entries = git("ls-files", "--stage", "-z", stdout=subprocess.PIPE).stdout
        if any(entry.startswith(b"160000 ") for entry in entries.split(b"\0")):
            return _keep_uncommitted(root, "The changes add a nested Git repository.")
        git("reset", "--quiet", "--", ":(top,icase).legion")
        changes = git("diff", "--cached", "--raw", "--no-renames", "--no-ext-diff", "--no-textconv", "-z", stdout=subprocess.PIPE).stdout
        if not changes:
            return None
        if linked := _linked_staged_path(repo, changes):
            return _keep_uncommitted(root, f"The staged path {linked!r} goes through a filesystem link.")
        message = root / "out" / "commit.md"
        data = message.read_bytes() if _regular(root, message) else b""
        has_message = b"\0" not in data and not data.startswith((b"\xff\xfe", b"\xfe\xff")) and data.decode("utf-8-sig", errors="replace").strip()
        words = ["-F", str(message)] if has_message else ["-m", launch.commit_title]
        git("commit", "--quiet", "--no-status", "--no-gpg-sign", *words)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        detail = error.stderr.decode("utf-8", errors="replace").strip() if isinstance(error, subprocess.CalledProcessError) and error.stderr else str(error)
        return _keep_uncommitted(root, f"Git failed in Legion's Git folder. {detail}")
    return None


def _seal(
    root: Path,
    *,
    code: int | None,
    stopped: bool = False,
    session: str | None = None,
    hit: str | None = None,
    admitted: str | None = None,
    private: Path | None = None,
    failure: str | None = None,
    supervisor_error: str | None = None,
) -> None:
    partial = root / "result.partial"
    partial.mkdir(0o700)
    if failure:
        (partial / exchange.RESULT_STDERR).write_bytes(f"{failure}\n".encode())
    else:
        for name in exchange.RESULT_REPORTS:
            source = root / "out" / name
            if _regular(root, source) and source.stat().st_size <= exchange.RESULT_LIMITS[name]:
                shutil.copyfile(source, partial / name)
        for name in (exchange.RESULT_STDOUT, exchange.RESULT_STDERR):
            source = root / name
            if _regular(root, source):
                (partial / name).write_bytes(_tail(source, exchange.RESULT_LIMITS[name])[1])
    if admitted is not None:
        try:
            _bundle(root / "repo", admitted, partial / exchange.RESULT_BUNDLE, private)
        except (OSError, ValueError, subprocess.CalledProcessError):
            (partial / exchange.RESULT_BUNDLE).unlink(missing_ok=True)
            if private is None:
                stderr = partial / exchange.RESULT_STDERR
                with stderr.open("ab") as errors:
                    errors.write(b"could not package the result commits\n")
                error_tail = _tail(stderr, exchange.RESULT_LIMITS[exchange.RESULT_STDERR])[1]
                stderr.write_bytes(error_tail)
            else:
                supervisor_error = _keep_uncommitted(root, "Legion could not package the commit from its Git folder.")
            if code == 0 and not stopped and hit is None:
                code = 1
    if supervisor_error:
        (partial / exchange.RESULT_SUPERVISOR_ERROR).write_bytes(supervisor_error.encode()[:_LIMIT])
    artifacts = {}
    for name in exchange.RESULT_LIMITS:
        if name == exchange.RESULT_MANIFEST:
            continue
        artifact = partial / name
        if artifact.is_file():
            with retry_busy(lambda artifact=artifact: artifact.open("rb")) as source:
                artifacts[name] = {"size": artifact.stat().st_size, "sha256": hashlib.file_digest(source, "sha256").hexdigest()}
    metadata = {"exit": code, "stopped": stopped, "session": session, "hit": hit, "ended": datetime.now(UTC).isoformat(), "artifacts": artifacts}
    (partial / exchange.RESULT_MANIFEST).write_text(json.dumps(metadata), encoding="utf-8")
    retry_busy(lambda: partial.rename(root / RESULT))


def _watch(root: Path, owned: _lifetime.OwnedProcess, out: LineStream, err: LineStream, progress: IO[bytes]) -> tuple[int | None, bool]:
    next_beat = time.monotonic()
    counter = 0
    while (code := owned.poll()) is None and not (root / STOP).exists():
        now = time.monotonic()
        if now >= next_beat:
            try:
                atomic_write_bytes(root / HEARTBEAT, f"{counter + 1}\n".encode("ascii"))
            except AtomicWriteError as error:
                # A simultaneous state read can briefly block replacement on Windows.
                if sys.platform != "win32" or not error.replacing or not isinstance(error.failure, PermissionError):
                    raise
                next_beat = now + POLL_SECONDS
            else:
                counter += 1
                next_beat = now + _BEAT_SECONDS
        copied_output = out.copy(progress)
        copied_error = err.copy(progress)
        if not copied_output and not copied_error:
            time.sleep(POLL_SECONDS)
    return code, (root / STOP).exists()


def _check_member(member: MemberCommand, root: Path) -> bool:
    if not member.check:
        return True
    try:
        check = run_command(member.check[0], member.check[1:], timeout=30, env=member.env, cwd=root / "repo")
    except (OSError, ValueError) as error:
        reason = f"could not run the member's limits check: {error}"
    else:
        if check.timed_out:
            reason = "the member's limits check timed out after 30 seconds"
        elif check.exit_code:
            reason = (check.error or check.output).strip() or f"the member's limits check exited with code {check.exit_code}"
        elif (root / STOP).exists():
            _seal(root, code=None, stopped=True)
            return False
        else:
            return True
    _seal(root, code=1, failure=reason[: _LIMIT // 4], supervisor_error=reason)
    return False


def _copy_limited_git(root: Path, launch: Launch, scope: ExitStack) -> Path | None:
    if launch.mode != "build" or launch.commit_title is None:
        return None
    # Copilot CLI can write throughout the run directory, so this copy is a sibling.
    try:
        private = Path(scope.enter_context(tempfile.TemporaryDirectory(dir=root.parent, prefix=_commit_prefix(root))))
        shutil.copytree(root / "repo" / ".git", private / ".git")
    except OSError:
        raise RunRefusalError(_keep_uncommitted(root, "Legion could not prepare its Git folder.")) from None
    return private


def _run(root: Path, prepare: Callable[[Launch], MemberCommand], scope: ExitStack) -> None:
    identity = json.dumps([os.getpid(), psutil.Process().create_time()]).encode("ascii")
    atomic_write_bytes(root / SUPERVISOR, identity)
    if (root / STOP).exists():
        _seal(root, code=None, stopped=True)
        return
    try:
        brief_path = root / exchange.INPUT_BRIEF
        repo = root / "repo"
        if not _regular(root, brief_path) or not _home.owner_path_safe(repo, root) or not repo.is_dir():
            raise ValueError("inputs are missing or linked")
        launch = _read_launch(root)
        admitted = retry_busy(lambda: _read(root, STAGED, 65)).decode("ascii").strip()
        member = prepare(launch)
        descriptor = load_tool_descriptor(member.tool)
        reader = load_limits(member.tool)
        stream_reader = load_output_stream(member.tool)
        reported_session_id = getattr(load_skill(member.tool, "account.py"), "reported_session_id", None)
        private = _copy_limited_git(root, launch, scope)
    except RunRefusalError as error:
        _seal(root, code=1, failure=str(error))
        return
    except PackagedToolsError as error:
        _seal(root, code=1, failure=str(error))
        return
    except (OSError, ValueError):
        _seal(root, code=1, failure="could not prepare the member")
        return
    if not _check_member(member, root):
        return
    uses_admitted_session = descriptor is not None and descriptor.member_resume is not None
    session = launch.session if uses_admitted_session else None
    hit: Hit | None = None

    def on_hit(value: Hit) -> None:
        nonlocal hit
        if value.terminal:
            hit = value

    stdout_reader = stream_reader(on_hit if member.eligible else None) if stream_reader else None
    stderr_hit = getattr(reader, "stderr_hit", None) if member.eligible else None

    def read_line(line: bytes, *, stderr: bool = False) -> None:
        nonlocal hit, session
        text = line.removesuffix(b"\n").decode("utf-8", errors="replace")
        if reported_session_id and not uses_admitted_session:
            session = session or reported_session_id(text)
        if stdout_reader is not None and not stderr:
            stdout_reader.read((line,))
        if stderr and stderr_hit is not None and ((candidate := stderr_hit(text, datetime.now(UTC), member.zone, hit)) is None or candidate.terminal):
            hit = candidate

    with (
        retry_busy(lambda: (brief_path if launch.stdin else Path(os.devnull)).open("rb")) as brief,
        (root / exchange.RESULT_STDOUT).open("xb", buffering=0) as output,
        (root / exchange.RESULT_STDERR).open("xb", buffering=0) as errors,
        retry_busy(lambda: (root / exchange.RESULT_STDOUT).open("rb", buffering=0)) as stdout,
        retry_busy(lambda: (root / exchange.RESULT_STDERR).open("rb", buffering=0)) as stderr,
        (root / PROGRESS).open("xb", buffering=0) as progress,
        _lifetime.own(member.command, cwd=repo, env=member.env, stdin=brief, stdout=output, stderr=errors) as owned,
    ):
        out = LineStream(stdout, read_line)
        err = LineStream(stderr, lambda line: read_line(line, stderr=True))
        code, stopped = _watch(root, owned, out, err, progress)
        if not _lifetime.end_and_confirm(owned):
            (root / _UNKNOWN).write_text("writer shutdown could not be confirmed\n", encoding="utf-8")
            return
        out.copy(progress, final=True)
        err.copy(progress, final=True)
    if not uses_admitted_session and stdout_reader is not None and stdout_reader.session_id and valid_conversation_id(stdout_reader.session_id):
        session = stdout_reader.session_id
    session = session if session and valid_conversation_id(session) else None
    reset = (hit.reset_at.isoformat() if hit.reset_at else "unknown") if hit else None
    reason = commit_changes(root, launch, private)
    code = (code or 1) if reason else code
    _seal(root, code=code, stopped=stopped, session=session, hit=reset, admitted=admitted if launch.mode == "build" and reason is None else None, private=private, supervisor_error=reason)
