import errno
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from cli_runner import run
from filelock import BaseFileLock
from test_guardian_state import registration
from test_hook import channel_receipt
from test_repository import git, snapshot

from legion.core import _home, _stop_event
from legion.hook._hook import guardian_note

if sys.platform == "win32":
    import _winapi

ROW: dict[str, str | bool] = {"id": "chat", "kind": "telegram", "target": "1", "guardian": "keeper"}
UNRELATED: dict[str, str | bool] = {"id": "spare", "kind": "telegram", "target": "2", "guardian": "other"}


_TEMPLATES: dict[bool, Path] = {}


@pytest.fixture(scope="session", autouse=True)
def repository_templates(tmp_path_factory: pytest.TempPathFactory) -> None:
    # Build each repository shape once per run and copy it, so tests do not repeat git init and setup.
    root = tmp_path_factory.mktemp("repository-templates")
    with pytest.MonkeyPatch.context() as patch:
        for name in ("HOME", "USERPROFILE"):
            patch.setenv(name, str(root))
        patch.setenv("GIT_CONFIG_GLOBAL", str(root / "gitconfig"))
        patch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        for setup in (False, True):
            repo = root / f"setup-{setup}"
            repo.mkdir()
            git(repo, "init", "--quiet")
            git(repo, "config", "user.name", "Fixture Owner")
            git(repo, "config", "user.email", "fixture@example.invalid")
            git(repo, "commit", "--quiet", "--allow-empty", "-m", "Fixture")
            if setup:
                assert run(["repository", "setup", "--repo", str(repo)]) == 0
            _TEMPLATES[setup] = repo


def prepare(repo: Path, *, setup: bool = True) -> Path:
    shutil.copytree(_TEMPLATES[setup], repo)
    return _home.resolve_directory(repo)


def save_rows(home: Path, *rows: dict[str, str | bool]) -> None:
    _home.settings_path(home).write_text(json.dumps({"schemaVersion": 1, "agents": [], "channels": rows}), encoding="utf-8")


def rows(home: Path) -> list[dict[str, str | bool]]:
    return json.loads(_home.settings_path(home).read_text(encoding="utf-8"))["channels"]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    for guardian in ("keeper", "recipient", "other"):
        _home.create_guardian(path, guardian, f"# {guardian}")
    _home.settings_path(path).parent.mkdir(parents=True)
    save_rows(path, ROW.copy())
    return path


