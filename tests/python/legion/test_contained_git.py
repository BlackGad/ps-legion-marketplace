import os
import subprocess
import sys
from pathlib import Path
from shutil import which

import pytest

from legion.services.dispatch import DispatchError, _contained_git

if sys.platform == "win32":
    import _winapi


def git(repo: Path, *args: str) -> str:
    command = which("git")
    assert command is not None
    return subprocess.check_output([command, "-C", str(repo), *args], encoding="utf-8").strip()


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    repo = tmp_path / "source repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / "tracked.txt").write_text("base\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".legion/temp/\nignored.txt\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "base")
    worktree = tmp_path / "host worktree"
    git(repo, "worktree", "add", "-qb", "topic/build", str(worktree))
    git(repo, "commit", "--allow-empty", "-qm", "sibling history")
    git(repo, "tag", "host-only")
    return worktree


def stage(worktree: Path, commit: str | None = None) -> tuple[_contained_git.Target, _contained_git.Exchange]:
    target = _contained_git.capture(worktree, review_commit=commit)
    temp = worktree / ".legion" / "temp"
    temp.mkdir(parents=True)
    (temp / "host-only.txt").write_text("host", encoding="utf-8")
    return target, _contained_git.seed(target, temp / "dispatch-test")


def commit_result(guest: Path, path: str = "tracked.txt") -> str:
    (guest / path).write_text("member result\n", encoding="utf-8")
    git(guest, "add", "-f", "--", path)
    git(guest, "commit", "-qm", "member result")
    return git(guest, "rev-parse", "HEAD")


def host_state(worktree: Path) -> tuple[str, str, str, bytes, bytes]:
    index = Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "index"))
    return (
        git(worktree, "rev-parse", "HEAD"),
        git(worktree, "for-each-ref"),
        git(worktree, "--no-optional-locks", "status", "--porcelain=v1", "--untracked-files=all"),
        index.read_bytes(),
        (worktree / "tracked.txt").read_bytes(),
    )


