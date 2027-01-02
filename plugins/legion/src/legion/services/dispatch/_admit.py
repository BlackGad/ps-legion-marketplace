# Plan a member run, then admit and start it under the dispatch lock and repository guard.

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import (
    ExitStack,
    contextmanager,
    nullcontext,
    suppress,
)
from dataclasses import dataclass
from functools import partial
from pathlib import (
    Path,
    PurePosixPath,
    PureWindowsPath,
)
from typing import (
    Annotated,
    Literal,
    NotRequired,
    Self,
    TypedDict,
)
from uuid import uuid4

from pydantic import (
    BaseModel,
    Field,
    field_validator,
    model_validator,
)

from legion.core import _files
from legion.core import (
    _exchange_archive,
    _home,
    _plugin,
    _settings_io,
    _stop_event,
)
from legion.core._backup import move_to_backup
from legion.core._conversation_id import valid_conversation_id
from legion.core._detach import DetachError, spawn_detached
from legion.core._generated import legion_hint, owner_shell_literal
from legion.core._launch_record import LAUNCH_ID, GuardianLaunch, is_member
from legion.core._member_mode import MODE_OPTION
from legion.core._role_script import run_role_script
from legion.core._run import hidden_creation_flags, launch_environment
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    PersonalisationSettings,
    Placement,
    ResolvedWorker,
    ToolDescriptor,
    WorkerSystem,
    container_name,
    parse_worker,
    resolve_worker,
)
from legion.core._strategy_models import (
    ClosedItem,
    Goal,
    Task,
    TaskKey,
)
from legion.core._tool_options import tool_options
from legion.core._validate import placement_refusal
from legion.services import workers
from legion.services.accounts._accounts import AccountError, get_tool
from legion.services.accounts._launchers import LauncherError, NewTerminalError, target
from legion.services.context._pack import container_member_skill_dirs
from legion.services.dispatch import (
    _attachments,
    _brief_paths,
    _contained,
    _exchange,
    _journal,
    _security,
    _target_git,
    container_environments,
)
from legion.services.dispatch._attention import attention
from legion.services.dispatch._contained_engine import guest_layout, placement_directories
from legion.services.dispatch._container_base import BaseEngine
from legion.services.dispatch._journal import DispatchError
from legion.services.dispatch._lock_wait import wait_for_lock
from legion.services.dispatch._member_places import package_caches, writable_places
from legion.services.dispatch._remote_run import probe_worker_account
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch._tool_version import require_local_member_version, require_member_version
from legion.services.limits._summary import limit_summary
from legion.services.repository import _guard, _repository
from legion.services.runs._entry import RunLayout, RunRefusalError, run_layout
from legion.services.runs._named_run import (
    KEEP_CHECKOUT,
    RESULT,
    STARTED,
    SUPERVISOR,
)
from legion.services.stores import Stores
from legion.services.strategy import (
    StrategyError,
    _activity,
    _read,
    goals_show,
)
from legion.services.workers._setup import DIFFERENT_MACHINE, read_hello, refusal
from legion.services.workers._ssh import FAILURES, require_system

DispatchId = Annotated[str, Field(pattern=f"^{NAME_PATTERN}$", max_length=64)]
AccountName = Annotated[str, Field(pattern=f"^{NAME_PATTERN}$")]
ExpectedMinutes = Annotated[int, Field(gt=0)]
ONE_LINE_PATTERN = r"^[^\r\n]+$"
Intent = Annotated[
    str,
    Field(max_length=200, pattern=ONE_LINE_PATTERN, description="One or two plain sentences on why the run is needed and what it changes."),
]
REMOTE_ADMISSION_SECONDS = 30


class Request(BaseModel, extra="forbid"):
    id: DispatchId
    account: AccountName
    brief: Path
    report: Path
    repo: Path | None = Field(default=None, description="Project repository. Required with worktree, commit, task_key or a named container.")
    worktree: Path | None = None
    intent: Intent
    model: str | None = None
    effort: str | None = Field(
        default=None,
        pattern=r"^[a-z]{1,20}$",
        description="Reasoning effort, such as low, medium or high. Omit it for the account's default.",
    )
    commit: Annotated[str, Field(min_length=1, description="Commit to review. Omit for a build.")] | None = None
    resume: DispatchId | None = None
    expected_minutes: ExpectedMinutes | None = None
    kind: _journal.RunKind = Field(description="Research gives an answer. Plan gives something to decide on. Build gives a working change or repair. Check gives a verdict from fresh eyes.")
    task: str = Field(description="The outcome the owner gets, in one nonblank line of plain words.")
    task_key: TaskKey | None = None
    attachments: list[Path] = Field(default=[], description="Absolute host paths of files to supply in the member's inbox.")

    @field_validator("task")
    @classmethod
    def check_title(cls, value: str) -> str:
        title = value.strip()
        if not title or value.splitlines() != [value]:
            raise ValueError("Give the title as one line with words in it.")
        return title

    @model_validator(mode="after")
    def check_worktree_requirement(self) -> Self:
        if self.repo is None and any(value is not None for value in (self.worktree, self.commit, self.task_key)):
            hint = "; omit worktree for a folder Legion made" if self.resume is not None and self.worktree is not None else ""
            raise ValueError(f"worktree, commit and task_key require repo{hint}")
        if self.commit is not None and self.worktree is None and self.resume is not None:
            raise ValueError("resuming a review requires worktree")
        return self

    @property
    def mode(self) -> Literal["build", "review"]:
        return "review" if self.commit is not None else "build"

    @property
    def _checkout(self) -> Path:
        # Plan from an existing folder when Legion still has to prepare the checkout.
        return self.worktree or self.repo or self.report.parent


class _AttentionPayload(TypedDict):
    wait: tuple[str, ...]
    collect: tuple[str, ...]
    error: NotRequired[str]


class Receipt(BaseModel):
    id: str
    state: str
    runner_pid: int | None
    account: str
    tool: str
    model: str | None
    effort: str | None = None
    report: str
    fallback: str
    stdout: str
    log: str
    guest_check_pending: bool
    skip: bool
    warning: str | None = None
    attention: _AttentionPayload = Field(default_factory=lambda: {"wait": (), "collect": ()})


