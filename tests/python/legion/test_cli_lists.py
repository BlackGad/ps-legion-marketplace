import json
import os
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cli_runner import run
from filelock import FileLock
from rich import console as rich_console

from legion.core._guardian import Guardian
from legion.core._guardian_store import create_guardian
from legion.core._home import guardians_lock, repo_key, run_folder
from legion.core._launch_record import launch_path, publish_launch
from legion.core._output import error_line
from legion.core._session_store import read_session, save_thread, sessions_folder
from legion.core._stop_event import registered
from legion.services import status as status_service
from legion.services.status import status

pytest_plugins = ["status_parity"]


def add_guardian(home: Path, guardian: str = "keeper") -> None:
    profile = home / ".legion/guardians" / guardian / "profile.md"
    profile.parent.mkdir(parents=True)
    profile.write_text("# Keeper\n", encoding="utf-8")


@pytest.fixture
def account_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    home = tmp_path / "home"
    settings = home / ".legion/configuration/personalisation.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"schemaVersion":1,"agents":[{"id":"claude-a","tool":"claude","configDir":"~/.claude"}],"channels":[]}', encoding="utf-8")
    return home


def test_account_list_prints_one_aligned_row_per_account(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    assert run(["--home", str(home), "account", "list"]) == 0
    output = capsys.readouterr()
    lines = output.out.splitlines()
    assert lines[0].startswith("Accounts ─")
    assert lines[1].split() == ["Account", "Tool", "Placement", "Details"]
    assert [line.split()[0] for line in lines[2:]] == ["claude-a", "codex-a", "copilot-box"]
    assert lines[2].startswith("claude-a     claude   local      legion ")
    assert lines[4].startswith("copilot-box  copilot  container  ")
    assert len({line.index("local") for line in lines[2:4]}) == 1


def test_account_list_json_uses_the_status_row_shape(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    expected = status(repo, home).model_dump(mode="json")["accounts"]
    assert run(["--home", str(home), "account", "list", "--json", "--width", "9", "--no-color"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["data"] == expected
    assert answer["ok"] is True


def test_account_list_stacks_at_a_given_width(account_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--home", str(account_home), "account", "list", "--width", "24"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert all(len(line) <= 24 for line in lines)
    assert "claude-a" in lines
    assert "   Tool       claude" in lines
    assert "   Placement  local" in lines


def test_account_list_color_and_plain_output_match(account_home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rich_console, "WINDOWS", False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("NO_COLOR", raising=False)
    root = ["--home", str(account_home)]
    command = ["account", "list", "--width", "80"]
    assert run([*root, *command]) == 0
    colored = capsys.readouterr().out
    assert "\x1b[" in colored
    plain = re.sub(r"\x1b\[[0-9;]*m", "", colored)
    for words in ([*root, "--no-color", *command], [*root, *command, "--no-color"]):
        assert run(words) == 0
        assert capsys.readouterr().out == plain
    monkeypatch.setenv("NO_COLOR", "")
    assert run([*root, *command]) == 0
    assert capsys.readouterr().out == plain


def test_channel_list_prints_kind_guardian_and_supported_tools(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    add_guardian(home)
    assert run(["--home", str(home), "channel", "list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("Channels ─")
    assert lines[1].split() == ["Channel", "Kind", "Guardian", "Supports"]
    assert lines[2].split() == ["main", "telegram", "keeper", "claude,", "codex"]
    assert len(lines) == 3


def test_channel_list_json_uses_the_status_row_shape(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    add_guardian(home)
    expected = status(repo, home).model_dump(mode="json")["channels"]
    assert expected
    assert run(["--home", str(home), "channel", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"] == expected


@pytest.mark.parametrize(
    ("words", "line"),
    [
        (["account", "list"], "No accounts yet. Run legion account add to see the tools."),
        (["channel", "list"], "No channels yet. Add one (the Guardian must exist first): legion channel add --id <id> --kind <kind> --target <chat> --guardian <guardian>"),
        (["guardian", "list"], "No Guardians yet. Run legion to set one up."),
        (["session", "list"], "No sessions yet. Run legion to start one."),
    ],
)
def test_empty_list_is_a_plain_line_with_exit_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, words: list[str], line: str) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LEGION_HOME", str(tmp_path / "home"))
    assert run(words) == 0
    output = capsys.readouterr()
    assert output.out == line + "\n"
    assert output.err == ""


@pytest.mark.parametrize("words", [["account", "list"], ["channel", "list"], ["guardian", "list"], ["session", "list"]])
def test_empty_json_list_is_an_empty_array(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, words: list[str]) -> None:
    monkeypatch.chdir(tmp_path)
    assert run(["--home", str(tmp_path / "home"), *words, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "data": [], "warnings": [], "error": None}


def test_settings_problems_are_counted_and_point_to_status(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    count = len(status(repo, home).problems)
    assert count > 0
    assert run(["--home", str(home), "channel", "list"]) == 0
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == f"{count} {'problem' if count == 1 else 'problems'} found. Run legion status to see them.\n"


def test_json_keeps_the_problem_note_on_stderr(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    assert run(["--home", str(home), "account", "list", "--json"]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out)["warnings"] == []
    assert output.err.endswith("found. Run legion status to see them.\n")


def test_error_line_flattens_and_keeps_one_prefix() -> None:
    assert error_line("Error: cannot read\n the repository") == "Error: cannot read the repository"


def test_a_failed_report_prints_a_text_error(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_repo: Path, _home: Path | None) -> None:
        raise OSError("cannot read the repository")

    monkeypatch.setattr(status_service, "status", broken)
    assert run(["--home", str(tmp_path), "account", "list"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == "Error: cannot read the repository\n"


def write_session(home: Path, identifier: str, folder: Path, last_used: datetime) -> None:
    record = sessions_folder(home) / identifier / "session.json"
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(
            {
                "id": identifier,
                "guardian": "river",
                "tool": "example",
                "account": "writer-a",
                "folder": str(folder),
                "created": (last_used - timedelta(days=1)).isoformat(),
                "last_used": last_used.isoformat(),
            }
        ),
        encoding="utf-8",
    )


def test_session_list_orders_by_last_use_and_keeps_conversation_ids_private(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home, folder = tmp_path / "home", tmp_path / "shop"
    last_used = datetime.now(UTC).replace(microsecond=123456) - timedelta(minutes=20)
    write_session(home, "a101", folder, last_used - timedelta(days=1))
    write_session(home, "a100", folder, last_used)
    save_thread(home, "a100", "private-conversation")
    words = ["--home", str(home), "session", "list"]
    assert run([*words, "--width", "40", "--no-color"]) == 0
    output = capsys.readouterr().out
    assert output.index("a100") < output.index("a101")
    assert "no work yet" in output
    assert "20 min ago" in output
    assert "writer-a" in output
    assert all(len(line) <= 40 for line in output.splitlines())
    assert "private-conversation" not in output
    assert run([*words, "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["data"][0] == {
        "id": "a100",
        "guardian": "river",
        "title": None,
        "account": "writer-a",
        "folder": str(folder),
        "last_used": last_used.isoformat().replace("+00:00", "Z"),
        "running": False,
    }
    assert answer["data"][1]["id"] == "a101"


def test_lists_match_each_live_registration_and_keep_broken_guardians(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home, folder = tmp_path / "home", tmp_path / "shop"
    create_guardian(home, Guardian("river", "River", ["Build the shop", "Review changes"]), "# River")
    broken = create_guardian(home, Guardian("stone", "Stone", ["Write guides"]), "# Stone")
    broken.with_name("guardian.json").write_text("{", encoding="utf-8")
    for identifier in ["a100", "a101", "a102", "a103"]:
        write_session(home, identifier, folder, datetime.now(UTC))
    for identifier in ["a100", "a101", "a102", "a103"]:
        publish_launch(launch_path(home, identifier * 8), "example", "writer-a", guardian="river", repo=folder, channel="", session_id=identifier)
    root = ["--home", str(home)]
    # The test process and its parent supply two live PIDs without launching a tool.
    parent = os.getppid()
    for pid, identifier in [(parent, "a101"), (2147483647, "a102")]:
        (run_folder(home) / f"{pid}.pid").write_text(f"{pid}\nexample\nwriter-a\n{identifier * 8}\nriver\n{repo_key(folder)}", encoding="utf-8")
    with registered(home, account=("example", "writer-a"), launch_id="a100" * 8, guardian="river", repo=repo_key(folder)):
        assert run([*root, "session", "list", "--json"]) == 0
        sessions = json.loads(capsys.readouterr().out)["data"]
        assert {row["id"] for row in sessions if row["running"]} == {"a100", "a101"}
        assert run([*root, "guardian", "list", "--json"]) == 0
        guardians = json.loads(capsys.readouterr().out)["data"]
        assert guardians[0] == {"id": "river", "name": "River", "duties": ["Build the shop", "Review changes"], "running_sessions": ["a100", "a101"], "problem": None}
        assert guardians[1]["id"] == "stone"
        assert "stone/guardian.json is unreadable" in guardians[1]["problem"]["problem"]
        assert run([*root, "guardian", "list", "--width", "40"]) == 0
        output = capsys.readouterr().out
        assert "Build the shop" in output
        assert "a100, a101" in output
        assert "Fix:" in output


def test_session_rename_saves_the_owners_title_without_touching_the_thread(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    now = datetime.now(UTC)
    write_session(tmp_path, "a100", tmp_path, now)
    save_thread(tmp_path, "a100", "private-conversation")
    thread = sessions_folder(tmp_path) / "a100" / "thread.json"
    before = thread.read_bytes()
    root = ["--home", str(tmp_path), "session"]
    title = "Shop: fix [payment] €"
    assert run([*root, "rename", "A1", title]) == 0
    assert capsys.readouterr().out == "Renamed session a100.\n"
    session = read_session(tmp_path, "a100")
    assert session.title == title
    assert session.title_by_owner is True
    assert session.last_used == now
    assert thread.read_bytes() == before
    assert run([*root, "list"]) == 0
    assert title in capsys.readouterr().out
    assert run([*root, "rename", "a100", title]) == 0
    assert capsys.readouterr().out == "skip: session title (already done)\n"


def test_session_rename_refuses_while_launch_admission_holds_the_guard(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_session(tmp_path, "a100", tmp_path, datetime.now(UTC))
    with FileLock(guardians_lock(tmp_path)):
        assert run(["--home", str(tmp_path), "session", "rename", "a100", "New title"]) == 1
    assert "Try renaming again" in capsys.readouterr().err
    assert read_session(tmp_path, "a100").title is None


def test_session_list_warns_about_an_unreadable_record_beside_the_rows(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for identifier in ["a100", "a101"]:
        write_session(tmp_path, identifier, tmp_path, datetime.now(UTC))
    (sessions_folder(tmp_path) / "a100" / "session.json").write_text("{", encoding="utf-8")
    assert run(["--home", str(tmp_path), "session", "list", "--json"]) == 0
    output = capsys.readouterr()
    answer = json.loads(output.out)
    assert output.err == ""
    assert [row["id"] for row in answer["data"]] == ["a101"]
    assert answer["warnings"][0].startswith("session a100 record is unreadable")


@pytest.mark.parametrize("title", ["\x1b[31mred", "\x9b31mred", "two\nlines", "two\u2028lines", "tab\there", "  "])
def test_session_rename_refuses_titles_that_are_not_plain_single_lines(tmp_path: Path, capsys: pytest.CaptureFixture[str], title: str) -> None:
    write_session(tmp_path, "a100", tmp_path, datetime.now(UTC))
    path = sessions_folder(tmp_path) / "a100" / "session.json"
    before = path.read_bytes()
    assert run(["--home", str(tmp_path), "session", "rename", "a100", title]) == 1
    output = capsys.readouterr()
    assert "one non-empty line" in output.err
    assert "\x1b" not in output.err
    assert "\x9b" not in output.err
    assert path.read_bytes() == before


@pytest.mark.parametrize(("identifier", "message"), [("b200", "No session matches"), ("a1", "matches several sessions"), ("../a100", "Use a short session ID")])
def test_session_rename_explains_how_to_find_an_id(tmp_path: Path, capsys: pytest.CaptureFixture[str], identifier: str, message: str) -> None:
    for session_id in ["a100", "a101"]:
        write_session(tmp_path, session_id, tmp_path, datetime.now(UTC))
    assert run(["--home", str(tmp_path), "session", "rename", identifier, "New title"]) == 1
    error = capsys.readouterr().err
    assert message in error
    assert "session list" in error
