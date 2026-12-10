import runpy

from conftest import REPO

unsigned_commits = runpy.run_path(str(REPO / "tools/check_signoff.py"))["unsigned_commits"]

OWNER = "maintainer"
FORK = {"head": {"repo": {"full_name": "someone/legion"}}, "base": {"repo": {"full_name": "maintainer/legion"}}}
SAME = {"head": {"repo": {"full_name": "maintainer/legion"}}, "base": {"repo": {"full_name": "maintainer/legion"}}}


def commit(sha: str, message: str, *, email: str = "dev@example.com", login: str = "dev", parents: int = 1) -> dict:
    return {
        "sha": sha * 40,
        "parents": [{}] * parents,
        "author": {"login": login},
        "commit": {"message": message, "author": {"email": email}},
    }


def test_signed_commit_passes() -> None:
    commits = [commit("a", "fix: x\n\nSigned-off-by: Dev <dev@example.com>")]
    assert unsigned_commits(FORK, commits, OWNER) == []


def test_missing_sign_off_is_named() -> None:
    commits = [commit("a", "fix: x"), commit("b", "fix: y\n\nSigned-off-by: Dev <dev@example.com>")]
    assert unsigned_commits(FORK, commits, OWNER) == ["a" * 12]


def test_sign_off_with_another_email_fails() -> None:
    commits = [commit("a", "fix: x\n\nSigned-off-by: Other <other@example.com>")]
    assert unsigned_commits(FORK, commits, OWNER) == ["a" * 12]


def test_merge_commit_is_skipped() -> None:
    assert unsigned_commits(FORK, [commit("a", "Merge main", parents=2)], OWNER) == []


def test_owner_commit_is_skipped() -> None:
    assert unsigned_commits(FORK, [commit("a", "fix: x", login=OWNER)], OWNER) == []


def test_same_repository_pull_request_is_skipped() -> None:
    assert unsigned_commits(SAME, [commit("a", "fix: x")], OWNER) == []


def test_deleted_fork_counts_as_fork() -> None:
    pull = {"head": {"repo": None}, "base": FORK["base"]}
    assert unsigned_commits(pull, [commit("a", "fix: x")], OWNER) == ["a" * 12]
