# Reserve a dispatch the way admission will: every field the request record carries.
from pathlib import Path

from legion.services.dispatch import _journal


def reserve(home: Path, id: str = "task-1", *, repo: Path | None = None, expected: int | None = None, launch_id: str = "", requested_at: float | None = None, claim_seconds: float = 60) -> bool:
    worktree = home / "wt"
    temp = worktree / ".legion" / "temp"
    return _journal.reserve(
        home,
        id,
        repo=str(repo if repo is not None else home / "repo"),
        worktree=str(worktree),
        worktree_key="wt",
        brief=str(temp / "brief.md"),
        task="Task 4 · Journal",
        report=str(temp / "report.md"),
        stdout=str(temp / "report.md.stdout.md"),
        log=str(temp / "report.md.log"),
        fallback=str(temp / "report.md.last.md"),
        temp=str(temp),
        account="claude-a",
        tool="claude",
        model=None,
        mode="build",
        caller="guardian-a",
        launch_id=launch_id,
        expected_minutes=expected,
        requested_at=requested_at,
        claim_seconds=claim_seconds,
    )
