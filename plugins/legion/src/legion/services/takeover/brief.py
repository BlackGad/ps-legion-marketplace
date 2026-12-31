import codecs
import os
import stat
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import BaseModel

from legion.core import _files
from legion.core._home import (
    owner_path_safe,
    same_path,
)
from legion.core._launch_record import GuardianLaunch, is_member
from legion.core._place import find_place
from legion.core._strategy_models import Milestone
from legion.core._settings_io import DAMAGE_HINT, repairable
from legion.core._settings_models import placement, resolve_worker
from legion.services.limits._summary import limit_summary
from legion.services.repository._repository import (
    PROJECT_FILE,
    RepositoryError,
    RepositoryMode,
    repository_mode,
    require_launch,
)
from legion.services.sessions._session_handoff import HandoffState
from legion.services.sessions._session_store import SessionStore
from legion.services.status._models import SettingsState
from legion.services.status._settings import read_settings_state
from legion.services.strategy import StrategySummary, _activity
from legion.services.takeover.dispatches import (
    DispatchStatus,
    RecentDispatchStatus,
    dispatch_status,
    recent_dispatch_status,
)
from legion.services.takeover.repository import project_file_problems, repository_tag

FILE_BYTES = 16 * 1024
MAX_ITEMS = 50
FULL_TAKEOVER = "legion mcp status -p view takeover -p full true"
WORKFLOW = Path(".legion/configuration/workflow.md")


class BriefRepository(BaseModel):
    root: str
    mode: RepositoryMode
    newest_tag: str | None


class BriefAccount(BaseModel):
    id: str
    tool: str


class BriefLaunch(BaseModel):
    guardian: str
    account: str
    tool: str
    session: str | None


class BriefFile(BaseModel):
    path: str | None
    state: HandoffState = "ok"
    text: str | None = None
    truncated: bool = False


class BriefCollection[Item](BaseModel):
    items: list[Item]
    partial: bool
    full_read: str | None


class BriefStrategy(StrategySummary):
    finished_milestones: list[Milestone]
    partial: bool
    full_read: str | None
    tags: dict[str, str]
    interrupted: str | None


class TakeoverBrief(BaseModel):
    repository: BriefRepository
    launch: BriefLaunch
    settings: SettingsState
    accounts: BriefCollection[BriefAccount]
    limits: list[str]
    files: dict[str, BriefFile]
    tags: dict[str, str]
    strategy: BriefStrategy
    dispatches: BriefCollection[DispatchStatus]
    recent_dispatches: list[RecentDispatchStatus]
    warnings: list[str]


def _read_file(path: Path, root: Path) -> BriefFile:
    try:
        if not owner_path_safe(path, root) or not stat.S_ISREG(path.stat().st_mode):
            return BriefFile(path=str(path), state="unreadable")
        with _files.open_read(path) as stream:
            data = stream.read(FILE_BYTES + 1)
        truncated = len(data) > FILE_BYTES
        # An incomplete code point at the preview boundary belongs to the omitted text.
        decoder = codecs.getincrementaldecoder("utf-8-sig")()
        return BriefFile(path=str(path), text=decoder.decode(data[:FILE_BYTES], final=not truncated), truncated=truncated)
    except FileNotFoundError:
        return BriefFile(path=str(path), state="missing")
    except (OSError, UnicodeError):
        return BriefFile(path=str(path), state="unreadable")


def _collection[T](items: list[T], command: str, *, full: bool = False, read_failed: bool = False) -> BriefCollection[T]:
    partial = read_failed or (not full and len(items) > MAX_ITEMS)
    return BriefCollection(items=items if full else items[:MAX_ITEMS], partial=partial, full_read=command if partial else None)