@pytest.fixture
def repos(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[Path, Path]:
    prepared = prepare(tmp_path / "source"), prepare(tmp_path / "destination")
    capsys.readouterr()
    return prepared


def assignment(repo: Path) -> Path:
    return repo / ".legion/guardian"


def exclude(repo: Path) -> Path:
    return repo / ".legion/.git/info/exclude"


def move(home: Path, source: Path, destination: Path, *options: str) -> int:
    return run(["--home", str(home), "guardian", "transfer", "keeper", "--from", str(source), "--to", str(destination), *options])


def give(home: Path, giver: str = "keeper", recipient: str = "recipient", *options: str) -> int:
    return run(["--home", str(home), "guardian", "transfer", "--channel", "chat", "--from", giver, "--to", recipient, *options])


def assign(repo: Path, value: str | None) -> None:
    if value is not None:
        assignment(repo).write_bytes(value.encode("utf-8"))


MOVE_CASES = [
    ("", None, False, "invalid source"),
    ("keeper\n", "Bad Guardian\n", False, "invalid destination"),
    ("keeper\n", None, True, "skip source"),
    (None, None, True, "wrong source"),
    ("other\n", None, True, "wrong source"),
    ("keeper\n", None, False, "commit"),
    ("keeper\n", "keeper\n", False, "finish"),
    (None, "keeper\n", False, "skip destination"),
    (None, None, False, "wrong source"),
    ("other\n", "keeper\n", False, "other source"),
    ("keeper\n", "deleted\n", False, "occupied"),
    (None, "other\n", False, "occupied"),
]


def move_line(case: str, source: Path, destination: Path, *, check: bool) -> tuple[int, str]:
    if case in ("commit", "finish"):
        return 0, f"{'ready' if check else 'moved'}: keeper from {source} to {destination}"
    if case.startswith("skip"):
        return 0, f"skip: move keeper (already in {source if case == 'skip source' else destination})"
    messages = {
        "invalid source": f"{assignment(source)} is not a valid assignment; fix or delete it",
        "invalid destination": f"{assignment(destination)} is not a valid assignment; fix or delete it",
        "wrong source": f"{source} is not assigned to keeper",
        "other source": f"{source} belongs to other, not keeper",
        "occupied": f"{destination} belongs to {'other' if not assignment(source).exists() else 'deleted'}; it must be empty",
    }
    return 1, messages[case]


def assert_move_case(home: Path, repos: tuple[Path, Path], capsys: pytest.CaptureFixture[str], left: str | None, right: str | None, same: bool, case: str, check: bool) -> None:
    source, other = repos
    destination = source if same else other
    assign(source, left)
    if not same:
        assign(destination, right)
    before = snapshot(source), snapshot(other), exclude(source).read_bytes(), exclude(other).read_bytes(), _home.settings_path(home).read_bytes()
    code, line = move_line(case, source, destination, check=check)
    assert move(home, source, destination, *(["--check"] if check else [])) == code
    result = capsys.readouterr()
    assert (result.out, result.err) == ((line + "\n", "") if code == 0 else ("", line + "\n"))
    if check or case not in {"commit", "finish"}:
        assert (snapshot(source), snapshot(other), exclude(source).read_bytes(), exclude(other).read_bytes(), _home.settings_path(home).read_bytes()) == before
        return
    assert not assignment(source).exists()
    assert assignment(destination).read_bytes() == b"keeper\n"
    assert exclude(source).read_bytes() == before[2]
    if case == "commit":
        assert exclude(destination).read_text(encoding="utf-8").splitlines().count("/guardian") == 1
        assert rows(home) == [ROW | {"greet": True}]
    else:
        assert exclude(destination).read_bytes() == before[3]
        assert _home.settings_path(home).read_bytes() == before[4]
    assert {key: value for key, value in snapshot(source).items() if Path(key) != Path(".legion/guardian")} == {key: value for key, value in before[0].items() if Path(key) != Path(".legion/guardian")}
    assert {key: value for key, value in snapshot(destination).items() if Path(key) != Path(".legion/guardian")} == {
        key: value for key, value in before[1].items() if Path(key) != Path(".legion/guardian")
    }


@pytest.mark.integration
@pytest.mark.parametrize(("left", "right", "same", "case"), MOVE_CASES)
def test_move_truth_table(home: Path, repos: tuple[Path, Path], capsys: pytest.CaptureFixture[str], left: str | None, right: str | None, same: bool, case: str) -> None:
    assert_move_case(home, repos, capsys, left, right, same, case, False)


@pytest.mark.integration
@pytest.mark.parametrize(("left", "right", "same", "case"), MOVE_CASES)
def test_move_check_writes_nothing(home: Path, repos: tuple[Path, Path], capsys: pytest.CaptureFixture[str], left: str | None, right: str | None, same: bool, case: str) -> None:
    assert_move_case(home, repos, capsys, left, right, same, case, True)


@pytest.mark.integration
@pytest.mark.parametrize("problem", ["unprepared", "profile", "awake", "foreign-source", "foreign-destination", "receiver", "update", "tracked"])
def test_move_refusals(home: Path, repos: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str], problem: str) -> None:
    source, destination = repos
    assign(source, "keeper\n")
    if problem == "unprepared":
        destination = prepare(tmp_path / "plain", setup=False)
        message = "Set up this repository before assigning a Guardian"
    elif problem == "profile":
        _home.guardian_profile(home, "keeper").unlink()
        message = "Guardian keeper does not exist"
    elif problem in ("awake", "foreign-source", "foreign-destination"):
        guardian = "keeper" if problem == "awake" else "other"
        active = destination if problem == "foreign-destination" else source
        registration(home, os.getpid(), guardian=guardian, repo=active)
        message = f"{guardian} is awake in {active}; close it first"
    elif problem == "receiver":
        pid_file = home / ".legion/channels/telegram/chat/bridge.pid"
        pid_file.parent.mkdir(parents=True)
        pid_file.write_text(str(os.getpid()), encoding="utf-8")
        message = f"{pid_file} names live process {os.getpid()}."
    elif problem == "update":
        _stop_event.raise_stop(home)
        message = "an update is running; try again after it"
    else:
        git(source / ".legion", "add", "-f", "guardian")
        message = ".legion/guardian is tracked; remove it from Git first"
    before = snapshot(source), snapshot(destination), _home.settings_path(home).read_bytes()
    for options in ([], ["--check"]):
        assert move(home, source, destination, *options) == 1
        output = capsys.readouterr()
        assert output.out == ""
        assert len(output.err.splitlines()) == 1
        assert message in output.err
        assert (snapshot(source), snapshot(destination), _home.settings_path(home).read_bytes()) == before


