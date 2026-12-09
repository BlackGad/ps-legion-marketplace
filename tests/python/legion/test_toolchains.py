import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner, Result
from container_fakes import Containers
from legion.cli import main
from legion.services.dispatch import toolchains
from legion.services.dispatch._contained import parse_recipe
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch.toolchains import ToolchainError, approved_toolchain, lock_toolchain
from test_contained import (
    link,
    write_project,
)
from test_contained import (
    containers as containers_fixture,
)
from test_dispatch import DispatchBench, git
from test_dispatch import dispatch as dispatch_fixture

containers = containers_fixture
dispatch = dispatch_fixture
NAME = "Dockerfile.legion"
BASE = f"registry.example:5000/team/sdk:8.0@sha256:{'a' * 64}"
RECIPE = f"FROM {BASE}\n# Packages\napt-get update\n".encode()
MISMATCH = "Contained toolchain differs from the owner lock. Review the recipe and run legion lock-toolchain on the host."


def lock(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, *, session_home: bool = False) -> Result:
    monkeypatch.chdir(repo)
    if session_home:
        monkeypatch.setenv("LEGION_HOME", str(home))
    return CliRunner().invoke(main, [*([] if session_home else ["--home", str(home)]), "lock-toolchain"])


def commit(repo: Path) -> None:
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "toolchain")


def commit_recipe(repo: Path, contents: bytes = RECIPE) -> None:
    (repo / NAME).write_bytes(contents)
    git(repo, "add", "--", NAME)
    commit(repo)


def locks(home: Path) -> Path:
    return home / ".legion/configuration/toolchains"


def only_record(home: Path) -> Path:
    (record,) = locks(home).iterdir()
    return record


