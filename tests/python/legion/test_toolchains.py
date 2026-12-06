import hashlib
import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner, Result
from conftest import REPO
from container_fakes import Containers
from test_contained import (
    CONTAINED_WAIT,
    configure_guest,
    containers as containers_fixture,
    journal_rows,
    link,
    write_project,
)
from test_dispatch import DispatchBench, git
from test_dispatch import dispatch as dispatch_fixture

from legion.cli import main
from legion.core import _home
from legion.services.dispatch.toolchains import ToolchainError, approved_toolchain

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


def test_owner_adopts_a_member_proposed_toolchain(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    reference = REPO / "docs/reference.md"
    assert f"> {MISMATCH}" in reference.read_text(encoding="utf-8")

    agent = configure_guest(dispatch)
    git(dispatch.repo, "config", "core.autocrlf", "false")
    proposal = containers.state / NAME
    proposal.write_bytes(RECIPE)
    dispatch.start("propose", account=agent.id)
    finished = dispatch.wait("propose", CONTAINED_WAIT)
    assert finished.returncode == 0, finished.stdout
    proposal.unlink()

    assert git(dispatch.worktree, "show", f"HEAD:{NAME}") == RECIPE.decode().strip()
    assert not (dispatch.repo / NAME).exists()
    stock_builds = containers.builds()
    assert len(stock_builds) == 1
    assert "apt-get install --no-install-recommends --yes ca-certificates git nodejs npm" in json.loads((containers.state / "build.json").read_bytes())["script"]

    dispatch.start("before-merge", account=agent.id)
    finished = dispatch.wait("before-merge", CONTAINED_WAIT)
    assert finished.returncode == 0, finished.stdout
    assert containers.builds() == stock_builds

    git(dispatch.repo, "merge", "--ff-only", "fixture")
    calls = containers.calls()
    refusal = dispatch.call("before-lock", account=agent.id)
    assert refusal["isError"]
    (message,) = refusal["content"]
    assert message["text"].splitlines()[-1].endswith(MISMATCH)
    assert containers.calls() == calls

    help_result = CliRunner().invoke(main, ["lock-toolchain", "--help"])
    assert help_result.exit_code == 0, help_result.output
    assert "Lock this repository's reviewed Contained toolchain from the host" in help_result.output
    assert lock(dispatch.home, dispatch.repo, monkeypatch).output == "locked: repository toolchain\n"
    assert containers.calls() == calls

    dispatch.start("custom", account=agent.id)
    finished = dispatch.wait("custom", CONTAINED_WAIT)
    assert finished.returncode == 0, finished.stdout
    capture = json.loads((containers.state / "build.json").read_bytes())
    assert capture["dockerfile"].startswith(f"FROM {BASE}\n")
    assert capture["script"] == RECIPE.decode().split("\n", 1)[1]
    assert len(containers.builds()) == 2

    calls = containers.calls()
    dispatch.start("warm", account=agent.id)
    finished = dispatch.wait("warm", CONTAINED_WAIT)
    assert finished.returncode == 0, finished.stdout
    warm_calls = containers.calls()[len(calls) :]
    assert any(call[:1] == ["docker"] and call[3:4] == ["start"] for call in warm_calls)
    assert not any(call[:2] == ["devcontainer", "up"] for call in warm_calls)
    assert len(containers.builds()) == 2


@pytest.mark.parametrize("dirty", [False, True])
def test_contained_admission_refuses_unapproved_recipe_before_docker(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch, dirty: bool) -> None:
    agent = configure_guest(dispatch)
    commit_recipe(dispatch.repo)
    if dirty:
        result = lock(dispatch.home, dispatch.repo, monkeypatch)
        assert result.exit_code == 0, result.output
        (dispatch.repo / NAME).write_bytes(RECIPE + b"# dirty\n")
    dispatch.refuse("boxed", "clean" if dirty else MISMATCH, account=agent.id)
    assert containers.calls() == []
    assert not _home.dispatch_journal(dispatch.home).exists()


def test_contained_build_uses_only_captured_recipe_and_packaged_inputs(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = configure_guest(dispatch)
    git(dispatch.repo, "config", "core.autocrlf", "false")
    commit_recipe(dispatch.repo, RECIPE.replace(b"\n", b"\r\n"))
    result = lock(dispatch.home, dispatch.repo, monkeypatch)
    assert result.exit_code == 0, result.output
    recipe = dispatch.repo / NAME
    (containers.state / "change-recipe").write_text(str(recipe), encoding="utf-8")
    (dispatch.repo / ".devcontainer").mkdir()
    (dispatch.repo / ".devcontainer/devcontainer.json").write_text('{"privileged": true}', encoding="utf-8")
    dispatch.start("boxed", account=agent.id)
    finished = dispatch.wait("boxed", CONTAINED_WAIT)
    assert finished.returncode == 0, finished.stdout
    assert recipe.read_bytes() == b"changed after admission\n"
    (build,) = containers.builds()
    assert build[4:10:2] == ["--tag", "--iidfile", "--file"]
    for folder in (dispatch.repo, dispatch.worktree, dispatch.home, Path(agent.config_dir)):
        assert all(str(folder) not in argument for argument in build)
    capture = json.loads((containers.state / "build.json").read_bytes())
    assert capture["dockerfile"].startswith(f"FROM {BASE}\nUSER root\n")
    assert "RUN /bin/sh -e " in capture["dockerfile"]
    assert "apt-get" not in capture["dockerfile"]
    assert "HEALTHCHECK NONE" in capture["dockerfile"]
    assert "ENTRYPOINT []" in capture["dockerfile"]
    assert capture["script"] == "# Packages\napt-get update\n"
    assert {file.split("/")[0] for file in capture["files"]} == {"Dockerfile", "toolchain.sh", "check.sh", "guest.py", "skills", "hooks", "plugin.json", "legion"}
    assert not any("__pycache__" in file for file in capture["files"])
    ((_, launch),) = journal_rows(dispatch)
    assert launch["tag"] == build[5]
    assert len(build[5].split(":")[1]) == 64
    assert launch["image"] == "sha256:" + "cd" * 32
    assert dispatch.start("boxed", account=agent.id)["guest_check_pending"] is True


def test_contained_warm_build_review_and_resume_require_the_current_lock(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = configure_guest(dispatch, tool="codex")
    commit_recipe(dispatch.repo)
    assert lock(dispatch.home, dispatch.repo, monkeypatch).exit_code == 0
    dispatch.start("build", account=agent.id)
    assert dispatch.wait("build", CONTAINED_WAIT).returncode == 0
    (parked,) = containers.state.glob("*.container")
    dispatch.start("warm-build", account=agent.id)
    assert dispatch.wait("warm-build", CONTAINED_WAIT).returncode == 0

    git(dispatch.worktree, "switch", "--detach")
    review = {"mode": "review", "commit": git(dispatch.worktree, "rev-parse", "HEAD"), "account": agent.id}
    dispatch.start("review", **review)
    assert dispatch.wait("review", CONTAINED_WAIT).returncode == 0
    dispatch.start("resume", resume="review", **review)
    assert dispatch.wait("resume", CONTAINED_WAIT).returncode == 0
    assert list(containers.state.glob("*.container")) == [parked]
    assert len(containers.builds()) == 1

    git(dispatch.repo, "rm", "--", NAME)
    commit(dispatch.repo)
    calls = containers.calls()
    dispatch.refuse("unlocked-review", MISMATCH, **review)
    dispatch.refuse("unlocked-resume", MISMATCH, resume="review", **review)
    git(dispatch.worktree, "switch", "fixture")
    dispatch.refuse("unlocked-build", MISMATCH, account=agent.id)
    assert containers.calls() == calls
    assert parked.is_file()
    assert lock(dispatch.home, dispatch.repo, monkeypatch).exit_code == 0
    dispatch.start("stock", account=agent.id)
    assert dispatch.wait("stock", CONTAINED_WAIT).returncode == 0
    assert not parked.exists()
    assert len(containers.builds()) == 2
    launches = dict(journal_rows(dispatch))
    assert launches["build"]["image"] == launches["stock"]["image"]
    assert launches["build"]["tag"] != launches["stock"]["tag"]


def test_contained_prerequisite_failure_precedes_reservation(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = configure_guest(dispatch)
    commit_recipe(dispatch.repo, f"FROM {BASE}\n".encode())
    assert lock(dispatch.home, dispatch.repo, monkeypatch).exit_code == 0
    failure = "Legion image requires run legion lock-toolchain now. Check Dockerfile.legion."
    (containers.state / "fail-build").write_text(f"#10 0.3 {failure}\n" + "docker summary " * 40, encoding="utf-8")
    refusal = dispatch.call("boxed", account=agent.id)
    assert refusal["isError"]
    (message,) = refusal["content"]
    assert message["text"].splitlines()[-1].endswith("docker build of the Legion member image failed; see the Legion log and check Dockerfile.legion")
    assert "lock-toolchain" not in message["text"]
    capture = json.loads((containers.state / "build.json").read_bytes())
    assert capture["script"] is None
    assert "toolchain.sh" not in capture["dockerfile"]
    assert not _home.dispatch_journal(dispatch.home).exists()
    assert not any(call[:2] == ["devcontainer", "up"] for call in containers.calls())


def test_owner_locks_and_relocks_exact_committed_bytes(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = dispatch.home, dispatch.repo
    git(repo, "config", "core.autocrlf", "false")
    write_project(repo, '{"schemaVersion":1,"securityLevel":"contained"}')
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


@pytest.mark.parametrize("committed_crlf", [False, True])
def test_reader_uses_committed_bytes_and_normalizes_only_script(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, committed_crlf: bool) -> None:
    home, repo = dispatch.home, dispatch.repo
    git(repo, "config", "core.autocrlf", "false")
    (repo / ".gitattributes").write_bytes(f"{NAME} {'-text' if committed_crlf else 'text eol=crlf'}\n".encode())
    git(repo, "add", ".gitattributes")
    crlf = RECIPE.replace(b"\n", b"\r\n")
    blob = crlf if committed_crlf else RECIPE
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


def test_absence_and_committed_deletion_require_matching_stock(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    home, repo = dispatch.home, dispatch.repo
    assert approved_toolchain(repo, home) is None
    assert not locks(home).exists()
    assert lock(home, repo, monkeypatch).output == "locked: stock toolchain\n"
    record = only_record(home)
    assert json.loads(record.read_bytes()) == "stock"
    assert approved_toolchain(repo, home) is None

    commit_recipe(repo)
    with pytest.raises(ToolchainError) as error:
        approved_toolchain(repo, home)
    assert str(error.value) == MISMATCH
    assert lock(home, repo, monkeypatch).exit_code == 0
    before = record.read_bytes()
    commit_recipe(repo, RECIPE + b"# a different hash\n")
    with pytest.raises(ToolchainError) as error:
        approved_toolchain(repo, home)
    assert str(error.value) == MISMATCH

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


@pytest.mark.parametrize("change", ["untracked", "added", "staged-only", "worktree", "skip-worktree", "assume-unchanged", "linked", "dangling", "directory"])
def test_lock_refuses_an_unclean_or_nonregular_recipe(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    home, repo = dispatch.home, dispatch.repo
    path = repo / NAME
    before = None
    if change in ("staged-only", "worktree", "skip-worktree", "assume-unchanged"):
        commit_recipe(repo)
        assert lock(home, repo, monkeypatch).exit_code == 0
        before = only_record(home).read_bytes()
        path.write_bytes(RECIPE + b"# formerly reviewed bytes changed\n")
        if change == "staged-only":
            git(repo, "add", "--", NAME)
            path.write_bytes(RECIPE)
        elif change in ("skip-worktree", "assume-unchanged"):
            git(repo, "update-index", f"--{change}", "--", NAME)
    elif change in ("linked", "dangling"):
        target = home / "target"
        target.mkdir()
        link(path, target)
        if change == "dangling":
            target.rmdir()
    elif change == "directory":
        path.mkdir()
    else:
        path.write_bytes(RECIPE)
        if change == "added":
            git(repo, "add", "--", NAME)

    result = lock(home, repo, monkeypatch)
    assert result.exit_code == 1, result.output
    assert NAME in result.output
    assert len(result.output.splitlines()) == 1
    if before is not None:
        assert only_record(home).read_bytes() == before
    else:
        assert not locks(home).exists()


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
def test_malformed_recipe_preserves_the_lock(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, blob: bytes) -> None:
    home, repo = dispatch.home, dispatch.repo
    assert lock(home, repo, monkeypatch).exit_code == 0
    record = only_record(home)
    commit_recipe(repo, blob)
    result = lock(home, repo, monkeypatch)
    assert result.exit_code == 1, result.output
    assert NAME in result.output
    assert len(result.output.splitlines()) == 1
    assert json.loads(record.read_bytes()) == "stock"


@pytest.mark.parametrize("damage", ["invalid JSON", "invalid selection", "linked directory", "directory record"])
def test_invalid_lock_state_is_refused(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, damage: str) -> None:
    home, repo = dispatch.home, dispatch.repo
    assert lock(home, repo, monkeypatch).exit_code == 0
    record = only_record(home)
    if damage == "linked directory":
        target = record.parent.rename(home / "outside")
        link(record.parent, target)
    elif damage == "directory record":
        record.unlink()
        record.mkdir()
    else:
        record.write_text(damage if damage == "invalid JSON" else json.dumps("a" * 63), encoding="utf-8")

    result = lock(home, repo, monkeypatch)
    assert result.exit_code == 1, result.output
    assert "toolchain lock" in result.output
    with pytest.raises(ToolchainError, match="toolchain lock"):
        approved_toolchain(repo, home)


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


@pytest.mark.parametrize("marker", ["LEGION_ROLE", "LEGION_TASK"])
def test_member_markers_refuse_the_owner_command(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, marker: str) -> None:
    monkeypatch.setenv(marker, "member" if marker == "LEGION_ROLE" else "brief.md")
    result = lock(dispatch.home, dispatch.repo, monkeypatch)
    assert result.exit_code == 1, result.output
    assert "owner" in result.output
    assert not locks(dispatch.home).exists()


def test_lock_requires_the_repository_root(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    child = dispatch.repo / "nested"
    child.mkdir()
    result = lock(dispatch.home, child, monkeypatch)
    assert result.exit_code == 1, result.output
    assert "repository root" in result.output
    assert not locks(dispatch.home).exists()


def test_custom_home_must_keep_lock_store_outside_repository(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch) -> None:
    home = dispatch.repo / "owner"
    result = lock(home, dispatch.repo, monkeypatch)
    assert result.exit_code == 1, result.output
    assert "overlaps the repository" in result.output
    assert not home.exists()


@pytest.mark.parametrize("relative", [".legion/configuration", ".legion/configuration/toolchains/guest"])
def test_lock_store_must_stay_outside_guest_mount(dispatch: DispatchBench, monkeypatch: pytest.MonkeyPatch, relative: str) -> None:
    home, repo = dispatch.home, dispatch.repo
    settings = home / ".legion/configuration/personalisation.json"
    model = json.loads(settings.read_bytes())
    model["agents"].append({"id": "claude-g", "tool": "claude", "configDir": str(home / relative), "guest": True})
    settings.write_text(json.dumps(model), encoding="utf-8")
    result = lock(home, repo, monkeypatch)
    assert result.exit_code == 1, result.output
    assert "overlaps guest account" in result.output
    assert not locks(home).exists()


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


def test_build_hides_the_owner_proxy_settings(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch)
    dispatch.start("boxed", account=agent.id)
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0
    (build,) = containers.builds()
    arguments = {build[index + 1] for index, word in enumerate(build) if word == "--build-arg"}
    assert arguments == {f"{name}=" for word in ("HTTP", "HTTPS", "FTP", "NO", "ALL") for name in (f"{word}_PROXY", f"{word.lower()}_proxy")}


def test_admission_refuses_a_target_worktree_that_holds_the_lock_store(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch)
    inner = locks(dispatch.home) / "inside"
    git(dispatch.repo, "worktree", "add", "-qb", "inside", str(inner))
    calls = containers.calls()
    refusal = dispatch.call("boxed", account=agent.id, worktree=inner)
    assert refusal["isError"]
    assert "overlaps the repository" in refusal["content"][0]["text"]
    assert containers.calls() == calls
    assert not _home.dispatch_journal(dispatch.home).exists()