def link_directory(alias: Path, target: Path) -> None:
    if sys.platform == "win32":
        _winapi.CreateJunction(str(target), str(alias))
    else:
        alias.symlink_to(target, target_is_directory=True)


def unlink_directory(alias: Path) -> None:
    if sys.platform == "win32":
        alias.rmdir()
    else:
        alias.unlink()


@pytest.mark.integration
def test_move_alias_and_link_paths(home: Path, repos: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source, destination = repos
    assign(source, "keeper\n")
    alias = tmp_path / "alias"
    link_directory(alias, source)
    link_directory(assignment(destination), source)
    try:
        assert move(home, source, alias) == 0
        assert capsys.readouterr().out == f"skip: move keeper (already in {source})\n"
        assert move(home, source, destination) == 1
        assert capsys.readouterr().err == ".legion/guardian is linked; use a real file and folder\n"
        assert assignment(source).read_bytes() == b"keeper\n"
    finally:
        unlink_directory(assignment(destination))
        unlink_directory(alias)


@pytest.mark.integration
def test_interrupted_move_finishes_with_the_explicit_pair(home: Path, repos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    source, destination = repos
    assign(source, "keeper\n")
    unlink = Path.unlink

    def interrupt(path: Path, missing_ok: bool = False) -> None:
        if path == assignment(source):
            raise PermissionError("cannot remove source")
        unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", interrupt)
        assert move(home, source, destination) == 1
    assert assignment(source).read_bytes() == assignment(destination).read_bytes() == b"keeper\n"
    assert rows(home) == [ROW | {"greet": True}]
    before = _home.settings_path(home).read_bytes()
    assert move(home, source, destination) == 0
    assert not assignment(source).exists()
    assert _home.settings_path(home).read_bytes() == before


@pytest.mark.integration
def test_competing_creator_is_never_overwritten(home: Path, repos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    source, destination = repos
    assign(source, "keeper\n")
    hard_link = os.link

    def compete(temp: Path, target: Path) -> None:
        if target == assignment(destination):
            target.write_bytes(b"other\n")
        hard_link(temp, target)

    monkeypatch.setattr(os, "link", compete)
    assert move(home, source, destination) == 1
    assert capsys.readouterr().err == f"{destination} belongs to other; it must be empty\n"
    assert assignment(source).read_bytes() == b"keeper\n"
    assert assignment(destination).read_bytes() == b"other\n"
    assert list(destination.glob(".legion/guardian.tmp-*")) == []


@pytest.mark.integration
def test_competing_creator_of_the_same_guardian_says_finish(home: Path, repos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    source, destination = repos
    assign(source, "keeper\n")
    hard_link = os.link

    def compete(temp: Path, target: Path) -> None:
        if target == assignment(destination):
            target.write_bytes(b"keeper\n")
        hard_link(temp, target)

    monkeypatch.setattr(os, "link", compete)
    assert move(home, source, destination) == 1
    assert capsys.readouterr().err == f"{destination} was just assigned; run this again to finish\n"
    assert assignment(source).read_bytes() == b"keeper\n"
    assert assignment(destination).read_bytes() == b"keeper\n"
    assert list(destination.glob(".legion/guardian.tmp-*")) == []


@pytest.mark.integration
def test_source_edited_after_checks_is_kept(home: Path, repos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    source, destination = repos
    assign(source, "keeper\n")
    hard_link = os.link

    def edit_source(temp: Path, target: Path) -> None:
        assignment(source).write_bytes(b"other\n")
        hard_link(temp, target)

    monkeypatch.setattr(os, "link", edit_source)
    assert move(home, source, destination) == 1
    assert capsys.readouterr().err == f"{assignment(source)} changed; run this again\n"
    assert assignment(source).read_bytes() == b"other\n"


@pytest.mark.integration
def test_filesystem_without_hard_links_refuses_in_one_line(home: Path, repos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    source, destination = repos
    assign(source, "keeper\n")

    def no_hard_links(_temp: Path, _target: Path) -> None:
        raise OSError(errno.EPERM, "hard links are not supported")

    monkeypatch.setattr(os, "link", no_hard_links)
    assert move(home, source, destination) == 1
    assert capsys.readouterr().err == f"{destination} does not support hard links; move by hand\n"
    assert assignment(source).read_bytes() == b"keeper\n"
    assert not assignment(destination).exists()
    assert list(destination.glob(".legion/guardian.tmp-*")) == []


@pytest.mark.integration
def test_move_commits_then_repeat_skips_and_reverse_restores(home: Path, repos: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    source, destination = repos
    assign(source, "keeper\n")
    assert move(home, source, destination) == 0
    assert capsys.readouterr().out == f"moved: keeper from {source} to {destination}\n"
    assert move(home, source, destination) == 0
    assert capsys.readouterr().out == f"skip: move keeper (already in {destination})\n"
    assert move(home, destination, source) == 0
    assert capsys.readouterr().out == f"moved: keeper from {destination} to {source}\n"
    assert assignment(source).read_bytes() == b"keeper\n"
    assert not assignment(destination).exists()


@pytest.mark.integration
def test_move_uses_only_the_explicit_pair(home: Path, repos: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source, destination = repos
    third = prepare(tmp_path / "third")
    capsys.readouterr()
    assign(destination, "keeper\n")
    assign(third, "keeper\n")
    assert move(home, source, destination) == 0
    assert capsys.readouterr().out == f"skip: move keeper (already in {destination})\n"
    assign(source, "other\n")
    assert move(home, source, destination) == 1
    assert capsys.readouterr().err == f"{source} belongs to other, not keeper\n"
    assert assignment(source).read_bytes() == b"other\n"
    assert assignment(destination).read_bytes() == assignment(third).read_bytes() == b"keeper\n"


@pytest.mark.integration
def test_move_across_volumes(home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    second = os.environ.get("LEGION_TEST_SECOND_VOLUME")
    if not second:
        pytest.skip("LEGION_TEST_SECOND_VOLUME is not set")
    assert tmp_path.stat().st_dev != Path(second).stat().st_dev
    with TemporaryDirectory(prefix="legion-test-", dir=second) as folder:
        source, destination = prepare(tmp_path / "source"), prepare(Path(folder) / "destination")
        capsys.readouterr()
        assign(source, "keeper\n")
        assert move(home, source, destination) == 0
        assert capsys.readouterr().out == f"moved: keeper from {source} to {destination}\n"
        assert assignment(destination).read_bytes() == b"keeper\n"
        assert not assignment(source).exists()


@pytest.mark.integration
def test_give_and_give_back(home: Path, repos: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    save_rows(home, ROW.copy(), UNRELATED.copy())
    token = home / ".legion/channels/telegram/chat/token"
    token.parent.mkdir(parents=True)
    token.write_bytes(b"fixture")
    before = tuple(map(snapshot, repos))
    original = _home.settings_path(home).read_bytes()
    assert give(home, "keeper", "recipient", "--check") == 0
    assert capsys.readouterr().out == "ready: channel chat from keeper to recipient\n"
    assert _home.settings_path(home).read_bytes() == original
    assert give(home) == 0
    assert capsys.readouterr().out == "gave: channel chat from keeper to recipient\n"
    assert rows(home) == [ROW | {"guardian": "recipient", "greet": True}, UNRELATED]
    assert give(home) == 0
    assert capsys.readouterr().out == "skip: give channel chat (already done)\n"
    assert give(home, "recipient", "keeper") == 0
    assert capsys.readouterr().out == "gave: channel chat from recipient to keeper\n"
    assert rows(home) == [ROW | {"greet": True}, UNRELATED]
    assert tuple(map(snapshot, repos)) == before
    assert token.read_bytes() == b"fixture"


@pytest.mark.integration
@pytest.mark.parametrize("problem", ["third owner", "collision", "cross-kind collision", "profile", "giver awake", "recipient awake", "update"])
def test_give_refusals(home: Path, capsys: pytest.CaptureFixture[str], problem: str) -> None:
    if problem == "third owner":
        save_rows(home, ROW | {"guardian": "other"})
        message = "other"
    elif problem.endswith("collision"):
        kind = "teams" if problem == "cross-kind collision" else "telegram"
        save_rows(home, ROW.copy(), UNRELATED | {"guardian": "recipient", "kind": kind})
        message = f"recipient already owns {kind} channel 'spare'"
        assert give(home, "keeper", "recipient", "--check") == 1
        assert message in capsys.readouterr().err
    elif problem == "profile":
        _home.guardian_profile(home, "recipient").unlink()
        message = "Guardian recipient does not exist"
    elif problem.endswith("awake"):
        guardian = "keeper" if problem == "giver awake" else "recipient"
        registration(home, os.getpid(), guardian=guardian)
        message = f"{guardian} is awake"
    else:
        _stop_event.raise_stop(home)
        message = "an update is running; try again after it"
    before = _home.settings_path(home).read_bytes()
    assert give(home) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert message in output.err
    assert len(output.err.splitlines()) == 1
    assert _home.settings_path(home).read_bytes() == before


@pytest.fixture
def late_launcher(home: Path) -> Iterator[subprocess.Popen[str]]:
    script = """
import sys
from pathlib import Path
from legion.core._stop_event import registered

sys.stdin.readline()
with registered(Path(sys.argv[1]), account=("claude", "fixture"), launch_id="late", guardian="recipient", repo=sys.argv[1]):
    print("registered", flush=True)
    sys.stdin.readline()
"""
    with subprocess.Popen([sys.executable, "-c", script, str(home)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
        try:
            yield child
        finally:
            child.communicate("\n\n", timeout=10)


@pytest.mark.integration
@pytest.mark.parametrize("change", ["row", "awake"])
def test_give_refuses_when_the_row_changed_after_check(home: Path, change: str, monkeypatch: pytest.MonkeyPatch, late_launcher: subprocess.Popen[str], capsys: pytest.CaptureFixture[str]) -> None:
    acquire = BaseFileLock.acquire
    path = _home.settings_path(home)

    def change_before_acquiring(lock: BaseFileLock, *args: Any, **kwargs: Any) -> Any:
        if lock.lock_file == f"{path.resolve()}.lock":
            if change == "row":
                save_rows(home, ROW | {"target": "changed"})
            else:
                assert late_launcher.stdin is not None
                assert late_launcher.stdout is not None
                late_launcher.stdin.write("\n")
                late_launcher.stdin.flush()
                assert late_launcher.stdout.readline().strip() == "registered"
        return acquire(lock, *args, **kwargs)

    monkeypatch.setattr(BaseFileLock, "acquire", change_before_acquiring)
    assert give(home) == 1
    message = "channel chat changed; run this again" if change == "row" else "recipient is awake"
    assert message in capsys.readouterr().err
    assert rows(home) == ([ROW | {"target": "changed"}] if change == "row" else [ROW])


@pytest.mark.integration
def test_move_arms_greet_before_destination(home: Path, repos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    source, destination = repos
    assign(source, "keeper\n")
    hard_link = os.link

    def interrupt(temp: Path, target: Path) -> None:
        if target == assignment(destination):
            assert rows(home) == [ROW | {"greet": True}]
            raise PermissionError("cannot publish destination")
        hard_link(temp, target)

    monkeypatch.setattr(os, "link", interrupt)
    assert move(home, source, destination) == 1
    assert assignment(source).read_bytes() == b"keeper\n"
    assert not assignment(destination).exists()
    launch = channel_receipt(home, source, "keeper", "chat")
    assert "Owed greeting on channel chat" in guardian_note(source, str(home), launch)
    assert guardian_note(destination, str(home), launch).startswith("No Guardian:")


@pytest.mark.integration
def test_completed_skip_never_rearms(home: Path, repos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    source, destination = repos
    assign(source, "keeper\n")
    assert move(home, source, destination) == 0
    launch_id = channel_receipt(home, destination, "keeper", "chat")
    pid_file = registration(home, os.getpid(), launch_id, "keeper", destination)
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    assert run(["--home", str(home), "channel", "greeted", "chat"]) == 0
    pid_file.unlink()
    before = _home.settings_path(home).read_bytes()
    assert move(home, source, destination) == 0
    assert _home.settings_path(home).read_bytes() == before
    assert give(home) == 0
    launch_id = channel_receipt(home, destination, "recipient", "chat")
    pid_file = registration(home, os.getpid(), launch_id, "recipient", destination)
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    assert run(["--home", str(home), "channel", "greeted", "chat"]) == 0
    pid_file.unlink()
    before = _home.settings_path(home).read_bytes()
    assert give(home) == 0
    assert _home.settings_path(home).read_bytes() == before


@pytest.mark.integration
def test_old_rows_without_greet_stay_silent(home: Path, repos: tuple[Path, Path]) -> None:
    source, _ = repos
    launch = channel_receipt(home, source, "keeper", "chat")
    assert "Connected channel: chat (Telegram)." in guardian_note(source, str(home), launch)
    assert "Owed greeting" not in guardian_note(source, str(home), launch)
