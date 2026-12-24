from pathlib import Path
from typing import Optional


from legion.core._home import owner_path_safe
from legion.core._validate import (
    Problem,
    finding,
    project_problems,
)
from legion.services.repository._repository import (
    PROJECT_FILE,
    repository_mode,
)
from legion.services.sessions._session_handoff import HandoffState
from legion.services.sessions._session_store import SessionStore
from legion.services.strategy import (
    StrategyError,
    newest_tag,
)

from legion.services.status._models import RepositoryStatus


def repository_status(repo: Path) -> RepositoryStatus:
    mode = repository_mode(repo)
    if mode == "none":
        return RepositoryStatus()
    return RepositoryStatus(mode=mode)


def repository_tag(repo: Path, warnings: list[str]) -> Optional[str]:
    try:
        return newest_tag(repo)
    except (OSError, StrategyError) as error:
        warnings.append(str(error))
    except UnicodeDecodeError:
        warnings.append("The newest tag is unavailable: the .git marker file is not readable text.")
    return None


def status_project_problems(repo: Path) -> list[Problem]:
    file = repo / PROJECT_FILE
    try:
        file.lstat()
    except FileNotFoundError:
        return []
    except OSError:
        return [finding("project.json cannot be accessed", "Give your login access to .legion/configuration/project.json and its parent folders")]
    if not owner_path_safe(file, repo):
        return [finding("project.json is reached through a link", "Replace the linked file or folder with a real copy at the same path")]
    return project_problems(file)


def repository_handoff(session_id: str, warnings: list[str], *, sessions: SessionStore) -> HandoffState | None:
    if not session_id:
        return None
    part = sessions.read_handoff(session_id)
    if part.state in {"damaged", "unreadable"}:
        warnings.append(part.message)
    return part.state
