import codecs
import os
import stat
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from legion.core._home import (
    find_repo_root,
    legion_home,
    owner_path_safe,
    resolve_directory,
    same_path,
    settings_path,
)
from legion.core._knowledge_index import hub_block, knowledge_hub
from legion.core._launch_record import read_guardian_launch
from legion.core._run import is_member
from legion.services.channels._inbox import has_pending
from legion.services.limits import AccountLimits, LimitsError, limits
from legion.services.repository import _lease
from legion.services.repository._repository import (
    PROJECT_FILE,
    RepositoryError,
    RepositoryMode,
    code_root,
    repository_mode,
)
from legion.services.status import (
    DispatchStatus,
    SettingsState,
    dispatch_status,
    read_settings_state,
)
from legion.services.strategy import StrategySummary, summary

FILE_BYTES = 16 * 1024
MAX_ITEMS = 50
FULL_STATUS = "legion status --json"


class BriefRepository(BaseModel):
    root: str
    mode: RepositoryMode


class BriefAccount(BaseModel):
    id: str
    tool: str


class BriefLaunch(BaseModel):
    guardian: str
    account: str
    tool: str
    channel: str


class BriefFile(BaseModel):
    path: str
    state: Literal["ok", "missing", "unreadable"] = "ok"
    text: str | None = None
    truncated: bool = False


class BriefCollection[Item](BaseModel):
    items: list[Item]
    partial: bool
    full_read: str | None


class BriefStrategy(StrategySummary):
    partial: bool
    full_read: str | None


class BriefLimits(AccountLimits):
    partial: bool
    full_read: str | None


class BriefKnowledge(BaseModel):
    index: str
    text: str
    partial: bool


class TakeoverBrief(BaseModel):
    repository: BriefRepository
    launch: BriefLaunch
    settings: SettingsState
    accounts: BriefCollection[BriefAccount]
    files: dict[str, BriefFile]
    strategy: BriefStrategy
    dispatches: BriefCollection[DispatchStatus]
    knowledge: BriefKnowledge | None
    inbox_pending: bool
    limits: BriefLimits | None
    warnings: list[str]


def _read_file(path: Path, root: Path) -> BriefFile:
    try:
        if not owner_path_safe(path, root) or not stat.S_ISREG(path.stat().st_mode):
            return BriefFile(path=str(path), state="unreadable")
        with path.open("rb") as stream:
            data = stream.read(FILE_BYTES + 1)
        truncated = len(data) > FILE_BYTES
        # An incomplete code point at the preview boundary belongs to the omitted text.
        decoder = codecs.getincrementaldecoder("utf-8-sig")()
        return BriefFile(path=str(path), text=decoder.decode(data[:FILE_BYTES], final=not truncated), truncated=truncated)
    except FileNotFoundError:
        return BriefFile(path=str(path), state="missing")
    except (OSError, UnicodeError):
        return BriefFile(path=str(path), state="unreadable")


def _collection[T](items: list[T], *, read_failed: bool = False) -> BriefCollection[T]:
    partial = len(items) > MAX_ITEMS or read_failed
    return BriefCollection(items=items[:MAX_ITEMS], partial=partial, full_read=FULL_STATUS if partial else None)


def _strategy(repo: Path) -> BriefStrategy:
    current = summary(repo)
    partial = max(len(current.tasks), len(current.waiting)) > MAX_ITEMS
    return BriefStrategy(
        goal=current.goal,
        milestone=current.milestone,
        tasks=current.tasks[:MAX_ITEMS],
        waiting=current.waiting[:MAX_ITEMS],
        backlog=current.backlog,
        partial=partial,
        full_read=FULL_STATUS if partial else None,
    )


def _limits(home: Path, launch: BriefLaunch) -> BriefLimits | None:
    try:
        (reading,) = limits(home, [launch.account])
    except LimitsError:
        return None
    if reading.tool != launch.tool:
        return None
    partial = len(reading.rows) > MAX_ITEMS
    return BriefLimits(
        account=reading.account,
        tool=reading.tool,
        running=reading.running,
        observed_at=reading.observed_at,
        rows=reading.rows[:MAX_ITEMS],
        partial=partial,
        full_read=f"legion limits --id {launch.account} --json" if partial else None,
    )


def takeover_brief(folder: Path, home: Path | None) -> TakeoverBrief:
    if is_member(os.environ):
        raise _lease.LeaseError("Legion members cannot read a takeover brief.")
    home = resolve_directory(legion_home(home))
    try:
        repo = resolve_directory(code_root(folder))
    except (OSError, RepositoryError):
        repo = find_repo_root(resolve_directory(folder))
    current = _lease.state(repo)
    lease = current.lease
    if current.state != "yours" or lease is None:
        raise _lease.LeaseError(f"Takeover brief requires the overseer lease ({current.state}). Run `legion lease take` from the appropriate session.")
    receipt = read_guardian_launch(home, lease.launch_id)
    if receipt is None or not same_path(receipt.repo, repo) or (receipt.lease.tool, receipt.lease.account) != (lease.tool, lease.account):
        raise _lease.LeaseError("Takeover brief requires the lease holder's launch receipt for this repository. Open it with Legion.")

    launch = BriefLaunch(guardian=receipt.guardian, account=lease.account, tool=lease.tool, channel=receipt.channel)
    settings_file = settings_path(home)
    settings_state = SettingsState(state="unreadable", path=str(settings_file))
    settings = None
    if owner_path_safe(settings_file, home):
        settings_state, settings = read_settings_state(home)
    accounts = [BriefAccount(id=agent.id, tool=agent.tool) for agent in settings.agents] if settings else []
    owner_files = {
        "notes": settings_file.with_name("notes.md"),
        "profile": home / ".legion/guardians" / launch.guardian / "profile.md",
    }
    repo_files = {
        "project": PROJECT_FILE,
        "workflow": Path(".legion/configuration/workflow.md"),
        "scripts": Path(".legion/scripts/index.md"),
        "handoff": Path(".legion/state/handoff.md"),
    }
    files = {key: _read_file(path, home) for key, path in owner_files.items()}
    files.update({key: _read_file(repo / path, repo) for key, path in repo_files.items()})
    knowledge = None
    if settings and settings.knowledge_enabled and (hub := knowledge_hub(str(home))) is not None:
        block = hub_block(hub)
        knowledge = BriefKnowledge(index=str(hub / "_index.md"), text=block.text, partial=block.partial)
    warnings: list[str] = []
    dispatches = dispatch_status(repo, home, warnings)
    brief = TakeoverBrief(
        repository=BriefRepository(root=str(repo), mode=repository_mode(repo)),
        launch=launch,
        settings=settings_state,
        accounts=_collection(accounts),
        files=files,
        strategy=_strategy(repo),
        dispatches=_collection(dispatches, read_failed=bool(warnings)),
        knowledge=knowledge,
        inbox_pending=has_pending(repo, home),
        limits=_limits(home, launch) if settings else None,
        warnings=warnings,
    )
    if _lease.state(repo) != current:
        raise _lease.LeaseError("The overseer lease changed while reading the takeover brief. Check the lease before continuing.")
    return brief
