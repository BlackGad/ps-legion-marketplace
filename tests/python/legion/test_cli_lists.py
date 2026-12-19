import json
from pathlib import Path

import pytest
from cli_runner import run

from legion.core._output import error_line
from legion.services import status as status_service
from legion.services.status import status

pytest_plugins = ["status_parity"]


def add_guardian(home: Path, guardian: str = "keeper") -> None:
    profile = home / ".legion/guardians" / guardian / "profile.md"
    profile.parent.mkdir(parents=True)
    profile.write_text("# Keeper\n", encoding="utf-8")


def test_account_list_prints_one_aligned_row_per_account(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    assert run(["--home", str(home), "account", "list"]) == 0
    output = capsys.readouterr()
    lines = output.out.splitlines()
    assert lines[0] == "accounts"
    assert [line.split()[0] for line in lines[1:4]] == ["claude-a", "codex-a", "copilot-box"]
    assert lines[1].startswith("  claude-a     claude   local      legion ")
    assert lines[3].startswith("  copilot-box  copilot  container  ")
    assert len({line.index("local") for line in lines[1:3]}) == 1


def test_account_list_json_uses_the_status_row_shape(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    expected = status(repo, home).model_dump(mode="json")["accounts"]
    assert run(["--home", str(home), "account", "list", "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["data"] == expected
    assert answer["ok"] is True


def test_channel_list_prints_kind_guardian_and_supported_tools(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    _, home = parity_home
    add_guardian(home)
    assert run(["--home", str(home), "channel", "list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "channels"
    assert lines[1].split()[:3] == ["main", "telegram", "keeper"]
    assert "supports:" in lines[1]
    assert len(lines) == 2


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
        (["account", "list"], "No accounts yet. Add one: legion account add <tool>"),
        (["channel", "list"], "No channels yet. Add one (the Guardian must exist first): legion channel add --id <id> --kind <kind> --target <chat> --guardian <guardian>"),
    ],
)
def test_empty_list_is_a_plain_line_with_exit_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, words: list[str], line: str) -> None:
    monkeypatch.chdir(tmp_path)
    assert run(["--home", str(tmp_path / "home"), *words]) == 0
    output = capsys.readouterr()
    assert output.out == line + "\n"
    assert output.err == ""


@pytest.mark.parametrize("words", [["account", "list"], ["channel", "list"]])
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


@pytest.mark.parametrize("words", [["account", "list"], ["channel", "list"]])
def test_json_with_a_wrong_home_answers_in_json(tmp_path: Path, capsys: pytest.CaptureFixture[str], words: list[str]) -> None:
    data = tmp_path / "owner" / ".legion"
    (data / "configuration").mkdir(parents=True)
    assert run(["--home", str(data), *words, "--json"]) == 1
    answer = json.loads(capsys.readouterr().out)
    assert answer["ok"] is False
    assert answer["error"]["code"] == "failed"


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