class _Plan(BaseModel, extra="forbid", strict=True):
    args: list[str]
    stdin: Literal["brief", "none"]
    fallback: Literal["report", "stdout", "last"]
    session: str | None = None
    limited: bool = False
    minimum_version: str | None = None
    check: list[str] | None = None

    def require_local_version(self, tool: ToolDescriptor, program: Path | None) -> None:
        if program is not None and self.limited and self.minimum_version is not None:
            require_local_member_version(tool, program, minimum=self.minimum_version)


@dataclass(frozen=True)
class _RemoteRun:
    layout: RunLayout
    identity: str
    root: str
    system: WorkerSystem


class _RefusalError(DispatchError):
    pass


@contextmanager
def dispatch_lock(home: Path, *, progress: Callable[[str], None] | None = None, remove_new_file: bool = False) -> Iterator[None]:
    path = _home.run_folder(home) / "dispatch.lock"
    if not _home.owner_path_safe(path, home):
        raise _RefusalError(_home.link_refusal(path))
    remove_on_exit = remove_new_file and sys.platform != "win32" and not path.exists()
    with wait_for_lock(path, "Waiting for another start or worker update on this computer...", progress):
        try:
            yield
        finally:
            if remove_on_exit:
                # Unlink while held so another operation cannot acquire this inode first.
                _files.delete_file(path, missing_ok=True)


def selected_account(home: Path, id: str) -> Agent | None:
    return next((agent for agent in _settings_io.load(home).agents if agent.id == id), None)


def account_and_worker(home: Path, id: str) -> tuple[Agent, ResolvedWorker] | None:
    return _account_and_worker(_settings_io.load(home), id)


def _account_and_worker(settings: PersonalisationSettings, id: str) -> tuple[Agent, ResolvedWorker] | None:
    agent = next((agent for agent in settings.agents if agent.id == id), None)
    return (agent, resolve_worker(settings, agent.worker)) if agent is not None else None


def _account_folder(home: Path, agent: Agent) -> Path:
    return _home.resolve_directory(_home.home_path(agent.config_dir, home))


def fingerprint(home: Path, agent: Agent, worker: ResolvedWorker | None = None) -> list[str | None]:
    if worker is None:
        worker = resolve_worker(_settings_io.load_unchecked(home), agent.worker)
    if worker.identity is not None:
        return [agent.tool, None, workers.binding(worker.identity, agent)]
    folder = _account_folder(home, agent)
    provider = hashlib.sha256(agent.provider.model_dump_json().encode("utf-8")).hexdigest() if agent.provider else None
    return [agent.tool, provider, os.path.normcase(str(folder))]


def member_environment(brief: Path, inbox: Path | None = None) -> dict[str, str]:
    environment = launch_environment()
    environment.pop(LAUNCH_ID, None)
    environment.pop("LEGION_PRIVATE_CHECKOUT", None)
    environment.pop("LEGION_INBOX", None)
    environment.update(LEGION_ROLE="member", LEGION_TASK=str(brief))
    if inbox is not None:
        environment["LEGION_INBOX"] = str(inbox)
    return environment


def _normalize(request: Request) -> Request:
    if request.repo is None:
        return request.model_copy(update={"brief": _home.full_path(request.brief), "report": _home.full_path(request.report)})
    lexical_root = _home.full_path(request.worktree or request.repo)
    root = _home.resolve_directory(lexical_root)
    paths = {"repo": _home.resolve_directory(request.repo), "worktree": root if request.worktree is not None else None}
    for name, path in (("brief", request.brief), ("report", request.report)):
        absolute = _home.full_path(path)
        # Resolve the root alias while keeping every component beneath it for the link check.
        paths[name] = root / absolute.relative_to(lexical_root) if _home.is_under(absolute, lexical_root) else absolute
    return request.model_copy(update=paths)


def _plan(tool: ToolDescriptor, settings: PersonalisationSettings, request: Request, session: str | None, layout: RunLayout, *, placement: Placement, caches: Mapping[str, str | None]) -> _Plan:
    assert tool.member is not None
    local = placement == "local"
    directory = _home.resolve_directory(Path(layout.directory)) if local else layout.directory
    python = caches.get("UV_PYTHON_INSTALL_DIR")
    options = tool_options(settings, tool, "member")
    if local and settings.member_mode is not None and MODE_OPTION in options:
        options[MODE_OPTION] = settings.member_mode
    payload: dict[str, object] = {
        "call": "start",
        "run": str(directory),
        "model": request.model,
        "effort": request.effort,
        "resume": session,
        "options": options,
        "writable": writable_places(directory, caches) if local else None,
        "readable": ([python] if python is not None else []) if local else None,
    }
    if placement == "container":
        payload["member_skills"] = [str(path) for path in container_member_skill_dirs(tool.id)]
    elif local and not tool.plugin:
        root = _plugin.PLUGIN_ROOT / "skills"
        payload["member_skills"] = [str(root / "legion-member"), str(root / f"legion-{tool.id}")]
    try:
        plan = run_role_script(tool.id, tool.member.script, request._checkout, payload, _Plan)
    except ValueError as error:
        raise _RefusalError(str(error)) from None
    try:
        resume = tool.member_resume
        if session is not None:
            argument = resume.argument_prefix + session if resume is not None else session
            if plan.session != session or argument not in plan.args:
                raise ValueError
        if resume is not None:
            if plan.session is None or not valid_conversation_id(plan.session):
                raise ValueError
        elif session is not None:
            plan.session = None  # The plan confirmed the resume. The result still comes from the tool.
        elif "session" in plan.model_fields_set:
            raise ValueError
    except ValueError:
        raise _RefusalError(f"{tool.id} plan failed: invalid plan") from None
    return plan


def _plan_caches(home: Path, settings: PersonalisationSettings, request: Request, layout: RunLayout, *, enabled: bool) -> dict[str, str | None]:
    if not enabled:
        return {}
    accounts = [_home.home_path(account.config_dir, home) for account in settings.agents if account.config_dir is not None]
    protected = [home, *accounts, request.repo or request._checkout, request._checkout, Path(layout.directory)]
    return package_caches(Path.home(), os.environ, protected=protected)


