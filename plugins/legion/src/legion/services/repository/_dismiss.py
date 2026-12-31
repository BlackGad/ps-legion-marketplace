# Releasing a repository removes .legion/ and reverses the external setup edits.

import os
import re
import shutil
import stat
from collections.abc import Callable, Iterator
from contextlib import suppress
from functools import partial
from pathlib import Path

import click

from legion.core._apply import (
    Plan,
    Say,
    Step,
    apply_steps,
    approve_plan,
)
from legion.core import _files
from legion.core._home import same_path
from legion.core._launch_record import GuardianLaunch, is_member, session_launches
from legion.core._output import error_line
from legion.core._place import find_place
from legion.core._run import run_command
from legion.core._text import RULES_FILE_CHOICE, decode_text, encode_text
from legion.services.artifacts import project_packs
from legion.services.artifacts._packs import new_packs_since
from legion.services.dispatch import DispatchError, read_dispatches
from legion.services.repository._guard import guard
from legion.services.repository._repository import (
    EXCLUDE_LINE,
    SHARED_IGNORE_LINES,
    ExternalEdit,
    RepositoryError,
    refuse_links,
    code_root,
    contained_file,
    exclude_path,
    git,
    read_optional,
    reference,
    repository_edits,
    rules_files,
    write_text,
)
from legion.services.sessions._launch_session import session_activity_labels
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore
from legion.services.strategy._activity import clear_dismissed_pending
from legion.services.strategy._read import StrategyError


def _undo_edits(path: Path, edits: list[ExternalEdit]) -> None:
    data = _files.read_if_present(path)
    original = "" if data is None else decode_text(data)[0].replace("\r\n", "\n")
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
            _files.delete_file(path, verify=_files.unchanged(path, data))
        else:
            write_text(path, text, data)


def _rules_files(repo: Path) -> set[Path]:
    workflow = repo / ".legion/configuration/workflow.md"
    refuse_links(repo, workflow)
    paths = {repo / name for name, _ in rules_files()}
    for line in read_optional(workflow).splitlines():
        choice = line.removeprefix(RULES_FILE_CHOICE)
        if choice != line and choice.startswith("`") and choice.endswith("`"):
            paths.add(contained_file(repo, choice[1:-1]))
    return paths


def _remove_rules(path: Path, section: re.Pattern[str], history: list[ExternalEdit]) -> None:
    if history:
        _undo_edits(path, history)
    if not path.is_file():
        return
    data = _files.read_bytes(path)
    original, format = decode_text(data)
    text = section.sub("", original)
    if text != original:
        _files.write_bytes(path, encode_text(text, format), verify=_files.unchanged(path, data))


def _ignore_step(path: Path, target: str, edits: list[ExternalEdit], lines: tuple[str, ...]) -> Step | None:
    def present() -> list[str]:
        existing = read_optional(path).splitlines()
        return [line for line in lines if line in existing]

    kept = present()
    if not edits and not kept:
        return None

    def run(_say: Say) -> str:
        if edits:
            _undo_edits(path, edits)
        remaining = present()
        return f"left in place: {', '.join(remaining)}" if remaining else "removed"

    action = f"Remove recorded setup edits from {target}" if edits else f"Keep {', '.join(kept)} in {target}"
    return Step(action, target, path, run, stop_on_failure=True)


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
    _files.when_free(lambda: function(path))


def _step(line: str, target: str, path: Path, change: Callable[[], None], *, result: str = "removed", restores_file: bool = False) -> Step:
    def run(_say: Say) -> str:
        change()
        return "restored" if restores_file and path.is_file() else result

    return Step(line, target, path, run, stop_on_failure=True)


def _steps(repo: Path, lanes: list[Path], guard_path: Path | None = None) -> list[Step]:
    steps: list[Step] = []
    edits = repository_edits(repo)
    ignore = repo / ".gitignore"
    refuse_links(repo, ignore)
    histories = {contained_file(repo, name): history for name, history in edits.files.items()}
    if step := _ignore_step(exclude_path(repo), "Git exclude file", edits.exclude, (EXCLUDE_LINE,)):
        steps.append(step)
    if step := _ignore_step(ignore, ".gitignore", histories.pop(ignore, []), SHARED_IGNORE_LINES):
        steps.append(step)

    rules_files = _rules_files(repo)
    # Setup appends the template as complete lines, preceded by a blank separator when the file has content.
    template = r"\r?\n".join(re.escape(line) for line in reference("rules-file-lines.md").rstrip().splitlines())
    section = re.compile(r"^(?:\r?\n)?" + template + r"(?:\r?\n|\Z)", re.MULTILINE)
    for path in sorted(rules_files | histories.keys()):
        refuse_links(repo, path)
        name = path.relative_to(repo).as_posix()
        history = histories.get(path, [])
        if path.is_file() and section.search(read_optional(path)):
            steps.append(_step(f"Remove the legion orchestration section from {name}", name, path, partial(_remove_rules, path, section, history), restores_file=True))
        elif history:
            steps.append(_step(f"Remove recorded setup edits from {name}", name, path, partial(_undo_edits, path, history), restores_file=True))
    removals = []
    for lane in lanes:
        work = ""
        if guard_path is None and lane.is_dir():
            try:
                status = run_command("git", ["--no-optional-locks", "-C", str(lane), "status", "--porcelain"])
                if status.exit_code:
                    work = " (could not check for uncommitted work)"
                elif status.output.strip():
                    work = " (has uncommitted work)"
            except OSError:
                work = " (could not check for uncommitted work)"
        removals.append(_step(f"Remove the lane worktree {lane}{work}", "lane", lane, partial(_remove_worktree, repo, lane)))
    removals.append(_step("Run git worktree prune", "worktrees", repo, partial(_prune, repo), result="pruned"))
    legion = repo / ".legion"
    temp = legion / "temp"
    if temp.is_dir() and not (temp.is_symlink() or temp.is_junction()):
        removals.append(_step("Remove .legion/temp/", "temp", temp, partial(shutil.rmtree, temp, onexc=_force_remove)))

    def remove_legion() -> None:
        shutil.rmtree(legion, onexc=_force_remove)
        if guard_path is not None:
            try:
                clear_dismissed_pending(guard_path)  # A failed removal keeps the interrupted-write mark.
            except StrategyError as error:
                raise RepositoryError(str(error)) from None

    return removals + steps + [_step("Remove .legion/", "legion", legion, remove_legion)]


