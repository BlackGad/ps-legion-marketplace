from pathlib import Path

from legion.core._home import owner_path_safe
from legion.core._validate import Problem, finding, project_problems
from legion.services.repository._repository import PROJECT_FILE
from legion.services.strategy import StrategyError, newest_tag


def repository_tag(repo: Path, warnings: list[str]) -> str | None:
    try:
        return newest_tag(repo)
    except (OSError, StrategyError) as error:
        warnings.append(str(error))
    except UnicodeDecodeError:
        warnings.append("The newest tag is unavailable: the .git marker file is not readable text.")
    return None


def project_file_problems(repo: Path) -> list[Problem]:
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