def _git(worktree: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    command = shutil.which("git")
    if command is None:
        raise _RefusalError("Git is needed to check the dispatch worktree")
    environment = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX"):
        environment.pop(name, None)
    try:
        return subprocess.run(
            [command, "-C", str(worktree), *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=environment,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=10,
            creationflags=hidden_creation_flags(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise _RefusalError(f"could not check Git worktree {worktree}") from None


def git_dirs(worktree: Path) -> tuple[Path, Path, Path]:
    result = _git(worktree, "rev-parse", "--show-toplevel", "--git-common-dir", "--absolute-git-dir")
    lines = result.stdout.splitlines()
    if result.returncode or len(lines) != 3:
        raise _RefusalError(f"{worktree} is not a Git worktree")
    top, common, git_dir = (_home.resolve_directory(worktree / line) for line in lines)
    return top, common, git_dir


def review_unchanged(worktree: Path, commit: str, *, include_ignored: bool = False) -> bool:
    if _git(worktree, "symbolic-ref", "-q", "HEAD").returncode != 1:
        return False
    head = _git(worktree, "rev-parse", "HEAD")
    status = _git(worktree, "status", "--porcelain", "--untracked-files=all", *(("--ignored",) if include_ignored else ()))
    return head.returncode == 0 and head.stdout.strip() == commit and status.returncode == 0 and not status.stdout


def _check_worktree_identity(request: Request) -> None:
    worktree, repo = request.worktree, request.repo
    if worktree is None:
        return
    assert repo is not None
    top, common, git_dir = git_dirs(worktree)
    if not _home.same_path(top, worktree):
        raise _RefusalError(f"{worktree} is not the Git worktree root")
    _, repo_common, _ = git_dirs(repo)
    if not _home.same_path(common, repo_common):
        raise _RefusalError(f"{worktree} is not a worktree of {request.repo}")
    if request.mode == "build" and _home.same_path(git_dir, common):
        raise _RefusalError("builds run in a linked worktree; create one with git worktree add")


def _check_worktree(home: Path, request: Request, key: str, *, contained: bool, pinned_commit: str | None, generated: Path | None) -> str | None:
    if generated is None:
        _check_worktree_identity(request)
    _journal.reconcile(home, recover_contained=contained)
    if request.task_key is not None:
        assert request.repo is not None
        holding = _journal.task_dispatch(home, request.repo, request.task_key, skip=request.resume)
        if holding is not None:
            raise _RefusalError(f"active dispatch for this task: {holding}")
    if conflict := _journal.worktree_conflict(home, key):
        id, _ = conflict
        raise _RefusalError(f"{request.worktree} has unsettled dispatch {id}")
    if request.commit is None:
        return None
    commit = pinned_commit or _resolve_review_commit(request._checkout, request.commit)
    if not review_unchanged(request._checkout, commit):
        raise _RefusalError("reviews need a clean, detached worktree at the requested commit")
    return commit


def _resolve_review_commit(root: Path, revision: str) -> str:
    resolved = _git(root, "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}")
    if resolved.returncode:
        raise _RefusalError(f"review commit {revision!r} not found")
    return resolved.stdout.strip()


def _remove_review_checkout(repo: Path, worktree: Path, commit: str, git_dir: str) -> str:
    with suppress(DispatchError, OSError, ValueError):
        temp = repo / ".legion" / "temp"
        if _home.same_path(worktree.parent, temp) and _home.owner_path_safe(worktree / ".git", repo):
            if not worktree.exists():
                return ""
            top, common, actual = git_dirs(worktree)
            _, repo_common, _ = git_dirs(repo)
            if (
                _home.same_path(top, worktree)
                and _home.same_path(common, repo_common)
                and _home.same_path(actual.parent, common / "worktrees")
                and _home.same_path(actual, Path(git_dir))
                and review_unchanged(worktree, commit, include_ignored=True)
                and _git(repo, "worktree", "remove", "--", str(worktree)).returncode == 0
            ):
                return ""
    return f"Review checkout kept for inspection: {worktree}"


@contextmanager
def _prepare_review(request: Request, worktree: Path | None) -> Iterator[tuple[Request, str | None, str | None]]:
    if worktree is None:
        yield request, None, None
        return
    repo = request.repo
    assert repo is not None
    if not _home.owner_path_safe(worktree, repo):
        raise _RefusalError(_home.link_refusal(worktree))
    if worktree.exists():
        raise _RefusalError(f"review checkout path already exists: {worktree}")
    assert request.commit
    commit = _resolve_review_commit(repo, request.commit)
    worktree.parent.mkdir(parents=True, exist_ok=True)
    _target_git.check_review_index(repo, commit, worktree.parent)
    git_dir = None
    try:
        if _git(repo, "worktree", "add", "--detach", "--no-checkout", "--", str(worktree), commit).returncode:
            raise _RefusalError("Git could not create the detached review checkout")
        _, _, directory = git_dirs(worktree)
        git_dir = str(directory)
        _target_git.populate_review_checkout(worktree, commit)
        yield request.model_copy(update={"worktree": worktree}), commit, git_dir
    except Exception as error:
        warning = f"Inspect the review checkout path: {worktree}" if git_dir is None else _remove_review_checkout(repo, worktree, commit, git_dir)
        if warning:
            raise _RefusalError(f"{error}. {warning}") from None
        raise


@contextmanager
def _prepare_build(worktree: Path | None) -> Iterator[None]:
    if worktree is None:
        yield
        return
    worktree.mkdir()
    try:
        _target_git.initialize_build(worktree)
        yield
    except BaseException as error:
        try:
            shutil.rmtree(worktree, onexc=partial(_home.unlink_readonly, worktree))
        except OSError:
            raise _RefusalError(f"{error}. Inspect the build folder: {worktree}") from None
        raise


def _check_build_path(path: Path, generated: Path | None) -> None:
    # Python 3.12 raises RuntimeError on a link loop. The lexical link walk refuses it.
    with suppress(RuntimeError):
        if generated is not None and (_home.is_under(path, generated) or _home.is_under(_home.resolve_directory(path), _home.resolve_directory(generated))):
            raise _RefusalError(f"{path} is inside the Legion build folder {generated}; put the brief and outputs beside it")


def _build_folder(request: Request, previous: dict | None) -> Path | None:
    generated = None
    if previous is not None and "generated" in previous:
        generated = Path(previous["worktree"])
    elif request.worktree is None and request.commit is None:
        generated = request.report.with_name(request.report.name + ".files")
    if request.repo is None and not request.report.parent.is_dir():
        _check_build_path(request.report, generated)
        raise _RefusalError(f"report folder does not exist: {request.report.parent}")
    return generated


def _outputs(home: Path, request: Request, plan: _Plan, destination: Placement, root: Path | None, generated: Path | None) -> tuple[Path, Path, Path, Path, dict[str, str]]:
    temp = root / ".legion" / "temp" if root is not None else None
    report = request.report
    stdout, log, last = (report.with_name(report.name + suffix) for suffix in (".stdout.md", ".log", ".last.md"))
    if any("\0" in arg for arg in plan.args):
        label = {"container": "Contained", "ssh": "remote", "local": "local"}[destination]
        raise _RefusalError(f"invalid {label} dispatch plan")
    fallback = {"report": report, "stdout": stdout, "last": last}[plan.fallback]
    streams = _exchange.stream_destinations(str(log), stdout_fallback=str(fallback) if fallback == stdout else None)
    outputs = (report, stdout, log, fallback, *(Path(path) for path in streams))
    if request.mode == "build":
        outputs += (_journal.unimported_bundle(report, request.id),)
    if generated is not None and request.resume is None:
        outputs += (generated,)
    for path in dict.fromkeys((request.brief, *outputs)):
        _check_build_path(path, generated)
        if temp is not None and not _home.is_under(path, temp):
            raise _RefusalError(f"{path} must be inside {temp}")
        if not _home.owner_path_safe(path, root or Path(path.anchor)):
            raise _RefusalError(_home.link_refusal(path))
    if not request.brief.is_file():
        raise _RefusalError(f"brief is not a file: {request.brief}")
    reserved = _journal.reserved_outputs(home)
    for path in dict.fromkeys(outputs):
        if _home.same_path(path, request.brief) or path.exists():
            raise _RefusalError(f"output exists: {path}")
        if path in reserved:
            raise _RefusalError(f"output is reserved by an active dispatch: {path}")
    return report, stdout, log, fallback, streams


def matches_launch_account(launch: Mapping[str, object], worker: ResolvedWorker, bound_account: list[str | None]) -> bool:
    if launch.get("identity") != worker.identity or launch.get("fingerprint") != bound_account:
        return False
    if worker.alias is not None:
        return parse_worker(launch.get("worker"))[1] == worker.alias
    return launch.get("worker") == worker.selector


def _receipt_warning(launch: Mapping[str, object], worktree: str) -> str | None:
    folder = f"Legion build folder: {worktree}" if "generated" in launch else None
    return "\n".join(part for part in (folder, launch.get("attachment_warning"), launch.get("backup_warning")) if isinstance(part, str)) or None


def _repeat(home: Path, request: Request, row: _journal.Row) -> Receipt:
    previous = json.loads(row["request"])
    launch = json.loads(row["launch"])
    selected = account_and_worker(home, request.account)
    if selected is None or not matches_launch_account(launch, selected[1], fingerprint(home, *selected)) or launch.get("attachment_identity") != _attachments.identity(request.attachments):
        raise _RefusalError(f"dispatch {request.id} exists with other inputs; choose a new id")
    previous["commit"] = launch.get("requested_commit", launch.get("commit"))
    previous["resume"] = launch.get("resume")
    if launch.get("linked_after_start"):
        previous.pop("task_key", None)
    warning = _receipt_warning(launch, previous["worktree"])
    if "review_git_dir" in launch or "generated" in launch:
        previous["worktree"] = None
    inputs = request.model_dump(exclude={"id", "attachments"})
    if previous["resume"] is not None and request.task_key is None:
        inputs["task_key"] = previous.get("task_key")
    for key, value in inputs.items():
        stored = previous.get(key)
        if isinstance(value, Path) and isinstance(stored, str) and _home.same_path(value, Path(stored)):
            continue
        if value != stored:
            raise _RefusalError(f"dispatch {request.id} exists with other inputs; choose a new id")
    metadata = {key: previous[key] for key in ("account", "tool", "model", "report", "fallback", "stdout", "log")}
    return Receipt.model_validate(
        {
            **metadata,
            "effort": previous.get("effort"),
            "id": row["id"],
            "state": row["state"],
            "runner_pid": row["runner_pid"],
            "guest_check_pending": launch.get("guest_check_pending", False),
            "skip": True,
            "warning": warning,
        }
    )


def _spawn(home: Path, request: Request, *, stdout: Path | None, log: Path, cwd: Path) -> int | None:
    created: list[tuple[Path, os.stat_result]] = []
    opening: Path | None = None
    try:
        for opening in (stdout, log):
            if opening is None:
                continue
            with opening.open("xb") as stream:
                created.append((opening, os.fstat(stream.fileno())))
        opening = None
        runner = spawn_detached(
            [sys.executable, "-I", "-m", "legion.cli", "--home", str(home), "_dispatch-run", request.id],
            cwd=cwd,
            stdin=None,
            stdout=stdout,
            stderr=log,
            environment=member_environment(request.brief),
        )
    except (DetachError, OSError) as error:
        if opening is not None:
            reason = f"output exists: {opening}" if isinstance(error, FileExistsError) else f"runner did not start: could not open output {opening}: {error}"
        else:
            detail = str(error)
            reason = detail if detail.startswith("this host does not let a run outlive it:") else f"runner did not start: {detail}"
        for path, original in created:
            with suppress(OSError):
                current = path.stat(follow_symlinks=False)
                if stat.S_ISREG(current.st_mode) and current.st_size == 0 and os.path.samestat(original, current):
                    path.unlink()  # file-ok: one try; after a wait the path may hold another file
        with suppress(DispatchError, OSError, ValueError):
            _journal.fail_unclaimed(home, request.id, reason)
        raise _RefusalError(reason) from None
    if runner is None:
        return None
    with suppress(DispatchError, OSError, ValueError):
        _journal.record_spawn_identity(home, request.id, runner.pid, runner.create_time())
    return runner.pid


def guest_account(home: Path, agent: Agent, repo: Path, worktree: Path) -> Path:
    _, common, _ = git_dirs(repo)
    _, worktree_common, git_dir = git_dirs(worktree)
    return _security.guest_folder(home, agent, _settings_io.load(home), (repo, worktree, common, worktree_common, git_dir))


def _resume_record(home: Path, request: Request, worker: ResolvedWorker, bound_account: list[str | None]) -> tuple[Request, str | None, dict | None]:
    if request.resume is None:
        return request, None, None
    prior = _journal.get(home, request.resume)
    if prior is not None:
        previous = json.loads(prior["launch"])
        session = prior["session_id"]
        original = json.loads(prior["request"])
        repo = _journal.project(prior)
        worktree = request.worktree
        same_worktree = worktree is None if "generated" in previous else worktree is not None and _home.same_path(Path(original["worktree"]), worktree)
        if (
            previous.get("remote_outcome") == "collected"
            and session
            and valid_conversation_id(session)
            and "review_git_dir" not in previous
            and (repo is request.repo or (repo is not None and request.repo is not None and _home.same_path(repo, request.repo)))
            and same_worktree
            and matches_launch_account(previous, worker, bound_account)
            and original["account"] == request.account
        ):
            prior_key = original.get("task_key")
            if request.task_key is None:
                request = request.model_copy(update={"task_key": prior_key})
            elif prior_key is None:
                raise _RefusalError(f"resume cannot add task key {request.task_key}; start a fresh dispatch")
            elif request.task_key != prior_key:
                raise _RefusalError(f"resume keeps task key {prior_key}")
            return request, session, previous | {"worktree": original["worktree"]}
    raise _RefusalError(f"cannot resume {request.resume}; use a settled dispatch with a session on the same account, worker and worktree; omit worktree for a folder Legion made")


def _check_brief(request: Request, target: _target_git.Target, *, root: Path) -> None:
    brief = _files.read_text(request.brief, errors="surrogateescape")
    if name := _brief_paths.unseen_path(brief, root, request.repo or root, partial(_target_git.commit_paths, target)):
        raise DispatchError(f"The member cannot see {name}. Add it to attachments and refer to it by inbox basename.")


def _limited_launch(plan: _Plan, request: Request, layout: RunLayout, destination: Placement, caches: Mapping[str, str | None]) -> dict[str, object]:
    fields: dict[str, object] = {}
    if plan.limited and destination == "local":
        temp = str(layout.directory / "tmp")
        fields["environment"] = {
            **caches,
            "TEMP": temp,
            "TMP": temp,
            "TMPDIR": temp,
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "commit.gpgsign",
            "GIT_CONFIG_VALUE_0": "false",
        }
        fields["commit_title"] = request.task
    return fields


def _prepare_run_folder(home: Path, directory: Path) -> str | None:
    if not _home.owner_path_safe(directory, home):
        raise _RefusalError(_home.link_refusal(directory))
    if not directory.exists():
        return None
    refusal = f"Cannot reuse {directory}. The folder may hold work or be open in a program."
    try:
        recovery = {KEEP_CHECKOUT, RESULT, STARTED, SUPERVISOR}
        marked = any(os.path.normcase(entry.name) in recovery for entry in directory.iterdir())
        if _journal.run_folder_protected(home, directory.name, marked=marked):
            raise _RefusalError(refusal)
        backup = move_to_backup(home, directory)
    except OSError:
        raise _RefusalError(refusal) from None
    warning = f"Moved the earlier run folder {directory} to {backup}."
    print(warning, file=sys.stderr, flush=True)
    return warning


def _reserve_and_spawn(
    home: Path,
    request: Request,
    agent: Agent,
    worker: ResolvedWorker,
    plan: _Plan,
    caches: dict[str, str | None],
    previous: Mapping[str, object] | None,
    guardian: GuardianLaunch,
    container: _contained.Container | None,
    layout: RunLayout,
    remote: _RemoteRun | None,
    bound_account: list[str | None],
    snapshot: _attachments.Snapshot,
    pinned_commit: str | None,
    review_git_dir: str | None,
    generated: Path | None,
    preparing: ExitStack,
) -> Receipt:
    worktree = request._checkout
    root = request.repo if review_git_dir is not None or generated is not None else worktree
    key = os.path.normcase(str(worktree))
    commit = _check_worktree(home, request, key, contained=container is not None, pinned_commit=pinned_commit, generated=generated)
    destination = worker.kind
    report, stdout, log, fallback, streams = _outputs(home, request, plan, destination, root, generated)
    if generated is not None and not _home.owner_path_safe(generated / ".git", root or Path(generated.anchor)):
        raise _RefusalError(_home.link_refusal(generated / ".git"))
    preparing.enter_context(_prepare_build(generated if request.resume is None else None))
    if generated is not None and not (generated / ".git").is_dir():
        raise _RefusalError(f"Git build folder is missing or changed: {generated}")
    placement_repo = request.repo or worktree
    folder = guest_account(home, agent, placement_repo, worktree) if container is not None else None
    captured = _target_git.capture(worktree, review_commit=commit, check_inputs=partial(_check_brief, request, root=root or worktree))
    commit = captured.commit
    launch = {
        "args": plan.args,
        "fingerprint": bound_account,
        "commit": commit,
        "resume": request.resume,
        "worker": worker.selector,
        "guest_check_pending": True,
        "ref": captured.ref,
        "stdin": plan.stdin == "brief",
        "remote": "pending",
        "run_token": layout.directory.name,
        **plan.model_dump(include={"session", "check"}, exclude_none=True),
        **_limited_launch(plan, request, layout, destination, caches),
    }
    if container is not None:
        assert folder is not None
        directories = placement_directories(placement_repo, folder)
        if previous is not None and (previous.get("engine") != container.engine or previous.get("endpoint") != container.endpoint or previous.get("placement_directories") != directories):
            raise _RefusalError(f"cannot resume {request.resume}; the Contained placement changed")
        launch.update(
            image=container.image,
            container_owner=uuid4().hex,
            placement_directories=directories,
            docker=str(container.docker),
            devcontainer=str(container.devcontainer),
            endpoint=container.endpoint,
            engine=container.engine,
            runtime_secrets=list(container.runtime_secrets),
        )
    if remote is not None:
        launch.update(identity=remote.identity, root=remote.root, os=remote.system)
    if request.commit != commit:
        launch["requested_commit"] = request.commit
    if review_git_dir is not None:
        launch["review_git_dir"] = review_git_dir
    if generated is not None:
        launch["generated"] = True
    launch.update(snapshot.metadata)
    # Bind the final decision and reservation against concurrent settings writes.
    with _settings_io.writer(home):
        if account_and_worker(home, request.account) != (agent, worker) or fingerprint(home, agent, worker) != bound_account:
            raise _RefusalError("the account changed during admission; dispatch again")
        if container is not None and (folder is None or not _home.same_path(guest_account(home, agent, placement_repo, worktree), folder)):
            raise _RefusalError("the account folder changed during admission; dispatch again")
        if destination == "local" and (backup_warning := _prepare_run_folder(home, Path(layout.directory))):
            launch["backup_warning"] = backup_warning
        _journal.reserve(
            home,
            request.id,
            repo=str(request.repo) if request.repo is not None else None,
            worktree=str(worktree),
            worktree_key=key,
            brief=str(request.brief),
            task=request.task,
            kind=request.kind,
            task_key=request.task_key,
            intent=request.intent,
            report=str(report),
            stdout=str(stdout),
            log=str(log),
            fallback=str(fallback),
            streams=streams,
            temp=str(root / ".legion" / "temp" if root is not None else report.parent),
            account=request.account,
            tool=agent.tool,
            model=request.model,
            effort=request.effort,
            mode=request.mode,
            caller=guardian.guardian,
            launch_id=guardian.launch_id,
            expected_minutes=request.expected_minutes,
            launch=launch,
        )
        snapshot.reserved = True
    pid = _spawn(home, request, stdout=None if str(stdout) in streams else stdout, log=log, cwd=root or report.parent)
    return Receipt(
        id=request.id,
        state="starting",
        runner_pid=pid,
        account=agent.id,
        tool=agent.tool,
        model=request.model,
        effort=request.effort,
        report=str(report),
        fallback=str(fallback),
        stdout=str(stdout),
        log=str(log),
        guest_check_pending=True,
        skip=False,
        warning=_receipt_warning(launch, str(worktree)),
    )


def _require_no_update(home: Path) -> None:
    if _stop_event.stop_raised(home):
        raise _RefusalError("an update is running; try again after it")


def _require_repository(repo: Path | None) -> None:
    if repo is not None and not (repo / ".git").exists():
        raise _RefusalError(f"{repo} is not a Git repository")


def _require_orchestrated(repo: Path | None, *, check_tracked: bool = True) -> None:
    if repo is None:
        return
    # Check for dismissal before asking for current reads. Verify the tracked scaffold under the guard.
    missing = _repository.repository_mode(repo) == "none" if check_tracked else repo.is_dir() and not os.path.lexists(repo / ".legion")
    if missing:
        raise _RefusalError(_repository.MISSING_REPOSITORY_SETUP)


def close_dispatch(
    stores: Stores,
    id: str,
    caller: GuardianLaunch | None,
    *,
    progress: Callable[[str], None] | None = None,
    warn: Callable[[str], None] | None = None,
) -> str:
    home = stores.home
    if is_member(os.environ):
        raise _RefusalError("a member cannot close a dispatch")
    row = _journal.get(home, id)
    if row is None:
        raise DispatchError(f"unknown dispatch {id}")
    request = json.loads(row["request"])
    launch = json.loads(row["launch"])
    repo = _journal.project(row)
    report_progress = progress or partial(print, file=sys.stderr, flush=True)
    waiting = partial(report_progress, "Waiting for the repository...")
    with _guard.guard(repo, timeout=15, on_wait=waiting) if repo is not None else nullcontext() as guard:
        guardian = _repository.require_guardian(repo, stores, caller)
        result = _journal.close_dispatch(home, id)
        if result.startswith("closed:") and repo is not None and guard is not None:
            if git_dir := launch.get("review_git_dir"):
                # Settle ownership once. A repeated close must not remove a later checkout at this path.
                warning = _remove_review_checkout(repo, Path(request["worktree"]), launch["commit"], git_dir)
                if warning:
                    result += f"\n{warning}"
            warning = _activity.note(repo, guard, f"dispatch: closed {id}", guardian.guardian)
            if warning and warn is not None:
                warn(warning)

    account = request["account"]
    # Closing is final even if the account was removed or its quota is unavailable.
    with suppress(OSError, ValueError, RuntimeError, _settings_io.SettingsError):
        home = _home.resolve_directory(home)
        settings = _settings_io.load_unchecked(home)
        agent = next((agent for agent in settings.agents if agent.id == account and agent.tool == request["tool"]), None)
        if agent is not None:
            worker = resolve_worker(settings, agent.worker)
            if "fingerprint" not in launch or matches_launch_account(launch, worker, fingerprint(home, agent, worker)):
                probe = partial(probe_worker_account, worker, agent) if worker.kind == "ssh" else None
                limit_progress: Callable[[str], None] | None = (lambda account: report_progress(f"Checking limits for {account}...")) if progress is not None else None
                return f"{result}\n{limit_summary(home, agent, worker, guest_probe=probe, progress=limit_progress)}"
    return f"{result}\n{account}: unknown (account unavailable)"


def _preflight_contained(home: Path, request: Request, agent: Agent, selector: str, previous: Mapping[str, object] | None) -> _contained.Container:
    name = container_name(selector)
    if name is not None and request.repo is None:
        raise _RefusalError("a named container requires repo")
    if request.repo is not None:
        guest_account(home, agent, request.repo, request._checkout)

    def open_engine(record: container_environments.LockRecord | None) -> BaseEngine:
        if record is not None:
            assert name is not None
            container_environments.runtime_grant_payload(name, record.runtime_secrets, member_environment(request.brief))
        if previous is None:
            return BaseEngine()
        endpoint = previous.get("endpoint")
        if not isinstance(endpoint, str) or not _contained.local_endpoint(endpoint):
            raise _RefusalError(f"cannot resume {request.resume}; the Contained placement changed")
        engine = BaseEngine(endpoint=endpoint)
        if engine.id != previous.get("engine"):
            raise _RefusalError(f"cannot resume {request.resume}; the Contained placement changed")
        return engine

    return _contained.preflight(home=home, tool=agent.tool, name=name, repo=request.repo, worktree=request._checkout, open_engine=open_engine)


def _worker_changed(worker: str) -> _RefusalError:
    return _RefusalError(DIFFERENT_MACHINE.format(w=worker) + " Dispatch again when it is fixed.")


def _remote_reply(worker: str, system: WorkerSystem, verb: str, *operands: str, deadline: float) -> dict[str, object]:
    try:
        reply = workers.run(worker, system, verb, str(_exchange_archive.EXCHANGE_PROTOCOL), *operands, timeout=REMOTE_ADMISSION_SECONDS, deadline=deadline)
    except workers.WorkerError as error:
        raise _RefusalError(f"{error} Dispatch again when it is fixed.") from None
    hint = "Dispatch again when it is fixed."
    if reply.failure:
        raise _RefusalError(f"{FAILURES[reply.failure].format(w=worker)} {hint}")
    if reply.code:
        raise _RefusalError(f"{refusal(worker, reply.out)} {hint}")
    try:
        data = read_hello(reply.out) if verb == "hello" else json.loads(reply.out)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise _RefusalError(f"worker {worker}: invalid {verb} reply. {hint}")
    return data


def _preflight_remote(agent: Agent, worker: str, identity: str, system: WorkerSystem | None, token: str) -> _RemoteRun:
    try:
        system = require_system(worker, system)
    except workers.WorkerError as error:
        raise _RefusalError(str(error)) from None
    tool = get_tool(agent.tool)
    if reason := placement_refusal(tool, "ssh", system):
        raise _RefusalError(reason)
    deadline = time.monotonic() + REMOTE_ADMISSION_SECONDS
    hello = _remote_reply(worker, system, "hello", deadline=deadline)
    if hello.get("identity") != identity:
        raise _worker_changed(worker)
    os_name, root = hello.get("os"), hello.get("root")
    if os_name not in ("windows", "linux", "macos"):
        raise _RefusalError(f"worker {worker}: the worker operating system is not supported. Dispatch again when it is fixed.")
    if os_name != system:
        raise _worker_changed(worker)
    if hello.get("protocol") != _exchange_archive.EXCHANGE_PROTOCOL or not isinstance(root, str) or not root.isprintable():
        raise _RefusalError(f"worker {worker}: invalid hello reply. Dispatch again when it is fixed.")
    path = PureWindowsPath(root) if os_name == "windows" else PurePosixPath(root)
    if not path.is_absolute() or ".." in path.parts:
        raise _RefusalError(f"worker {worker}: invalid hello reply. Dispatch again when it is fixed.")
    if tool.minimum_member_version is not None:
        version = _remote_reply(worker, system, "versions", identity, deadline=deadline).get(tool.id)
        require_member_version(tool, version if isinstance(version, str) else None, f"worker {worker}")
    account = _remote_reply(worker, system, "account", identity, agent.id, deadline=deadline)
    if account.get("state") != "ok" or account.get("tool") != agent.tool:
        raise _RefusalError(f"account {agent.id} on {worker} is not ready; run legion account add {agent.tool} {agent.id} --remote {worker}.")
    return _RemoteRun(run_layout(path, token), identity, root, system)


def start(stores: Stores, request: Request, caller: GuardianLaunch | None, *, copy_progress: Callable[[str], None] | None = None) -> Receipt:
    request, receipt = _admit(stores, request, caller, copy_progress=copy_progress)
    found = attention(stores.home, request.repo, guardian=(caller.guardian if caller is not None else "") if request.repo is None else "")
    payload: _AttentionPayload = {"wait": found.wait, "collect": found.collect}
    if found.error is not None:
        payload["error"] = found.error
    receipt.attention = payload
    if not receipt.skip and request.repo is not None and request.task_key is None and request.resume is None:
        # The run already started. A failure while preparing the reminder must leave its receipt available.
        with suppress(Exception):
            items = _read.roadmap_items(_read.goals_list(request.repo))
            if any(not isinstance(item, Goal) and item.status not in ("done", "dropped") for item in items):
                reminder = "This run has no task link. Call dispatch with action: link, this id and task_key. For unrelated work, nothing is needed."
                receipt.warning = f"{receipt.warning}\n{reminder}" if receipt.warning else reminder
    return receipt


def link_dispatch(stores: Stores, id: str, task_key: str, caller: GuardianLaunch | None) -> str:
    if is_member(os.environ):
        raise DispatchError("a member cannot link a dispatch")
    row = _journal.get(stores.home, id)
    if row is None:
        raise DispatchError(f"unknown dispatch {id}")
    repo = _journal.project(row)
    if repo is None:
        raise DispatchError(f"dispatch {id} has no project")
    with _guard.guard(repo):
        _require_orchestrated(repo)
        _repository.require_guardian(repo, stores, caller)
        try:
            _, chain = _read.goals_show(repo, task_key)
        except StrategyError:
            raise DispatchError(f"no open task {task_key}") from None
        if not isinstance(chain[0], Task):
            raise DispatchError(f"{task_key} is not a task key")
        if any(isinstance(item, ClosedItem) or item.status in ("done", "dropped") for item in chain):
            raise DispatchError(f"task {task_key} is closed")
        return _journal.link_task(stores.home, repo, id, task_key)


# Staged with the files of the artifacts of the task, its milestone and its goal: all of them, or none.
def _stage(staged: ExitStack, home: Path, request: Request, checkout: Path, progress: Callable[[str], None] | None) -> _attachments.Snapshot:
    found, warning = {}, None
    if request.repo is not None and request.task_key is not None:
        try:
            found = {entry.id: entry for entry in goals_show(request.repo, request.task_key).artifacts or []}
            warning = _not_supplied([identifier for identifier, entry in found.items() if entry.missing])
        except (StrategyError, OSError, ValueError):
            warning = "Agreed files not supplied: the task could not be read."
    files = [(Path(str(entry.folder)), name) for entry in found.values() for name in entry.files or []]
    stage = partial(_attachments.stage, home, request.repo or checkout, checkout, request.attachments, progress=progress)
    try:
        snapshot = staged.enter_context(stage(agreed=files))
    except _attachments.AttachmentError:
        if not files:
            raise
        # A fault of a named file fails here again.
        snapshot, warning = staged.enter_context(stage()), _not_supplied(list(found))
    if warning:
        snapshot.metadata["agreed_warning"] = warning
        snapshot.metadata["attachment_warning"] = "\n".join(str(line) for line in (snapshot.metadata.get("attachment_warning"), warning) if line)
    return snapshot


def _not_supplied(ids: list[str]) -> str | None:
    return f"Agreed files not supplied: {', '.join(ids)}." if ids else None


@contextmanager
def _admission_guard(stores: Stores, request: Request, guardian: GuardianLaunch) -> Iterator[None]:
    repo = request.repo
    _require_repository(repo)
    with _guard.guard(repo) if repo is not None else nullcontext() as guard:
        _require_orchestrated(repo)
        _repository.require_guardian(repo, stores, guardian)
        _require_no_update(stores.home)
        yield
        if repo is not None and guard is not None:
            suffix = f" for {request.task_key}" if request.task_key is not None else ""
            _activity.note(repo, guard, f"dispatch: started {request.id}{suffix}", guardian.guardian)


def _admit(stores: Stores, request: Request, caller: GuardianLaunch | None, *, copy_progress: Callable[[str], None] | None) -> tuple[Request, Receipt]:
    home = stores.home
    try:
        if is_member(os.environ):
            raise _RefusalError("a member cannot dispatch another member")
        request = _normalize(request)
        _require_orchestrated(request.repo, check_tracked=False)
        guardian = _repository.require_guardian(request.repo, stores, caller)
        container = None
        # A repeat checks the project and recorded account binding without contacting a worker.
        _security.project_settings(request.repo)
        if row := _journal.get(home, request.id):
            return request, _repeat(home, request, row)
        repo = request.repo
        review_tree = repo / ".legion" / "temp" / f"review-{uuid4().hex}" if repo is not None and request.commit is not None and request.worktree is None else None
        layout: RunLayout | None = None
        remote = None
        # Copy before taking either admission lock. Abandoned copies are cleaned up after both locks are released.
        with ExitStack() as staged:
            try:
                settings = _settings_io.load(home)
                selected = _account_and_worker(settings, request.account)
                if selected is None:
                    raise _RefusalError(f"unknown account '{request.account}'")
                agent, worker = selected
                tool = get_tool(agent.tool)
                if tool.member is None:
                    raise _RefusalError(f"Tool {agent.tool} cannot run as a member. Choose a member account.")
                bound_account = fingerprint(home, agent, worker)
                destination = worker.kind
                request, session, previous = _resume_record(home, request, worker, bound_account)
                generated = _build_folder(request, previous)
                token = _exchange.run_token(os.path.normcase(str(review_tree or generated or request._checkout)))
                program = None
                if destination == "container":
                    layout = guest_layout(token)
                else:
                    _require_repository(request.repo)
                    _require_no_update(home)
                    _check_worktree_identity(request)
                    if destination == "ssh":
                        assert worker.alias is not None
                        assert worker.identity is not None
                        remote = _preflight_remote(agent, worker.alias, worker.identity, worker.system, token)
                        layout = remote.layout
                        if previous is not None:
                            root, prior_token = previous.get("root"), previous.get("run_token")
                            if not isinstance(root, str) or not isinstance(prior_token, str) or run_layout(type(layout.repo)(root), prior_token).repo != layout.repo:
                                raise _RefusalError(f"cannot resume {request.resume}; the worker checkout path changed. Start a fresh dispatch with a new id.")
                    else:
                        program = target(agent, tool, home, worker=worker)
                        require_local_member_version(tool, program)
                        layout = run_layout(_exchange.local_run_base(home), token)
                caches = _plan_caches(home, settings, request, layout, enabled=destination == "local")
                plan = _plan(tool, settings, request, session, layout, placement=destination, caches=caches)
                plan.require_local_version(tool, program)
                if destination == "container":
                    _require_no_update(home)
                    selector = previous["worker"] if previous is not None else worker.selector
                    container = _preflight_contained(home, request, agent, selector, previous)
                checkout = generated or request._checkout
                snapshot = _stage(staged, home, request, checkout, copy_progress)
            except (
                DispatchError,
                _attachments.AttachmentError,
                SecurityError,
                _settings_io.SettingsError,
                AccountError,
                LauncherError,
                RunRefusalError,
                OSError,
                ValueError,
            ):
                if row := _journal.get(home, request.id):
                    return request, _repeat(home, request, row)
                raise
            with dispatch_lock(home, progress=copy_progress):
                _security.project_settings(request.repo)
                if row := _journal.get(home, request.id):
                    return request, _repeat(home, request, row)
                assert layout is not None
                with _admission_guard(stores, request, guardian), ExitStack() as preparing:
                    _journal.retry_attachment_cleanup(home)
                    if worker.kind == "local":
                        target(agent, get_tool(agent.tool), home, worker=worker)
                    prepared, commit, git_dir = preparing.enter_context(_prepare_review(request, review_tree))
                    prepared = prepared.model_copy(update={"worktree": generated or prepared.worktree})
                    receipt = _reserve_and_spawn(
                        home,
                        prepared,
                        agent,
                        worker,
                        plan,
                        caches,
                        previous,
                        guardian,
                        container,
                        layout,
                        remote,
                        bound_account,
                        snapshot,
                        commit,
                        git_dir,
                        generated,
                        preparing,
                    )
                    return request, receipt
    except (
        _RefusalError,
        _attachments.AttachmentError,
        _repository.RepositoryError,
        SecurityError,
        _settings_io.SettingsError,
        AccountError,
        LauncherError,
        RunRefusalError,
        OSError,
        ValueError,
    ) as error:
        raise DispatchError(_admission_message(error, home, caller)) from None


def _admission_message(error: Exception, home: Path, caller: GuardianLaunch | None) -> str:
    if not isinstance(error, NewTerminalError):
        return " ".join(str(error).split())
    command = legion_hint(home)
    if caller is not None:
        if caller.session_id:
            command += f" --session {caller.session_id}"
        else:
            command += f" --repo {owner_shell_literal(str(caller.repo))} --guardian {caller.guardian}"
    return f"{error.retry(command)}\n\nThen retry the dispatch."