@pytest.mark.integration
def test_owner_locks_and_relocks_exact_committed_bytes(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = dispatch.home, dispatch.repo
    git(repo, "config", "core.autocrlf", "false")
    write_project(repo, '{"schemaVersion":1}')
    project = repo / ".legion/configuration/project.json"
    original = project.read_bytes()
    commit_recipe(repo)
    before = git(repo, "status", "--porcelain")

    first = lock(home, repo, monkeypatch, session_home=True)
    assert first.exit_code == 0, first.output
    assert first.output == "locked: repository toolchain\n"
    record = only_record(home)
    key = hashlib.sha256(os.path.normcase(str(repo.resolve())).encode("utf-8")).hexdigest()
    assert record.name == f"{key}.json"
    assert json.loads(record.read_bytes()) == hashlib.sha256(RECIPE).hexdigest()
    timestamp = record.stat().st_mtime_ns

    again = lock(home, repo, monkeypatch)
    assert again.exit_code == 0, again.output
    assert again.output == "skip: repository toolchain (already done)\n"
    assert record.stat().st_mtime_ns == timestamp
    assert git(repo, "status", "--porcelain") == before
    assert project.read_bytes() == original

    changed = RECIPE + b"# reviewed change\n"
    commit_recipe(repo, changed)
    assert lock(home, repo, monkeypatch).exit_code == 0
    assert json.loads(record.read_bytes()) == hashlib.sha256(changed).hexdigest()
    assert containers.calls() == []


@pytest.mark.integration
def test_reader_uses_committed_bytes_despite_crlf_checkout(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = dispatch.home, dispatch.repo
    git(repo, "config", "core.autocrlf", "false")
    (repo / ".gitattributes").write_bytes(f"{NAME} text eol=crlf\n".encode())
    git(repo, "add", ".gitattributes")
    crlf = RECIPE.replace(b"\n", b"\r\n")
    blob = RECIPE
    commit_recipe(repo, blob)
    (repo / NAME).unlink()
    git(repo, "checkout-index", "--", NAME)
    assert (repo / NAME).read_bytes() == crlf

    result = lock(home, repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert json.loads(only_record(home).read_bytes()) == hashlib.sha256(blob).hexdigest()
    selection = approved_toolchain(repo, home)
    assert selection is not None
    assert selection.blob == blob
    assert selection.digest == hashlib.sha256(blob).hexdigest()
    assert selection.base_image == BASE
    assert selection.script == "# Packages\napt-get update\n"


@pytest.mark.integration
def test_absence_and_committed_deletion_require_matching_stock(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = dispatch.home, dispatch.repo
    assert lock(home, repo, monkeypatch).output == "locked: stock toolchain\n"
    record = only_record(home)
    assert json.loads(record.read_bytes()) == "stock"
    assert approved_toolchain(repo, home) is None

    commit_recipe(repo)
    assert lock(home, repo, monkeypatch).exit_code == 0
    before = record.read_bytes()

    git(repo, "rm", "--", NAME)
    assert "clean" in lock(home, repo, monkeypatch).output
    assert record.read_bytes() == before
    commit(repo)
    with pytest.raises(ToolchainError) as error:
        approved_toolchain(repo, home)
    assert str(error.value) == MISMATCH
    assert lock(home, repo, monkeypatch).output == "locked: stock toolchain\n"
    assert json.loads(record.read_bytes()) == "stock"
    assert approved_toolchain(repo, home) is None


@pytest.mark.parametrize("change", ["staged-only", "skip-worktree", "assume-unchanged"])
@pytest.mark.integration
def test_lock_refuses_a_changed_or_hidden_git_index_entry(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    home, repo = dispatch.home, dispatch.repo
    path = repo / NAME
    commit_recipe(repo)
    assert lock(home, repo, monkeypatch).exit_code == 0
    before = only_record(home).read_bytes()
    path.write_bytes(RECIPE + b"# formerly reviewed bytes changed\n")
    if change == "staged-only":
        git(repo, "add", "--", NAME)
        path.write_bytes(RECIPE)
    else:
        git(repo, "update-index", f"--{change}", "--", NAME)

    result = lock(home, repo, monkeypatch)
    assert result.exit_code == 1, result.output
    assert NAME in result.output
    assert len(result.output.splitlines()) == 1
    assert only_record(home).read_bytes() == before


@pytest.mark.parametrize(
    "blob",
    [
        b"",
        b"FROM sdk:latest\n",
        RECIPE + b"\x1b[2K\n",
        RECIPE + b"# " + chr(0x202E).encode() + b" hidden\n",
        RECIPE + b"\x00\n",
        b"FROM \xff\n",
        f"FROM --platform=linux/amd64 {BASE}\n".encode(),
        f"FROM {BASE} AS stage\n".encode(),
        RECIPE.replace(b"a" * 64, b"A" * 64),
    ],
)
def test_parse_recipe_refuses_malformed_bytes(blob: bytes) -> None:
    with pytest.raises(SecurityError, match=NAME):
        parse_recipe(blob)


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_parse_recipe_normalizes_script_but_hashes_raw_bytes(newline: bytes) -> None:
    blob = RECIPE.replace(b"\n", newline)
    selection = parse_recipe(blob)
    assert selection.blob == blob
    assert selection.digest == hashlib.sha256(blob).hexdigest()
    assert selection.base_image == BASE
    assert selection.script == "# Packages\napt-get update\n"


@pytest.mark.parametrize(
    ("blob", "locked", "matches"),
    [
        (None, None, True),
        (None, "stock", True),
        (RECIPE, hashlib.sha256(RECIPE).hexdigest(), True),
        (None, hashlib.sha256(RECIPE).hexdigest(), False),
        (RECIPE, None, False),
        (RECIPE, "stock", False),
        (RECIPE + b"# changed\n", hashlib.sha256(RECIPE).hexdigest(), False),
    ],
)
def test_approved_recipe_requires_matching_committed_identity(blob: bytes | None, locked: str | None, matches: bool) -> None:
    recipe = parse_recipe(blob) if blob is not None else None
    if matches:
        assert toolchains.match_approved_recipe(recipe, locked) is recipe
    else:
        with pytest.raises(ToolchainError, match="differs from the owner lock"):
            toolchains.match_approved_recipe(recipe, locked)


@pytest.mark.integration
def test_malformed_recipe_preserves_the_lock(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = dispatch.home, dispatch.repo
    assert lock(home, repo, monkeypatch).exit_code == 0
    record = only_record(home)
    commit_recipe(repo, b"FROM sdk:latest\n")
    result = lock(home, repo, monkeypatch)
    assert result.exit_code == 1, result.output
    assert NAME in result.output
    assert len(result.output.splitlines()) == 1
    assert json.loads(record.read_bytes()) == "stock"


@pytest.fixture
def git_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[tuple[str, ...], bytes]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    replies: dict[tuple[str, ...], bytes] = {
        ("rev-parse", "--show-toplevel"): os.fsencode(repo) + b"\n",
        ("rev-parse", "--verify", "HEAD^{commit}"): b"a" * 40 + b"\n",
        ("ls-tree", "-z", "a" * 40, "--", NAME): b"",
        ("ls-files", "-v", "--stage", "-z", "--", NAME): b"",
    }

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert Path(command[0]).stem.lower() == "git"
        return subprocess.CompletedProcess(command, 0, replies[tuple(command[10:])], b"")

    monkeypatch.setattr(subprocess, "run", run)
    return repo, replies


@pytest.fixture
def stock_repo(git_repository: tuple[Path, dict[tuple[str, ...], bytes]]) -> Path:
    repo, _ = git_repository
    return repo


@pytest.mark.parametrize("change", ["untracked", "added", "worktree", "linked", "dangling", "directory"])
def test_lock_refuses_uncommitted_or_nonregular_recipe(git_repository: tuple[Path, dict[tuple[str, ...], bytes]], tmp_path: Path, change: str) -> None:
    repo, replies = git_repository
    home = tmp_path / "owner"
    path = repo / NAME
    if change == "worktree":
        assert lock_toolchain(repo, home) == "locked: stock toolchain"
    if change in ("linked", "dangling"):
        target = tmp_path / "target"
        target.mkdir()
        link(path, target)
        if change == "dangling":
            target.rmdir()
    elif change == "directory":
        path.mkdir()
    else:
        path.write_bytes(RECIPE + b"# uncommitted edit\n")
        oid = "b" * 40
        if change in ("added", "worktree"):
            replies["ls-files", "-v", "--stage", "-z", "--", NAME] = f"H 100644 {oid} 0\t{NAME}\0".encode()
        if change == "worktree":
            replies["ls-tree", "-z", "a" * 40, "--", NAME] = f"100644 blob {oid}\t{NAME}\0".encode()
            replies["cat-file", "blob", oid] = RECIPE

    message = "regular, unlinked" if change in ("linked", "dangling", "directory") else "index and checkout clean"
    with pytest.raises(ToolchainError, match=message):
        lock_toolchain(repo, home)
    with pytest.raises(ToolchainError, match=message):
        approved_toolchain(repo, home)
    if change == "worktree":
        assert json.loads(only_record(home).read_bytes()) == "stock"
    else:
        assert not locks(home).exists()


@pytest.mark.parametrize("damage", ["invalid JSON", "invalid selection", "linked directory", "directory record"])
def test_invalid_lock_state_is_refused(stock_repo: Path, tmp_path: Path, damage: str) -> None:
    home = tmp_path / "owner"
    assert lock_toolchain(stock_repo, home) == "locked: stock toolchain"
    record = only_record(home)
    if damage == "linked directory":
        target = record.parent.rename(home / "outside")
        link(record.parent, target)
    elif damage == "directory record":
        record.unlink()
        record.mkdir()
    else:
        record.write_text(damage if damage == "invalid JSON" else json.dumps("a" * 63), encoding="utf-8")

    with pytest.raises(ToolchainError, match="toolchain lock"):
        lock_toolchain(stock_repo, home)
    with pytest.raises(ToolchainError, match="toolchain lock"):
        approved_toolchain(stock_repo, home)


@pytest.mark.integration
def test_repository_alias_shares_lock_but_clone_needs_its_own(dispatch: DispatchBench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = dispatch.home, dispatch.repo
    commit_recipe(repo)
    with pytest.raises(ToolchainError) as error:
        approved_toolchain(repo, home)
    assert str(error.value) == MISMATCH
    assert lock(home, repo, monkeypatch).exit_code == 0
    record = only_record(home)

    alias = tmp_path / "alias"
    link(alias, repo)
    assert lock(home, alias, monkeypatch).output == "skip: repository toolchain (already done)\n"
    assert approved_toolchain(alias, home) == approved_toolchain(repo, home)
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "--quiet", str(repo), str(clone))
    with pytest.raises(ToolchainError) as error:
        approved_toolchain(clone, home)
    assert str(error.value) == MISMATCH
    assert lock(home, clone, monkeypatch).exit_code == 0
    assert len(list(locks(home).iterdir())) == 2
    assert record.is_file()


@pytest.mark.parametrize(("marker", "value"), [("LEGION_ROLE", "member"), ("LEGION_TASK", "brief.md")])
def test_member_markers_refuse_the_owner_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marker: str, value: str) -> None:
    monkeypatch.setenv(marker, value)
    home = tmp_path / "owner"
    with pytest.raises(ToolchainError, match="owner"):
        lock_toolchain(tmp_path / "repo", home)
    assert not locks(home).exists()


@pytest.mark.integration
def test_lock_requires_the_repository_root(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    child = dispatch.repo / "nested"
    child.mkdir()
    result = lock(dispatch.home, child, monkeypatch)
    assert result.exit_code == 1, result.output
    assert "repository root" in result.output
    assert not locks(dispatch.home).exists()


def test_custom_home_must_keep_lock_store_outside_repository(stock_repo: Path) -> None:
    home = stock_repo / "owner"
    with pytest.raises(ToolchainError, match="overlaps the repository"):
        lock_toolchain(stock_repo, home)
    assert not home.exists()


@pytest.mark.parametrize("relative", [".legion/configuration", ".legion/configuration/toolchains/guest"])
def test_lock_store_must_stay_outside_guest_mount(stock_repo: Path, tmp_path: Path, relative: str) -> None:
    home = tmp_path / "owner"
    settings = home / ".legion/configuration/personalisation.json"
    settings.parent.mkdir(parents=True)
    model = {"schemaVersion": 1, "agents": [{"id": "claude-g", "tool": "claude", "configDir": str(home / relative), "worker": "container"}], "channels": []}
    settings.write_text(json.dumps(model), encoding="utf-8")
    with pytest.raises(ToolchainError, match="overlaps container account"):
        lock_toolchain(stock_repo, home)
    assert not locks(home).exists()


def test_admission_refuses_a_target_worktree_inside_the_lock_store(stock_repo: Path, tmp_path: Path) -> None:
    home = tmp_path / "owner"
    with pytest.raises(ToolchainError, match="overlaps the repository"):
        approved_toolchain(stock_repo, home, worktree=locks(home) / "inside")


def test_lock_toolchain_help() -> None:
    result = CliRunner().invoke(main, ["lock-toolchain", "--help"])
    assert result.exit_code == 0, result.output
    assert "Lock this repository's reviewed Contained toolchain from the host" in result.output


@pytest.mark.integration
def test_working_tree_attributes_never_run_a_filter(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home, repo = dispatch.home, dispatch.repo
    git(repo, "config", "core.autocrlf", "false")
    marker = tmp_path / "filter-ran"
    git(repo, "config", "filter.evil.clean", f"touch {marker.as_posix()}")
    commit_recipe(repo)
    (repo / ".gitattributes").write_text(f"{NAME} filter=evil\n", encoding="utf-8")
    result = lock(home, repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert not marker.exists()