def _strategy(repo: Path, *, full: bool) -> BriefStrategy:
    current, finished, tags, interrupted = _activity.strategy_brief(repo)
    partial = not full and max(len(current.tasks), len(current.waiting), len(current.on_its_own), len(finished)) > MAX_ITEMS
    return BriefStrategy(
        goal=current.goal,
        finished_milestones=finished if full else finished[:MAX_ITEMS],
        milestone=current.milestone,
        tasks=current.tasks if full else current.tasks[:MAX_ITEMS],
        waiting=current.waiting if full else current.waiting[:MAX_ITEMS],
        on_its_own=current.on_its_own if full else current.on_its_own[:MAX_ITEMS],
        backlog=current.backlog,
        next=current.next,
        next_problem=current.next_problem,
        partial=partial,
        full_read=FULL_TAKEOVER if partial else None,
        tags=tags,
        interrupted=interrupted,
    )


def takeover_brief(folder: Path, sessions: SessionStore, caller: GuardianLaunch | None, *, progress: Callable[[str], None] | None = None, full: bool = False) -> TakeoverBrief:
    home = sessions.home
    if is_member(os.environ):
        raise RepositoryError("Legion members cannot read a takeover brief.")
    place = find_place(folder, home)
    receipt = require_launch(caller, place.main)
    repo = place.main
    reading = read_settings_state(home)
    settings = reading.settings
    settings_warnings = [DAMAGE_HINT] if reading.state.state == "invalid" and repairable(home, reading.problems) else []
    launch = BriefLaunch(guardian=receipt.guardian, account=receipt.account, tool=receipt.tool, session=receipt.session_id or None)
    accounts = [BriefAccount(id=agent.id, tool=agent.tool) for agent in settings.agents] if settings else []
    limits: list[str] = []
    local_accounts = [(agent, resolve_worker(settings, agent.worker)) for agent in settings.agents if placement(agent) == "local"] if settings else []
    if local_accounts:
        with ThreadPoolExecutor(max_workers=len(local_accounts)) as executor:
            limits = list(executor.map(lambda account: limit_summary(home, *account, progress=progress), local_accounts))
    repo_files = {
        "project": repo / PROJECT_FILE,
        "scripts": repo / ".legion/scripts/index.md",
    }
    files = {key: _read_file(path, repo) for key, path in repo_files.items()}
    tags: dict[str, str] = {}
    handoff_warning = []
    if launch.session:
        handoff = sessions.read_handoff(launch.session)
        data = handoff.text.encode("utf-8") if handoff.text is not None and handoff.state != "damaged" else None
        truncated = data is not None and len(data) > FILE_BYTES
        preview = data[:FILE_BYTES].decode("utf-8", errors="ignore") if data is not None else None
        files["handoff"] = BriefFile(path=str(handoff.path), state=handoff.state, text=preview, truncated=truncated)
        if handoff.state == "missing" or (data is not None and not truncated):
            tags = handoff.tags
        if handoff.state in {"damaged", "unreadable"}:
            handoff_warning.append(handoff.message)
    dispatch_warnings: list[str] = []
    dispatches = dispatch_status(repo, home, dispatch_warnings)
    if not same_path(place.worktree, repo):
        dispatches.extend(dispatch_status(place.worktree, home, dispatch_warnings))
    dispatch_read_failed = bool(dispatch_warnings)
    recent = recent_dispatch_status(repo, home, dispatch_warnings)
    if not same_path(place.worktree, repo):
        recent.extend(recent_dispatch_status(place.worktree, home, dispatch_warnings))
        recent = sorted(recent, key=lambda run: run.ended, reverse=True)[:20]
    mode = repository_mode(repo)
    repository_warnings = [f"{problem['problem']}. {problem['fix']}." for problem in project_file_problems(repo)]
    strategy = _strategy(repo, full=full)
    tag = repository_tag(repo, repository_warnings) if mode != "none" else None
    return TakeoverBrief(
        repository=BriefRepository(root=str(repo), mode=mode, newest_tag=tag),
        launch=launch,
        settings=reading.state,
        accounts=_collection(accounts, "legion account list --json"),
        limits=limits,
        files=files,
        tags=tags,
        strategy=strategy,
        dispatches=_collection(dispatches, FULL_TAKEOVER, full=full, read_failed=dispatch_read_failed),
        recent_dispatches=recent,
        warnings=settings_warnings + dispatch_warnings + handoff_warning + repository_warnings,
    )