def _still_orchestrated(legion: Path) -> bool:
    if not legion.exists() and not legion.is_symlink():
        click.echo("skip: legion in this repository (already dismissed)")
        return False
    if legion.is_symlink() or legion.is_junction() or not legion.is_dir():
        raise RepositoryError(".legion is a link or not a folder; remove it by hand")
    return True


def _unfinished_dispatches(home: Path, repo: Path) -> dict[str, str]:
    try:
        return {row.id: row.state for row in read_dispatches(home, repo=repo, include_finished=True)}
    except DispatchError as error:
        raise RepositoryError(str(error)) from None


def _readers(repo: Path, sessions: SessionStore, caller: str) -> Iterator[GuardianLaunch]:
    home = sessions.home
    for launch in session_launches(home):
        if launch.session_id == caller:
            continue
        with suppress(OSError, RuntimeError, ValueError):
            reads = Reads(sessions, launch)
            if any(same_path(find_place(path, home).main, repo) for path in reads.places() if path.is_dir()):
                yield launch


def dismiss(repo: Path, sessions: SessionStore, yes: bool, *, caller: GuardianLaunch | None = None) -> int:
    home = sessions.home
    if is_member(os.environ):
        raise RepositoryError("a member session cannot dismiss the repository; ask the overseer")
    repo = code_root(repo)
    legion = repo / ".legion"
    if not _still_orchestrated(legion):
        return 0
    session_id = caller.session_id if caller else ""
    readers = session_activity_labels(_readers(find_place(repo, home).main, sessions, session_id), sessions=sessions)
    if readers:
        click.echo(f"Sessions that read this place: {', '.join(readers)}.")
    unfinished = _unfinished_dispatches(home, repo)
    if unfinished:
        click.echo(f"Unfinished dispatches, their results will be lost: {', '.join(unfinished)}. Collect them, then copy any reports you want out of .legion/; dismiss deletes it.")
    packs = project_packs(repo)
    shown_packs = packs.ids()
    if shown_packs:
        pack_label = "Artifact" if len(shown_packs) == 1 else "Artifacts"
        click.echo(f"{pack_label} deleted with it: {len(shown_packs)}.")
    if (legion / ".git").exists():
        click.echo("Warning: this repository's legion history in .legion/ is deleted with it.")
    else:
        click.echo("The file changes stay uncommitted for you to review.")
    lanes = _lane_worktrees(repo)
    changes = Plan("dismiss", _steps(repo, lanes), summary="Dismissed: legion is released from this repository.")
    if not approve_plan(changes, yes=yes):
        return 0

    with guard(repo) as guard_path:
        if not _still_orchestrated(legion):
            return 0
        if added_packs := new_packs_since(packs.ids(), shown_packs):
            raise RepositoryError(added_packs)
        current = _unfinished_dispatches(home, repo)
        if added := sorted(current.keys() - unfinished.keys()):
            raise RepositoryError(f"New dispatches since the preview: {', '.join(added)}. Run dismiss again to review them.")
        current_lanes = _lane_worktrees(repo)
        if new_lanes := [lane for lane in current_lanes if not any(same_path(lane, shown) for shown in lanes)]:
            names = ", ".join(map(str, new_lanes))
            raise RepositoryError(f"New lane worktrees since the preview: {names}. Run dismiss again to review them.")
        changes.steps = _steps(repo, current_lanes, guard_path)
        results = apply_steps(changes, errors=(RepositoryError, OSError))
        if results.failures:
            running = [id for id, state in current.items() if state in ("starting", "running")]
            target = results.failures[-1].target
            if running and target in ("lane", "temp", "legion"):
                warning = " Their lanes may already be partly removed." if target == "lane" else ""
                click.echo(f"Running dispatches: {', '.join(running)}.{warning} Repeat dismiss when they have ended.", err=True)
            click.echo(error_line("Dismiss failed."), err=True)
        return results.exit_code
