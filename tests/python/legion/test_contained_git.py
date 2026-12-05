import os
import subprocess
import sys
from pathlib import Path
from shutil import which

import pytest

from legion.services.dispatch import DispatchError, _contained_git

if sys.platform == "win32":
    import _winapi
    import win32con
    import win32file


def git(repo: Path, *args: str) -> str:
    command = which("git")
    assert command is not None
    return subprocess.check_output([command, "-C", str(repo), "-c", "core.longpaths=true", *args], encoding="utf-8").strip()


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


def stage(worktree: Path) -> tuple[_contained_git.Target, _contained_git.Exchange, Path]:
    target = _contained_git.capture(worktree)
    temp = worktree / ".legion" / "temp"
    temp.mkdir(parents=True)
    (temp / "host-only.txt").write_text("host", encoding="utf-8")
    # Stand in for the guest's private clone with a writable result branch at the admitted commit.
    exchange = _contained_git.staging(target, temp / "dispatch-test")
    guest = exchange.root / "repo"
    git(exchange.root, "clone", "-q", "--no-local", "--no-checkout", str(worktree), str(guest))
    git(guest, "switch", "-qc", "legion-result", target.commit)
    git(guest, "config", "user.name", "Member")
    git(guest, "config", "user.email", "member@example.invalid")
    return target, exchange, guest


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
    target, exchange, guest = stage(worktree)
    assert (target.commit, target.ref) == (base, "refs/heads/topic/build")
    assert not list(exchange.out.iterdir())

    tip = commit_result(guest)
    git(guest, *_contained_git.result_bundle_args(base, str(exchange.out / "result.bundle")))
    assert git(worktree, "rev-parse", "HEAD") == base
    (guest / ".git/config").write_text("invalid guest config\n", encoding="utf-8")

    assert _contained_git.import_result(target, exchange) == tip
    assert git(worktree, "rev-parse", "HEAD") == tip
    assert git(worktree, "rev-parse", "main") == main
    assert git(worktree, "status", "--porcelain") == ""
    assert (worktree / "tracked.txt").read_text(encoding="utf-8") == "member result\n"
    assert (worktree / ".legion/temp/host-only.txt").read_text(encoding="utf-8") == "host"


@pytest.mark.parametrize("name", ["ignored.txt", ".legion/configuration/example.txt", "local-cache/new.txt", "LEGION~1/configuration/example.txt"])
def test_import_refuses_new_ignored_or_legion_paths(worktree: Path, name: str, capsys: pytest.CaptureFixture[str]) -> None:
    if name.startswith("local-cache/"):
        git(worktree, "config", "core.excludesFile", str(worktree.parent / "excludes"))
        (worktree.parent / "excludes").write_text("/local-cache/\n", encoding="utf-8")
        (worktree / "local-cache").mkdir()
    target, exchange, guest = stage(worktree)
    blob = git(guest, "rev-parse", "HEAD:tracked.txt")
    git(guest, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
    git(guest, "commit", "-qm", "member result")
    git(guest, *_contained_git.result_bundle_args(target.commit, str(exchange.out / "result.bundle")))
    before = host_state(worktree)
    with pytest.raises(DispatchError, match=r"ignored|Legion|short name") as refusal:
        _contained_git.import_result(target, exchange)
    assert name not in str(refusal.value)
    assert name in capsys.readouterr().err
    assert host_state(worktree) == before
    assert not (worktree / name).exists()


def test_import_can_replace_a_tracked_file_with_a_directory(worktree: Path) -> None:
    target, exchange, guest = stage(worktree)
    git(guest, "rm", "tracked.txt")
    (guest / "tracked.txt").mkdir()
    tip = commit_result(guest, "tracked.txt/example.txt")
    git(guest, *_contained_git.result_bundle_args(target.commit, str(exchange.out / "result.bundle")))
    assert _contained_git.import_result(target, exchange) == tip
    assert (worktree / "tracked.txt/example.txt").is_file()


def test_import_rechecks_host_filters_for_changed_files(worktree: Path) -> None:
    target, exchange, guest = stage(worktree)
    commit_result(guest)
    git(guest, *_contained_git.result_bundle_args(target.commit, str(exchange.out / "result.bundle")))
    attributes = Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "info/attributes"))
    attributes.write_text("tracked.txt filter=example\n", encoding="utf-8")
    before = host_state(worktree)
    with pytest.raises(DispatchError, match="Git filters"):
        _contained_git.import_result(target, exchange)
    assert host_state(worktree) == before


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


def test_review_bundles_detached_head_and_cannot_import_results(worktree: Path) -> None:
    base = git(worktree, "rev-parse", "HEAD")
    with pytest.raises(DispatchError):
        _contained_git.capture(worktree, review_commit=base)
    git(worktree, "switch", "--detach")
    target = _contained_git.capture(worktree, review_commit=base)
    assert target.ref is None
    exchange = _contained_git.staging(target, worktree / ".legion" / "temp" / "dispatch-test")
    bundle = exchange.root / "input.bundle"
    assert _contained_git.mirror_bundle(target, bundle, None)
    assert git(worktree, "bundle", "list-heads", str(bundle)) == f"{base} HEAD"
    with pytest.raises(DispatchError, match="review"):
        _contained_git.import_result(target, exchange)


