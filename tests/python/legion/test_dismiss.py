import io
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Literal

import psutil
import pytest
import test_repository
from cli_runner import run
from click.testing import CliRunner, Result
from dispatch_fakes import reserve
from launch_fakes import (
    authorize,
    fixture_caller,
    read_contexts,
    register_launch,
)
from legion.cli import main
from legion.core._launch_record import read_guardian_launch
from legion.core._run import run_command
from legion.hook._turn_end import turn_end
from legion.services.context._context import context_call
from legion.services.repository._guard import guard
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores
from legion.services.strategy import StrategyError
from legion.services.strategy._activity import session
from test_files import (
    SHARE_READ,
    edited_during_wait,
    held,
    windows_only,
)

PLAN_LAST = "  Remove .legion/"
DONE = "Dismissed: legion is released from this repository."
SKIP = "skip: legion in this repository (already dismissed)\n"

code_repo_template = test_repository.code_repo_template


def git(repo: Path, *args: str) -> str:
    result = run_command("git", ["--literal-pathspecs", "-C", str(repo), *args])
    assert result.exit_code == 0, result.error
    return result.output.strip()


@pytest.fixture
def repo(tmp_path: Path, code_repo_template: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "code repo"
    shutil.copytree(code_repo_template, path)
    monkeypatch.chdir(path)
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    return path


def legion(*arguments: str, text: str = "") -> Result:
    return CliRunner().invoke(main, list(arguments), input=text)


def set_up(mode: Literal["private", "shared"]) -> None:
    assert legion("repository", "setup", "--mode", mode).exit_code == 0


def exclude_text(repo: Path) -> str:
    return (repo / ".git/info/exclude").read_text(encoding="utf-8")


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["private", "shared"])
def test_dismiss_restores_the_repository(repo: Path, mode: Literal["private", "shared"]) -> None:
    exclude_before = exclude_text(repo)
    set_up(mode)
    result = legion("dismiss", "--yes")
    lines = result.output.splitlines()
    assert result.exit_code == 0
    assert lines[-1] == DONE
    assert lines.index("Dismiss plan:") < lines.index(PLAN_LAST) < lines.index("Results:")
    restored_rules = any(line.strip().startswith("AGENTS.md ") and line.endswith(" restored") for line in lines[lines.index("Results:") + 1 :])
    assert restored_rules == (mode == "shared")
    assert ("Warning: this repository's legion history in .legion/ is deleted with it." in lines) == (mode == "private")
    assert not (repo / ".legion").exists()
    assert exclude_text(repo) == exclude_before
    assert (repo / ".gitignore").read_text(encoding="utf-8") == "existing/\n"
    assert (repo / "AGENTS.md").read_text(encoding="utf-8") == "owner rules\n"
    assert git(repo, "worktree", "list").count("\n") == 0


@pytest.mark.integration
@windows_only
def test_dismiss_keeps_rules_text_added_while_it_waits(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("shared")
    rules = repo / "AGENTS.md"
    edited = rules.read_bytes() + b"added by the owner\n"
    with held(rules, SHARE_READ) as release:
        edited_during_wait(monkeypatch, release, rules, edited)
        result = legion("dismiss", "--yes")
    assert result.exit_code != 0
    assert "changed while" in result.output
    assert rules.read_bytes() == edited


@pytest.mark.integration
def test_shared_changes_stay_uncommitted(repo: Path) -> None:
    set_up("shared")
    head = git(repo, "rev-parse", "HEAD")
    assert legion("dismiss", "--yes").exit_code == 0
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "status", "--porcelain")


@pytest.mark.integration
@pytest.mark.parametrize(("answer", "removed"), [("y\n", True), ("n\n", False), ("", False)])
def test_question_and_closed_input(repo: Path, answer: str, removed: bool) -> None:
    set_up("private")
    result = legion("dismiss", text=answer)
    assert result.exit_code == 0
    assert result.output.count("Apply? [y/N]") == 1
    assert (not (repo / ".legion").exists()) == removed
    assert (DONE in result.output) == removed


