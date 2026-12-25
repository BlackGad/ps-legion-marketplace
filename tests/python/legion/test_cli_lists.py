import json
import os
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from app_fakes import make_link
from cli_runner import run
from legion.core._generated import owner_shell_literal
from legion.core._output import error_line
from legion.host._host_client import read_service
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._session_store import SessionStore
from legion.services.status import _settings, status
from legion.services.stores import Stores
from rich import console as rich_console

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
    _repo, home = parity_home
    expected = status(Stores(home), read_service).model_dump(mode="json")["accounts"]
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
    assert "● claude-a" in plain
    for words in ([*root, "--no-color", *command], [*root, *command, "--no-color"]):
        assert run(words) == 0
        output = capsys.readouterr().out
        assert "●" not in output
        assert any(line.split()[:2] == ["claude-a", "claude"] for line in output.splitlines())
    monkeypatch.setenv("NO_COLOR", "")
    assert run([*root, *command]) == 0
    assert capsys.readouterr().out == output


def test_channel_list_prints_kind_guardian_and_supported_tools(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    add_guardian(home)
    assert run(["--home", str(home), "channel", "list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("Channels ─")
    assert lines[1].split() == ["Channel", "Kind", "Guardian", "Supports"]
    assert lines[2].split() == ["main", "telegram", "keeper", "claude,", "codex"]
    assert len(lines) == 3


def test_channel_list_json_includes_supported_tools(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _repo, home = parity_home
    add_guardian(home)
    expected = [{"id": "main", "kind": "telegram", "guardian": "keeper", "tools": ["claude", "codex"]}]
    assert run(["--home", str(home), "channel", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"] == expected


@pytest.mark.parametrize(
    ("words", "line"),
    [
        (["account", "list"], "No accounts yet. Run {legion} account add to see the tools."),
        (
            ["channel", "list"],
            ("No channels yet. Connect a program in legion, or add one (the Guardian must exist first): {legion} channel add --id <id> --kind <kind> --target <chat> --guardian <guardian>"),
        ),
        (["guardian", "list"], "No Guardians yet. Run {legion} to set one up."),
        (["session", "list"], "No sessions yet. Run {legion} to start one."),
    ],
)
@pytest.mark.parametrize("alternate", [True, False])
def test_empty_list_is_a_plain_line_with_exit_zero(alternate: bool, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, words: list[str], line: str) -> None:
    monkeypatch.chdir(tmp_path)
    home = str(tmp_path / "home")
    if not alternate:
        monkeypatch.setenv("HOME", home)
        monkeypatch.setenv("USERPROFILE", home)
    monkeypatch.setenv("LEGION_HOME", home)
    assert run(words) == 0
    output = capsys.readouterr()
    assert output.out == line.replace("{legion}", f"legion --home {owner_shell_literal(home)}" if alternate else "legion") + "\n"
    assert output.err == ""


@pytest.mark.parametrize("words", [["account", "list"], ["channel", "list"], ["guardian", "list"], ["session", "list"]])
def test_empty_json_list_is_an_empty_array(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, words: list[str]) -> None:
    monkeypatch.chdir(tmp_path)
    assert run(["--home", str(tmp_path / "home"), *words, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "data": [], "warnings": [], "error": None}


def test_channel_list_explains_a_missing_guardian(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    assert run(["--home", str(home), "channel", "list", "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["data"] == []
    assert any("no usable Guardian profile" in warning for warning in answer["warnings"])


def test_json_keeps_the_problem_note_on_stderr(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    assert run(["--home", str(home), "account", "list", "--json"]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out)["warnings"] == []
    assert output.err == ""


def test_error_line_flattens_and_keeps_one_prefix() -> None:
    assert error_line("Error: cannot read\n the repository") == "Error: cannot read the repository"


def test_a_failed_report_prints_a_text_error(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_home: Path) -> None:
        raise OSError("cannot read home settings")

    monkeypatch.setattr(_settings, "settings_status", broken)
    assert run(["--home", str(tmp_path), "account", "list"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == "Error: cannot read home settings\n"


def write_session(home: Path, identifier: str, folder: Path, last_used: datetime, *, title: str | None = None) -> None:
    record = SessionStore(home).sessions_folder() / identifier / "session.json"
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
                "title": title,
            }
        ),
        encoding="utf-8",
    )
    conversation = SessionStore(home).create_conversation(identifier, "example", "writer-a", folder)
    conversation_record = record.parent / "conversations" / f"{conversation.id}.json"
    os.utime(conversation_record, (last_used.timestamp(), last_used.timestamp()))


def test_session_list_orders_by_last_use_and_keeps_conversation_ids_private(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "home"
    folder = home / "Projects" / "client" / "shop"
    last_used = datetime.now(UTC).replace(microsecond=123456) - timedelta(minutes=20, seconds=30)
    write_session(home, "a101", folder, last_used - timedelta(days=1))
    write_session(home, "a100", folder, last_used)
    store = SessionStore(home)
    earlier = store.create_conversation("a100", "example", "writer-b", folder, thread="private-conversation")
    record = store.sessions_folder() / "a100" / "conversations" / f"{earlier.id}.json"
    older = (last_used - timedelta(hours=1)).timestamp()
    os.utime(record, (older, older))
    words = ["--home", str(home), "session", "list"]
    assert run([*words, "--width", "40", "--no-color"]) == 0
    output = capsys.readouterr().out
    assert output.index("a100") < output.index("a101")
    assert "no work yet" in output
    assert "active 20 min ago" in output
    assert "writer-a" in output
    assert ["Folder", "shop"] in [line.split() for line in output.splitlines()]
    assert str(folder) not in output
    assert all(len(line) <= 40 for line in output.splitlines())
    assert "private-conversation" not in output
    assert run([*words, "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert "↳ writer-b" in output
    assert "private-conversation" not in json.dumps(answer)
    conversations = answer["data"][0].pop("conversations")
    assert [item["account"] for item in conversations] == ["writer-a", "writer-b"]
    assert answer["data"][0] == {
        "id": "a100",
        "guardian": "river",
        "guardian_name": "river",
        "title": None,
        "account": "writer-a",
        "folder": str(folder),
        "last_activity": last_used.isoformat().replace("+00:00", "Z"),
    }
    assert answer["data"][1]["id"] == "a101"


def test_twenty_sessions_fit_in_one_row_each_at_100_columns(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "home"
    folder = home / "Projects" / "client" / "shop-frontend"
    GuardianStore(home).create_guardian(Guardian("river", "River Ledger", ["Build the shop"]), "# River")
    titles = [
        "Payment page",
        "Review checkout changes",
        "Fix discount totals",
        "Update checkout for customers with saved payment details",
        "Inventory alerts",
    ]
    now = datetime.now(UTC)
    identifiers = [f"{index:04x}" for index in range(20)]
    for index, identifier in enumerate(identifiers):
        write_session(home, identifier, folder, now - timedelta(minutes=index), title=titles[index % len(titles)])
    words = ["--home", str(home), "session", "list"]
    assert run([*words, "--width", "100", "--no-color"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert all(len(line) <= 100 for line in lines)
    assert [line.split()[0] for line in lines[2:]] == identifiers
    assert all("River Ledger" in line and "shop-frontend" in line for line in lines[2:])
    assert "…" in lines[5]
    assert run([*words, "--width", "80", "--no-color"]) == 0
    assert titles[3] in capsys.readouterr().out
    assert run([*words, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"][3]["title"] == titles[3]


def test_session_list_reads_the_current_guardian_name_and_falls_back_to_id(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    profile = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Build the shop"]), "# River")
    write_session(tmp_path, "a100", tmp_path / "shop", datetime.now(UTC))
    GuardianStore(tmp_path).save_guardian(Guardian("river", "Harbor", ["Build the shop"]))
    words = ["--home", str(tmp_path), "session", "list"]
    assert run([*words, "--width", "100"]) == 0
    assert "Harbor" in capsys.readouterr().out
    assert run([*words, "--json"]) == 0
    row = json.loads(capsys.readouterr().out)["data"][0]
    assert row["guardian"] == "river"
    assert row["guardian_name"] == "Harbor"
    profile.unlink()
    assert run([*words, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"][0]["guardian_name"] == "river"
    profile.write_text("# River", encoding="utf-8")
    profile.with_name("guardian.json").write_text("{", encoding="utf-8")
    assert run([*words, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"][0]["guardian_name"] == "river"


def test_guardian_list_shows_newest_activity_and_keeps_broken_guardians(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home, folder = tmp_path / "home", tmp_path / "shop"
    duties = ["Build the shop, including checkout and the mobile payment options for several storefronts", "Review changes", "Write guides", "Improve checkout", "Test payments"]
    GuardianStore(home).create_guardian(Guardian("river", "River", duties), "# River")
    broken = GuardianStore(home).create_guardian(Guardian("stone", "Stone", ["Write guides"]), "# Stone")
    broken.with_name("guardian.json").write_text("{", encoding="utf-8")
    newest = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=2, seconds=10)
    write_session(home, "a100", folder, newest)
    write_session(home, "a101", folder, newest - timedelta(hours=3))
    root = ["--home", str(home), "guardian", "list"]
    assert run([*root, "--json"]) == 0
    guardians = json.loads(capsys.readouterr().out)["data"]
    assert guardians[0] == {"id": "river", "name": "River", "duties": duties, "last_activity": newest.isoformat().replace("+00:00", "Z"), "problem": None}
    assert guardians[1]["id"] == "stone"
    assert "stone/guardian.json is unreadable" in guardians[1]["problem"]["problem"]
    assert run([*root, "--width", "70"]) == 0
    output = capsys.readouterr().out
    shortened = output.splitlines()[2].split("• ", 1)[1].split("…", 1)[0]
    assert duties[0].startswith(shortened + " ")
    assert "• Review changes" in output.splitlines()[3]
    assert "• Write guides" in output.splitlines()[4]
    assert "+2 more" in output.splitlines()[5]
    assert "active 2 min ago" in output
    assert "Fix:" in output


def test_session_rename_saves_the_owners_title_without_touching_the_thread(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    now = datetime.now(UTC) - timedelta(minutes=3)
    write_session(tmp_path, "a100", tmp_path, now)
    store = SessionStore(tmp_path)
    identifier = store.read("a100").conversations[0].id
    store.save_conversation_thread("a100", identifier, "private-conversation")
    thread = store.sessions_folder() / "a100" / "conversations" / f"{identifier}.json"
    before = thread.read_bytes()
    root = ["--home", str(tmp_path), "session"]
    title = "Shop: fix [payment] €"
    assert run([*root, "rename", "A1", title]) == 0
    assert capsys.readouterr().out == "Renamed session a100.\n"
    session = SessionStore(tmp_path).read("a100")
    assert session.title == title
    assert session.title_by_owner is True
    assert session.last_activity == datetime.fromtimestamp(thread.stat().st_mtime, UTC)
    assert thread.read_bytes() == before
    assert run([*root, "list"]) == 0
    assert title in capsys.readouterr().out
    assert run([*root, "rename", "a100", title]) == 0
    assert capsys.readouterr().out == "skip: session title (already done)\n"


def test_session_list_warns_about_an_unreadable_record_beside_the_rows(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for identifier in ["a100", "a101"]:
        write_session(tmp_path, identifier, tmp_path, datetime.now(UTC))
    (SessionStore(tmp_path).sessions_folder() / "a100" / "session.json").write_text("{", encoding="utf-8")
    assert run(["--home", str(tmp_path), "session", "list", "--json"]) == 0
    output = capsys.readouterr()
    answer = json.loads(output.out)
    assert output.err == ""
    assert [row["id"] for row in answer["data"]] == ["a101"]
    assert answer["warnings"][0].startswith("session a100 record is unreadable")


@pytest.mark.parametrize("problem", ["record", "root", "link"])
def test_session_list_reports_unreadable_data_without_claiming_it_is_empty(tmp_path: Path, capsys: pytest.CaptureFixture[str], problem: str) -> None:
    root = SessionStore(tmp_path).sessions_folder()
    if problem == "root":
        root.parent.mkdir()
        root.write_text("{", encoding="utf-8")
    elif problem == "link":
        root.mkdir(parents=True)
        target = tmp_path / "linked-session"
        target.mkdir()
        make_link(root / "a100", target)
    else:
        write_session(tmp_path, "a100", tmp_path, datetime.now(UTC))
        (root / "a100" / "session.json").write_text("{", encoding="utf-8")
    assert run(["--home", str(tmp_path), "session", "list"]) == 0
    output = capsys.readouterr()
    assert output.out == ""
    assert "unreadable" in output.err


def test_session_rename_reports_an_unreadable_exact_match(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_session(tmp_path, "a100", tmp_path, datetime.now(UTC))
    record = SessionStore(tmp_path).sessions_folder() / "a100" / "session.json"
    record.write_text("{", encoding="utf-8")
    assert run(["--home", str(tmp_path), "session", "rename", "A100", "Payment page"]) == 1
    assert "session a100 is missing or unreadable" in capsys.readouterr().err
    assert record.read_text(encoding="utf-8") == "{"


@pytest.mark.parametrize("title", ["👩‍💻 pairing", "می‌خواهم", "x" * 60])
def test_session_rename_accepts_joiners_and_titles_up_to_60_characters(tmp_path: Path, title: str) -> None:
    write_session(tmp_path, "a100", tmp_path, datetime.now(UTC))
    assert run(["--home", str(tmp_path), "session", "rename", "a100", title]) == 0
    assert SessionStore(tmp_path).read("a100").title == title


def test_session_rename_explains_the_title_length_limit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_session(tmp_path, "a100", tmp_path, datetime.now(UTC))
    assert run(["--home", str(tmp_path), "session", "rename", "a100", "x" * 61]) == 1
    assert "at most 60 characters" in capsys.readouterr().err
    assert SessionStore(tmp_path).read("a100").title is None


@pytest.mark.parametrize(("name", "duty"), [("Ri\x9bver", "Build the shop"), ("River", "Build\x1b the shop")])
def test_guardian_list_json_reports_control_characters_as_a_record_problem(tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str, duty: str) -> None:
    profile = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Build the shop"]), "# River")
    profile.with_name("guardian.json").write_text(json.dumps({"name": name, "duties": [duty]}), encoding="utf-8")
    assert run(["--home", str(tmp_path), "guardian", "list", "--json"]) == 0
    output = capsys.readouterr().out
    assert "\x9b" not in output
    row = json.loads(output)["data"][0]
    assert row["id"] == "river"
    assert row["name"] is None
    assert row["duties"] == []
    assert "control characters" in row["problem"]["problem"]


@pytest.mark.parametrize("title", ["\x1b[31mred", "\x9b31mred", "two\nlines", "two\u2028lines", "tab\there", "  "])
def test_session_rename_refuses_titles_that_are_not_plain_single_lines(tmp_path: Path, capsys: pytest.CaptureFixture[str], title: str) -> None:
    write_session(tmp_path, "a100", tmp_path, datetime.now(UTC))
    path = SessionStore(tmp_path).sessions_folder() / "a100" / "session.json"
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