def test_import_refuses_a_linked_output_directory(worktree: Path, tmp_path: Path) -> None:
    target, exchange, guest = stage(worktree)
    commit_result(guest)
    git(guest, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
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
    target, exchange, guest = stage(worktree)
    commit_result(guest)
    git(guest, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
    lock = Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "refs/heads/topic/build.lock"))
    lock.touch()
    before = host_state(worktree)
    with pytest.raises(DispatchError, match="Git ref is locked"):
        _contained_git.import_result(target, exchange)
    assert host_state(worktree) == before


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sharing modes can block the checkout while allowing reads")
@pytest.mark.parametrize("blocked", ["checkout file", "ref file"])
def test_failed_checkout_or_ref_commit_restores_host(worktree: Path, blocked: str) -> None:
    assert sys.platform == "win32"
    tracked = worktree / "z-locked.txt"
    tracked.write_text("host data\n", encoding="utf-8")
    git(worktree, "add", ".")
    git(worktree, "commit", "-qm", "add locked fixture")
    target, exchange, guest = stage(worktree)
    commit_result(guest)
    commit_result(guest, tracked.name)
    (guest / "new-folder").mkdir()
    commit_result(guest, "new-folder/new.txt")
    (worktree / "keep-empty").mkdir()
    (guest / "keep-empty").mkdir()
    commit_result(guest, "keep-empty/new.txt")
    git(guest, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
    before = host_state(worktree)
    locked = tracked if blocked == "checkout file" else Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-path", "refs/heads/topic/build"))
    handle = win32file.CreateFile(str(locked), win32con.GENERIC_READ, win32con.FILE_SHARE_READ, None, win32con.OPEN_EXISTING, 0, None)
    try:
        with pytest.raises(DispatchError, match="could not advance"):
            _contained_git.import_result(target, exchange)
        assert host_state(worktree) == before
        assert tracked.read_text(encoding="utf-8") == "host data\n"
        assert not (worktree / "new-folder").exists()
        assert (worktree / "keep-empty").is_dir()
    finally:
        handle.Close()


def test_import_requires_the_promised_bundle(worktree: Path) -> None:
    target, exchange, _ = stage(worktree)
    before = host_state(worktree)
    with pytest.raises(DispatchError, match="regular Git bundle"):
        _contained_git.import_result(target, exchange)
    (exchange.out / "result.bundle").mkdir()
    with pytest.raises(DispatchError, match="regular Git bundle"):
        _contained_git.import_result(target, exchange)
    assert host_state(worktree) == before


def test_staging_creates_missing_parents_but_requires_a_fresh_root(worktree: Path) -> None:
    target = _contained_git.capture(worktree)
    root = worktree / ".legion" / "temp" / "staging" / "dispatch"
    assert _contained_git.staging(target, root).out.is_dir()
    with pytest.raises(DispatchError):
        _contained_git.staging(target, root)


@pytest.mark.parametrize("link_path", ["new-link", "tracked.txt"])
def test_import_refuses_link_modes_without_modifying_host(worktree: Path, link_path: str) -> None:
    target, exchange, guest = stage(worktree)
    # Stage a link by mode so this runs even where creating a working-tree symlink needs privileges.
    blob = git(guest, "hash-object", "-w", "tracked.txt")
    git(guest, "update-index", "--add", "--cacheinfo", f"120000,{blob},{link_path}")
    git(guest, "commit", "-qm", "add link mode")
    git(guest, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
    before = host_state(worktree)
    with pytest.raises(DispatchError, match="symbolic link"):
        _contained_git.import_result(target, exchange)
    assert host_state(worktree) == before


def test_import_keeps_a_preexisting_unchanged_link(worktree: Path) -> None:
    git(worktree, "config", "core.symlinks", "false")
    blob = git(worktree, "hash-object", "-w", "tracked.txt")
    git(worktree, "update-index", "--add", "--cacheinfo", f"120000,{blob},old-link")
    git(worktree, "commit", "-qm", "admitted link")
    git(worktree, "checkout-index", "--", "old-link")
    target, exchange, guest = stage(worktree)
    tip = commit_result(guest)
    git(guest, *_contained_git.result_bundle_args(target.commit, str(exchange.out / "result.bundle")))
    assert _contained_git.import_result(target, exchange) == tip
    assert git(worktree, "ls-files", "--stage", "old-link").startswith(f"120000 {blob}")


@pytest.mark.parametrize("change", ["dirty", "moved", "switched", "ignored collision"])
def test_import_refuses_changed_host_without_modifying_it(worktree: Path, change: str) -> None:
    target, exchange, guest = stage(worktree)
    path = "ignored.txt" if change == "ignored collision" else "tracked.txt"
    commit_result(guest, path)
    git(guest, "bundle", "create", str(exchange.out / "result.bundle"), "refs/heads/legion-result")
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
    target, exchange, guest = stage(worktree)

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
