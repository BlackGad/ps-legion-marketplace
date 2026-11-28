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
from legion.services.repository._lease import other_holder
from legion.services.repository._repository import (
    ExternalEdit,
    RepositoryError,
    _no_links,
    code_root,
    contained_file,
    exclude_path,
    git,
    read_optional,
    repository_edits,
    write_text,
)


def _undo_edits(path: Path, edits: list[ExternalEdit]) -> None:
    original = read_optional(path).replace("\r\n", "\n")
    text = original
    created = False
    for edit in reversed(edits):
        start = text.find(edit.appended)
        if start < 0 or not edit.appended or (start and not edit.appended.startswith("\n") and text[start - 1] != "\n"):
            continue
        before, after = text[:start], text[start + len(edit.appended) :]
        separator = "\n" if before and after and not before.endswith("\n") else ""
        text = before + separator + after
        created |= edit.created
    if text != original:
        if created and not text:
            path.unlink()
        else:
            write_text(path, text)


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


def _steps(repo: Path) -> list[Step]:
    steps: list[Step] = []
    edits = repository_edits(repo)
    if edits.exclude:
        exclude = exclude_path(repo)
        steps.append(_step("Remove recorded setup edits from the Git exclude file", "exclude", exclude, partial(_undo_edits, exclude, edits.exclude)))
    for name, history in edits.files.items():
        path = contained_file(repo, name)
        _no_links(repo, path)
        steps.append(_step(f"Remove recorded setup edits from {name}", name, path, partial(_undo_edits, path, history)))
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
    changes = Plan("dismiss", _steps(repo), [notice], summary="Dismissed: legion is released from this repository.")
    return apply(changes, yes=yes, errors=(RepositoryError, OSError)).exit_code