@pytest.mark.integration
@pytest.mark.parametrize("answer", ["y\n", "n\n"], ids=["confirmed", "cancelled"])
def test_dismiss_clears_pending_only_when_confirmed(repo: Path, answer: str, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("private")
    path = repo / ".git/legion/head.json"
    path.parent.mkdir(exist_ok=True)
    last = "hp5ydxf1da"
    pending = {"tag": last, "by": "codex-a", "what": "backlog: add", "files": ["backlog/a.md"]}
    path.write_text(json.dumps({"last": last, "pending": pending}), encoding="utf-8")
    assert legion("dismiss", text=answer).exit_code == 0
    assert json.loads(path.read_bytes()) == {"last": last, "pending": None if answer == "y\n" else pending}
    if answer == "y\n":
        set_up("private")
        monkeypatch.setattr(time, "time_ns", lambda: 0)
        with session(repo, operation="read"):
            pass
        assert json.loads(path.read_bytes())["last"] > last


@pytest.mark.integration
def test_failed_removal_keeps_the_interrupted_write(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("private")
    path = repo / ".git/legion/head.json"
    path.parent.mkdir(exist_ok=True)
    pending = {"tag": "hp5ydxf1da", "by": "codex-a", "what": "backlog: add", "files": ["backlog/a.md"]}
    path.write_text(json.dumps({"last": "hp5ydxf1da", "pending": pending}), encoding="utf-8")

    def locked(_path: object, **_options: object) -> None:
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", locked)
        result = legion("dismiss", text="y\n")
    assert result.exit_code == 1
    assert "failed: in use" in result.output
    assert json.loads(path.read_bytes())["pending"] == pending
    authorize(repo, monkeypatch)
    home = repo.parent
    with (
        pytest.raises(StrategyError, match="an earlier write was interrupted"),
        session(repo, Stores(home), operation="write", caller=fixture_caller(home)),
    ):
        pass


@pytest.mark.integration
@pytest.mark.parametrize("removed_session", [False, True])
def test_repeat_skips(repo: Path, removed_session: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("shared")
    assert legion("dismiss", "--yes").exit_code == 0
    if removed_session:
        home = repo.parent
        launch_id = register_launch(home, repo=repo, session=True)
        launch = read_guardian_launch(home, launch_id)
        assert launch is not None
        SessionStore(home).delete(launch.session_id)
        monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    result = legion("dismiss", "--yes")
    assert (result.exit_code, result.output) == (0, SKIP)
    if removed_session:
        repair = legion("repair")
        assert repair.exit_code == 1
        assert repair.output.startswith("This folder has no usable .legion setup.")


@pytest.mark.integration
@pytest.mark.usefixtures("repo")
def test_repository_without_legion_skips() -> None:
    result = legion("dismiss", "--yes")
    assert (result.exit_code, result.output) == (0, SKIP)


@pytest.mark.integration
def test_owner_content_is_kept(repo: Path) -> None:
    git(repo, "config", "core.autocrlf", "false")
    (repo / "AGENTS.md").write_bytes(b"owner rules\r\n")
    git(repo, "add", "--renormalize", ".")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "crlf")
    set_up("shared")
    rules = repo / "AGENTS.md"
    rules.write_bytes(rules.read_bytes() + b"owner tail\r\n")
    assert legion("dismiss", "--yes").exit_code == 0
    assert rules.read_bytes() == b"owner rules\r\nowner tail\r\n"


@pytest.mark.integration
def test_dismiss_keeps_existing_ignore_line_and_cleans_the_selected_rules(repo: Path) -> None:
    ignore = repo / ".gitignore"
    ignore.write_text("existing/\n.legion/temp/\n", encoding="utf-8")
    custom = repo / "TEAM.md"
    custom.write_text("team rules\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Owner rules")
    assert legion("repository", "setup", "--mode", "shared", "--rules-file", custom.name).exit_code == 0
    assert "legion orchestration" in custom.read_text(encoding="utf-8")
    assert legion("repository", "setup", "--mode", "shared", "--rules-file", custom.name).exit_code == 0
    result = legion("dismiss", "--yes")
    assert result.exit_code == 0
    assert ignore.read_text(encoding="utf-8") == "existing/\n.legion/temp/\n"
    assert "left in place: .legion/temp/" in result.output.split("Results:")[1]
    assert custom.read_text(encoding="utf-8") == "team rules\n"


@pytest.mark.integration
@pytest.mark.parametrize("name", ["AGENTS.md", "CLAUDE.md", "TEAM.md"])
def test_dismiss_shared_setup_without_edits_record(repo: Path, name: str) -> None:
    configuration = repo / ".legion/configuration"
    configuration.mkdir(parents=True)
    if name == "TEAM.md":
        (configuration / "workflow.md").write_text(f"## Repository choices\n\n- Rules file: `{name}`\n", encoding="utf-8")
    rules = repo / name
    rules.write_bytes(
        b"owner rules\r\n\r\n"
        b"## legion orchestration\r\n\r\n"
        b"- This repo uses the legion plugin. Modes: a session is a legion member only when `LEGION_ROLE=member` is set; "
        b"it acts as the overseer only when the owner asks to continue; otherwise it works ad hoc.\r\n"
        b"- Tasks go to the legion accounts named in the owner's legion personalisation, not to same-tool subagents.\r\n"
        b"- Plans go to the plan path, and specs to the Design choice, recorded in `.legion/configuration/workflow.md`.\r\n"
        b"- Fixed repo steps are scripts in `.legion/scripts/`, listed in `.legion/scripts/index.md`; use them instead of composing commands.\r\n"
        b"\n## Owner section\n\nowner tail\n"
    )
    ignore = repo / ".gitignore"
    ignore.write_text("existing/\n.legion/temp/\n.legion/docs/\n", encoding="utf-8")

    result = legion("dismiss", "--yes")

    assert result.exit_code == 0, result.output
    assert not (repo / ".legion").exists()
    assert rules.read_bytes() == b"owner rules\r\n\n## Owner section\n\nowner tail\n"
    assert ignore.read_text(encoding="utf-8") == "existing/\n.legion/temp/\n.legion/docs/\n"
    results = result.output.split("Results:")[1]
    assert ".gitignore" in results
    assert "left in place: .legion/temp/, .legion/docs/" in results
    assert legion("dismiss", "--yes").output == SKIP


@pytest.mark.integration
def test_dismiss_private_setup_without_edits_record(repo: Path) -> None:
    inner = repo / ".legion"
    inner.mkdir()
    git(inner, "init", "--quiet")
    exclude = repo / ".git/info/exclude"
    original = exclude.read_bytes() + b".legion/\n"
    exclude.write_bytes(original)

    result = legion("dismiss", "--yes")

    assert result.exit_code == 0, result.output
    assert not inner.exists()
    assert exclude.read_bytes() == original
    results = result.output.split("Results:")[1]
    assert "Git exclude file" in results
    assert "left in place: .legion/" in results


@pytest.mark.integration
@pytest.mark.parametrize(("caller", "answer", "approved"), [("owner", "n\n", False), ("guardian", "y\n", True), ("same-guardian", "", True)])
def test_dismiss_lists_peer_activity_and_asks_once(repo: Path, caller: str, answer: str, approved: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("private")
    home = repo.parent
    launch = ""
    if caller != "owner":
        guardian = "peer" if caller == "same-guardian" else "caller"
        launch = register_launch(home, repo=repo, guardian=guardian, session=True)
        read_contexts(home, launch)
        monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    elsewhere = home / "elsewhere"
    elsewhere.mkdir()
    reader = register_launch(home, "codex", "codex-a", repo=elsewhere, guardian="peer", session=True)
    nonreader = read_guardian_launch(home, register_launch(home, repo=repo, session=True))
    peer = read_guardian_launch(home, reader)
    assert peer is not None
    assert nonreader is not None
    with monkeypatch.context() as peer_env:
        peer_env.setenv("LEGION_LAUNCH_ID", reader)
        assert legion("mcp", "context", "-p", "path", str(repo)).exit_code == 0
    result = legion("dismiss", "--yes") if caller == "same-guardian" else legion("dismiss", text=answer)
    assert result.exit_code == 0, result.output
    line = next(line for line in result.output.splitlines() if line.startswith("Sessions that read this place:"))
    assert f"session {peer.session_id} (active just now)" in line
    assert nonreader.session_id not in line
    if launch:
        receipt = read_guardian_launch(home, launch)
        assert receipt is not None
        assert receipt.session_id not in line
    assert result.output.count("Apply? [y/N]") == (0 if caller == "same-guardian" else 1)
    assert (repo / ".legion").exists() is not approved
    if approved:
        monkeypatch.setattr(psutil.Process, "create_time", lambda _self: time.time())
        stop = json.dumps({"cwd": str(repo), "hook_event_name": "Stop", "stop_hook_active": False})
        environment = {"LEGION_LAUNCH_ID": launch}
        assert context_call(repo) in json.loads(turn_end(stop, home, environment))["reason"]
        followup = legion("mcp", "context")
        assert followup.exit_code == 0, followup.output
        place = legion("mcp", "context", "-p", "path", str(repo))
        assert place.exit_code == 0, place.output
        assert "There is no .legion here." in place.output
        note = legion("mcp", "context_write", "-p", "action", "add", "-p", "scope", "repo", "-p", "text", "Keep working.")
        assert note.exit_code == 1, note.output
        assert "This folder has no usable .legion setup. In a Git repository, legion repository setup creates it." in note.output
        assert json.loads(turn_end(stop, home, environment)) == {}
        status_json = legion("status", "--json")
        assert status_json.exit_code == 0, status_json.output
        assert "repository" not in json.loads(status_json.stdout)["data"]
        repeat = legion("dismiss", "--yes")
        assert (repeat.exit_code, repeat.output) == (0, SKIP)
        assert not (repo / ".legion").exists()
    if approved:
        receipt = read_guardian_launch(home, launch)
        assert receipt is not None
        handoff = legion("mcp", "overseer", "-p", "session", receipt.call_id, "-p", "handoff", "## Now\nKeep working.", "-p", "tags", '{"handoff.md": "none"}')
        assert handoff.exit_code == 0, handoff.output
        assert "Handoff saved." in handoff.output


@pytest.mark.integration
def test_dismiss_previews_unfinished_dispatches_before_the_question(repo: Path) -> None:
    set_up("private")
    assert reserve(repo.parent, "waiting", repo=repo)
    assert reserve(repo.parent, "elsewhere")

    result = legion("dismiss", text="n\n")
    line = "Unfinished dispatches, their results will be lost: waiting. Collect them, then copy any reports you want out of .legion/; dismiss deletes it."
    assert result.exit_code == 0, result.output
    assert result.output.index(line) < result.output.index("Apply? [y/N]")
    assert result.output.count("Apply? [y/N]") == 1
    assert "elsewhere" not in result.output
    assert (repo / ".legion").is_dir()


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows denies removal of an open log")
def test_dismiss_can_retry_after_an_open_member_log(repo: Path) -> None:
    exclude_before = exclude_text(repo)
    set_up("private")
    assert reserve(repo.parent, "writing", repo=repo)
    edits = repo / ".legion/configuration/repository-edits.json"
    before = edits.read_bytes()
    with (repo / ".legion/temp/member.log").open("w", encoding="utf-8"):
        result = legion("dismiss", "--yes")
    assert result.exit_code == 1, result.output
    assert "Running dispatches: writing. Repeat dismiss when they have ended." in result.output
    assert "Dismiss failed." in result.output
    assert edits.read_bytes() == before
    assert exclude_text(repo) != exclude_before
    assert (repo / ".legion/.git").is_dir()

    result = legion("dismiss", "--yes")
    assert result.exit_code == 0, result.output
    assert exclude_text(repo) == exclude_before
    assert not (repo / ".legion").exists()


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows denies replacement of an open rules file")
def test_dismiss_can_retry_after_an_open_rules_file(repo: Path) -> None:
    set_up("shared")
    rules = repo / "AGENTS.md"
    edits = repo / ".legion/configuration/repository-edits.json"
    before = edits.read_bytes()
    with rules.open(encoding="utf-8"):
        result = legion("dismiss", "--yes")
        assert result.exit_code == 1, result.output
        assert "Dismiss failed." in result.output
        assert edits.read_bytes() == before
        assert not (repo / ".legion/temp").exists()
        assert "legion orchestration" in rules.read_text(encoding="utf-8")

    result = legion("dismiss", "--yes")
    assert result.exit_code == 0, result.output
    assert DONE in result.output
    assert rules.read_text(encoding="utf-8") == "owner rules\n"
    assert not (repo / ".legion").exists()


@pytest.mark.integration
@pytest.mark.parametrize("late", ["session", "dispatch", "lane"])
def test_dismiss_checks_for_new_dispatches_and_lanes_at_confirmation(repo: Path, late: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    set_up("private")
    home = repo.parent
    lane = repo / ".legion/temp/late-lane"

    class ConfirmWithPeer(io.StringIO):
        def readline(self, size: int = -1, /) -> str:
            with guard(repo, timeout=0):
                if late == "session":
                    register_launch(home, "codex", "codex-a", repo=repo, guardian="late-peer", session=True)
                elif late == "dispatch":
                    assert reserve(home, "late-dispatch", repo=repo)
                else:
                    git(repo, "worktree", "add", "--quiet", "--detach", str(lane))
            return super().readline(size)

    monkeypatch.setattr(sys, "stdin", ConfirmWithPeer("y\n"))
    assert run(["dismiss"]) == (0 if late == "session" else 1)
    output = capsys.readouterr()
    assert output.out.count("Apply? [y/N]") == 1
    assert (repo / ".legion").exists() is (late != "session")
    if late == "dispatch":
        assert output.err == "New dispatches since the preview: late-dispatch. Run dismiss again to review them.\n"
    if late == "lane":
        assert output.err == f"New lane worktrees since the preview: {lane}. Run dismiss again to review them.\n"
        assert lane.is_dir()


@pytest.mark.integration
def test_dismiss_names_the_packs_and_stops_at_new_ones(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    set_up("private")
    docs = repo / ".legion/docs"
    shown = docs / "20260314-174455-ab12"
    shown.mkdir(parents=True)
    (shown / "Notes.txt").touch()
    late = docs / "20260314-174456-ab12"

    class ConfirmWithPack(io.StringIO):
        def readline(self, size: int = -1, /) -> str:
            with guard(repo, timeout=0):
                late.mkdir()
                (late / "index.json").write_text('{"title":"Notes"}', encoding="utf-8")
            return super().readline(size)

    monkeypatch.setattr(sys, "stdin", ConfirmWithPack("y\n"))
    code = run(["dismiss"])
    output = capsys.readouterr()
    assert "Artifact deleted with it: 1." in output.out
    assert output.err == f"New artifacts since the question: {late.name}. Start again to review them.\n"
    assert code == 1
    assert shown.is_dir()
    assert late.is_dir()


@pytest.mark.integration
@pytest.mark.parametrize("registered_repo", ["current", "different"])
def test_dismiss_only_counts_other_launches_in_this_repo(repo: Path, registered_repo: str, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("private")
    home = repo.parent
    registered_path = repo if registered_repo == "current" else home / "other repo"
    launch_id = register_launch(home, repo=registered_path, session=True)
    if registered_repo == "current":
        read_contexts(home, launch_id)
        monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    result = legion("dismiss", "--yes")
    assert result.exit_code == 0, result.output
    assert not (repo / ".legion").exists()


@pytest.mark.integration
@pytest.mark.parametrize("marker", ["LEGION_ROLE", "LEGION_TASK"])
def test_dismiss_refuses_members(repo: Path, marker: str, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up("private")
    monkeypatch.setenv(marker, "member")
    result = legion("dismiss", "--yes")
    assert result.exit_code == 1, result.output
    assert "Legion members cannot run" in result.output
    assert (repo / ".legion").exists()


@pytest.mark.integration
def test_lane_worktrees_are_removed(repo: Path) -> None:
    set_up("private")
    lane = repo / ".legion/temp/t1"
    git(repo, "worktree", "add", "--quiet", "-b", "lane-t1", str(lane))
    (lane / "unfinished.txt").write_text("work in progress", encoding="utf-8")
    result = legion("dismiss", "--yes")
    assert result.exit_code == 0
    assert f"Remove the lane worktree {lane} (has uncommitted work)" in result.output
    assert not (repo / ".legion").exists()
    assert "[lane-t1]" not in git(repo, "worktree", "list")


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows denies removal of an open lane file")
def test_dismiss_warns_when_a_running_dispatch_blocks_lane_removal(repo: Path) -> None:
    set_up("private")
    assert reserve(repo.parent, "writing", repo=repo)
    lane = repo / ".legion/temp/t1"
    git(repo, "worktree", "add", "--quiet", "-b", "lane-t1", str(lane))
    with (lane / "member.log").open("w", encoding="utf-8"):
        result = legion("dismiss", "--yes")
        assert result.exit_code == 1, result.output
    assert "Running dispatches: writing. Their lanes may already be partly removed. Repeat dismiss when they have ended." in result.output