def test_independent_clone_and_checked_out_fast_forward(worktree: Path) -> None:
    base = git(worktree, "rev-parse", "HEAD")
    main = git(worktree, "rev-parse", "main")
    target, exchange = stage(worktree)
    assert (target.commit, target.ref) == (base, "refs/heads/topic/build")
    assert git(exchange.repo, "rev-parse", "HEAD") == base
    assert git(exchange.repo, "for-each-ref", "--format=%(refname)") == "refs/heads/legion-result"
    assert git(exchange.repo, "remote") == ""
    assert not (exchange.repo / ".git/objects/info/alternates").exists()
    assert not (exchange.repo / ".legion").exists()
    assert not list(exchange.out.iterdir())
    for obj in (exchange.repo / ".git/objects").rglob("*"):
        if obj.is_file():
            assert obj.stat().st_nlink == 1

    tip = commit_result(exchange.repo)
    git(exchange.repo, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result", f"^{base}")
    assert git(worktree, "rev-parse", "HEAD") == base
    (exchange.repo / ".git/config").write_text("invalid guest config\n", encoding="utf-8")

    assert _contained_git.import_result(target, exchange) == tip
    assert git(worktree, "rev-parse", "HEAD") == tip
    assert git(worktree, "rev-parse", "main") == main
    assert git(worktree, "status", "--porcelain") == ""
    assert (worktree / "tracked.txt").read_text(encoding="utf-8") == "member result\n"
    assert (worktree / ".legion/temp/host-only.txt").read_text(encoding="utf-8") == "host"


@pytest.mark.parametrize("change", ["detached", "untracked", "staged", "unstaged", "sparse", "hidden", "signing", "submodule", "lfs"])
def test_admission_refuses_unreproducible_build(worktree: Path, change: str) -> None:
    if change == "detached":
        git(worktree, "switch", "--detach")
    elif change == "untracked":
        (worktree / "new.txt").touch()
    elif change in {"staged", "unstaged"}:
        (worktree / "tracked.txt").write_text("dirty", encoding="utf-8")
        if change == "staged":
            git(worktree, "add", ".")
    elif change == "sparse":
        git(worktree, "sparse-checkout", "set", "unused")
    elif change == "hidden":
        git(worktree, "update-index", "--assume-unchanged", "tracked.txt")
    elif change == "signing":
        git(worktree, "config", "commit.gpgsign", "true")
    elif change == "submodule":
        git(worktree, "update-index", "--add", "--cacheinfo", f"160000,{git(worktree, 'rev-parse', 'HEAD')},modules/example")
        git(worktree, "commit", "-qm", "gitlink")
    else:
        (worktree / ".gitattributes").write_text("tracked.txt filter=lfs\n", encoding="utf-8")
        git(worktree, "add", ".gitattributes")
        git(worktree, "commit", "-qm", "lfs")
    before = host_state(worktree)
    with pytest.raises(DispatchError):
        _contained_git.capture(worktree)
    assert host_state(worktree) == before


def test_review_snapshot_is_detached_and_cannot_be_imported(worktree: Path) -> None:
    base = git(worktree, "rev-parse", "HEAD")
    with pytest.raises(DispatchError):
        _contained_git.capture(worktree, review_commit=base)
    git(worktree, "switch", "--detach")
    target, exchange = stage(worktree, base)
    assert target.ref is None
    assert git(exchange.repo, "rev-parse", "HEAD") == base
    assert git(exchange.repo, "for-each-ref") == ""
    assert exchange.out.is_dir()
    with pytest.raises(DispatchError, match="review"):
        _contained_git.import_result(target, exchange)


def test_import_refuses_a_linked_output_directory(worktree: Path, tmp_path: Path) -> None:
    target, exchange = stage(worktree)
    commit_result(exchange.repo)
    git(exchange.repo, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
    outside = tmp_path / "outside"
    exchange.out.rename(outside)
    if sys.platform == "win32":
        _winapi.CreateJunction(str(outside), str(exchange.out))
    else:
        exchange.out.symlink_to(outside, target_is_directory=True)
    before = host_state(worktree)
    try:
        with pytest.raises(DispatchError, match="contains a link"):
            _contained_git.import_result(target, exchange)
        assert host_state(worktree) == before
    finally:
        if sys.platform == "win32":
            exchange.out.rmdir()
        else:
            exchange.out.unlink()


def test_import_refuses_a_locked_host_ref_without_modifying_checkout(worktree: Path) -> None:
    target, exchange = stage(worktree)
    commit_result(exchange.repo)
    git(exchange.repo, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
    lock = Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "refs/heads/topic/build.lock"))
    lock.touch()
    before = host_state(worktree)
    with pytest.raises(DispatchError, match="Git ref is locked"):
        _contained_git.import_result(target, exchange)
    assert host_state(worktree) == before


@pytest.mark.parametrize("change", ["dirty", "moved", "switched", "ignored collision"])
def test_import_refuses_changed_host_without_modifying_it(worktree: Path, change: str) -> None:
    target, exchange = stage(worktree)
    path = "ignored.txt" if change == "ignored collision" else "tracked.txt"
    commit_result(exchange.repo, path)
    git(exchange.repo, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
    if change == "dirty":
        (worktree / path).write_text("host edits", encoding="utf-8")
    elif change == "moved":
        git(worktree, "commit", "--allow-empty", "-qm", "host moved")
    elif change == "switched":
        git(worktree, "switch", "-qc", "different")
    else:
        (worktree / path).write_text("ignored host data", encoding="utf-8")
    before = host_state(worktree)
    with pytest.raises(DispatchError):
        _contained_git.import_result(target, exchange)
    assert host_state(worktree) == before
    if change == "ignored collision":
        assert (worktree / path).read_text(encoding="utf-8") == "ignored host data"


@pytest.mark.parametrize("kind", ["missing", "wrong ref", "extra ref", "extra tag", "unrelated", "corrupt", "directory", "oversized", "hardlink", "filtered"])
def test_import_refuses_invalid_bundle_without_modifying_host(worktree: Path, kind: str) -> None:
    target, exchange = stage(worktree)
    guest = exchange.repo
    bundle = exchange.out / "result.bundle"
    if kind == "unrelated":
        git(guest, "switch", "--orphan", "unrelated")
    commit_result(guest)
    if kind == "extra ref":
        git(guest, "branch", "extra")
    elif kind == "extra tag":
        git(guest, "tag", "extra")
    elif kind == "wrong ref":
        git(guest, "branch", "-m", "wrong")
    elif kind == "unrelated":
        git(guest, "branch", "-M", "legion-result")
    elif kind == "filtered":
        (guest / ".gitattributes").write_text("tracked.txt filter=custom\n", encoding="utf-8")
        git(guest, "add", ".gitattributes")
        git(guest, "commit", "-qm", "add filter")
    if kind == "directory":
        bundle.mkdir()
    elif kind == "oversized":
        with bundle.open("wb") as file:
            file.truncate(256 * 1024 * 1024 + 1)
    elif kind != "missing":
        original = exchange.out / "original.bundle" if kind == "hardlink" else bundle
        git(guest, "bundle", "create", str(original), "--branches", "--tags")
        if kind == "hardlink":
            os.link(original, bundle)
        if kind == "corrupt":
            bundle.write_bytes(bundle.read_bytes()[:-1])
    before = host_state(worktree)
    with pytest.raises(DispatchError):
        _contained_git.import_result(target, exchange)
    assert host_state(worktree) == before
