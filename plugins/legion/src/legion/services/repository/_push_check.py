import re
from itertools import batched
from pathlib import Path

from legion.core._home import resolve_directory
from legion.core._validate import read_text
from legion.services.repository._repository import RepositoryError, git

_FOOTER = re.compile(r"^\s*(?:🤖\s*)?Generated with\b", re.IGNORECASE)
_COMMIT_FORMAT = "%h%x00%ae%x00%B%x00%(trailers:key=Co-Authored-By,separator=%x0a,unfold=true)"


def findings(repo: Path, base: str, body: Path | None) -> list[str]:
    repo = resolve_directory(repo)
    base_commit = git(repo, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}", failure="Cannot resolve the base commit in this repository").strip()
    email = git(repo, "config", "user.email", failure="Configure user.email for this repository before running the push check").strip()
    if not email:
        raise RepositoryError("Configure user.email for this repository before running the push check")

    log = git(
        repo,
        "--no-pager",
        "log",
        "--no-notes",
        "--no-show-signature",
        "-z",
        f"--format={_COMMIT_FORMAT}",
        f"{base_commit}..HEAD",
        "--",
        failure="Cannot read commits from the base to HEAD",
    )

    issues = []
    for commit, author, message, trailers in batched(log.split("\0")[:-1], 4):
        if author != email:
            issues.append(f"{commit}: author email differs from user.email")
        issues.extend(f"{commit}: Co-Authored-By: trailer" for _ in trailers.splitlines())
        issues.extend(f"{commit} line {number}: Generated with footer" for number in _footer_lines(message))

    if body is not None:
        issues.extend(f"PR body line {number}: Generated with footer" for number in _footer_lines(read_text(body)))
    return issues


def _footer_lines(text: str) -> list[int]:
    return [number for number, line in enumerate(text.splitlines(), 1) if _FOOTER.match(line)]
