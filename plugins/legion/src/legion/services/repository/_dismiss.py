# Releasing a repository: remove what repository setup added outside .legion/, then .legion/ itself.

import os
import shutil
import stat
from functools import partial
from collections.abc import Callable
from pathlib import Path

import click

from legion.core._apply import (
    Plan,
    Say,
    Step,
    apply,
)
from legion.core._run import run_command
from legion.core._text import decode_text
from legion.services.repository._lease import other_holder
from legion.services.repository._repository import (
    EXCLUDE_LINE,
    SHARED_IGNORE_LINES,
    RepositoryError,
    code_root,
    git,
    read_optional,
    reference,
    write_text,
)

RULES_FILES = ("AGENTS.md", "CLAUDE.md")


# The file text without the rules section as setup appended it; None when the file does not hold it exactly.
def _without_rules(path: Path) -> str | None:
    text = decode_text(path.read_bytes())[0].replace("\r\n", "\n")
    block = reference("rules-file-lines.md").replace("\r\n", "\n").rstrip() + "\n"
    start = text.find(block)
    if start < 0:
        return None
    end = start + len(block)
    if text[:start].endswith("\n"):
        start -= 1
    return text[:start] + text[end:]


def _without_lines(path: Path, lines: tuple[str, ...]) -> str:
    return "".join(line for line in read_optional(path).splitlines(keepends=True) if line.rstrip("\r\n") not in lines)


def _lane_worktrees(repo: Path) -> list[Path]:
    listing = git(repo, "worktree", "list", "--porcelain", failure="Cannot list the Git worktrees")
    lanes = []
    for line in listing.splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree "))
            if path.is_relative_to(repo / ".legion" / "temp"):
                lanes.append(path)
    return lanes


def _remove_worktree(repo: Path, lane: Path) -> None:
    result = run_command("git", ["-C", str(repo), "worktree", "remove", "--force", "--force", str(lane)])
    if result.exit_code:
        raise RepositoryError(f"Cannot remove the lane worktree {lane}")


def _prune(repo: Path) -> None:
    git(repo, "worktree", "prune", failure="Cannot prune the Git worktrees")


# A read-only file (Git objects on Windows) blocks the delete until it is made writable.
def _force_remove(function: Callable[[str], object], path: str, _error: BaseException) -> None:
    Path(path).chmod(stat.S_IWRITE)
    function(path)


def _step(line: str, target: str, path: Path, change: Callable[[], None], *, result: str = "removed") -> Step:
    def run(_say: Say) -> str:
        change()
        return result

    return Step(line, target, path, run, stop_on_failure=True)


def _steps(repo: Path, private: bool) -> list[Step]:
    steps: list[Step] = []
    if private:
        name = git(repo, "rev-parse", "--git-path", "info/exclude", failure="Cannot find the repository exclude file").strip()
        exclude = Path(os.path.normpath(repo / name))
        if EXCLUDE_LINE in read_optional(exclude).splitlines():
            steps.append(_step(f"Remove the line {EXCLUDE_LINE} from {exclude}", "exclude", exclude, lambda: write_text(exclude, _without_lines(exclude, (EXCLUDE_LINE,)))))
    else:
        ignore = repo / ".gitignore"
        present = tuple(line for line in SHARED_IGNORE_LINES if line in read_optional(ignore).splitlines())
        if present:
            steps.append(_step(f"Remove the lines {', '.join(present)} from .gitignore", ".gitignore", ignore, lambda: write_text(ignore, _without_lines(ignore, present))))
        for name in RULES_FILES:
            cleaned = _without_rules(repo / name) if (repo / name).is_file() else None
            if cleaned is not None:
                steps.append(_step(f"Remove the legion section from {name}", name, repo / name, partial(write_text, repo / name, cleaned)))
    for lane in _lane_worktrees(repo):
        steps.append(_step(f"Remove the lane worktree {lane}", "lane", lane, partial(_remove_worktree, repo, lane)))
    steps.append(_step("Run git worktree prune", "worktrees", repo, partial(_prune, repo), result="pruned"))
    steps.append(_step("Remove .legion/", "legion", repo / ".legion", partial(shutil.rmtree, repo / ".legion", onexc=_force_remove)))
    return steps


def dismiss(repo: Path, yes: bool) -> int:
    if os.environ.get("LEGION_ROLE", "").lower() == "member":
        raise RepositoryError("a member session cannot dismiss the repository; ask the overseer")
    repo = code_root(repo)
    legion = repo / ".legion"
    if not legion.exists() and not legion.is_symlink():
        click.echo("skip: legion in this repository (already dismissed)")
        return 0
    if legion.is_symlink() or legion.is_junction() or not legion.is_dir():
        raise RepositoryError(".legion is a link or not a folder; remove it by hand")
    holder = other_holder(repo)
    if holder:
        raise RepositoryError(f"the overseer lease is held by {holder}; end that session first")

    private = (legion / ".git").exists()
    notice = "Warning: this repository's legion history in .legion/ is deleted with it." if private else "The file changes stay uncommitted for you to review."
    changes = Plan("dismiss", _steps(repo, private), [notice], summary="Dismissed: legion is released from this repository.")
    return apply(changes, yes=yes, errors=(RepositoryError, OSError)).exit_code
