import json
import runpy
from io import StringIO
from pathlib import Path
from unittest.mock import Mock

import pytest
from legion.core._plugin import tool_file
from legion.core._skill_limits import load_limits
from conftest import REPO


def test_group_windows() -> None:
    reply = json.loads((REPO / "tests/fixtures/limits/agy-usage.json").read_bytes())
    reply["command"]["data"]["groups"].insert(0, {"name": "Other"})
    rows = load_limits("agy").read_pipe(Mock(receive=lambda: reply)).rows
    assert [(row.limit_id, row.window, row.left) for row in rows] == [
        ("Gemini Models", "weekly", "96%"),
        ("Gemini Models", "5h", "97%"),
        ("Third-Party Models", "weekly", "100%"),
        ("Third-Party Models", "5h", "100%"),
    ]
    assert rows[0].reset_at is not None
    assert rows[-1].reset_at is None


def test_full_access_and_resume(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    script = str(tool_file("agy", "member.py"))
    request = {"call": "start", "run": "/run", "member_skills": ["/skills/member", "/skills/tool"], "model": None, "options": {}, "resume": None}
    monkeypatch.setattr("sys.stdin", StringIO(json.dumps(request)))
    runpy.run_path(script, run_name="__main__")
    plan = json.loads(capsys.readouterr().out)
    args = plan["args"]
    assert "--dangerously-skip-permissions" in args
    assert args[args.index("--add-dir") + 1] == str(Path("/run"))
    assert "--model" not in args
    assert json.loads(args[args.index("--settings") + 1]) == {"useG1Credits": False}
    assert plan["fallback"] == "report"
    monkeypatch.setattr("sys.stdin", StringIO(json.dumps(request | {"resume": "previous"})))
    with pytest.raises(SystemExit, match="resume"):
        runpy.run_path(script, run_name="__main__")


@pytest.mark.parametrize(
    ("platform", "folder", "denied"),
    [
        ("darwin", "runs/task", ["write_file(/tmp)", "write_file(/private/tmp)"]),
        ("linux", "tmp/task", ["write_file(/private/tmp)"]),
        ("darwin", "private/tmp/task", ["write_file(/tmp)"]),
        ("win32", "runs/task", []),
    ],
)
def test_limited_permissions(monkeypatch: pytest.MonkeyPatch, platform: str, folder: str, denied: list[str]) -> None:
    member = runpy.run_path(str(tool_file("agy", "member.py")))
    run = Path("/") / folder
    writes = [str(run / name) for name in ("repo", "out", "tmp")]
    request = {"run": str(run), "member_skills": ["/skills"], "model": None, "resume": None, "readable": ["/python"], "writable": [*writes, f"{run}-cache"]}
    with monkeypatch.context() as patch:
        patch.setattr("sys.platform", platform)
        args = member["start"](request, member["MemberOptions"](mode="Limited"))["args"]
    rules = json.loads(args[args.index("--settings") + 1])["permissions"]
    assert set(rules["deny"]) == {"command(*)", "mcp(*)", "read_url(*)", "execute_url(*)", *denied}
    assert set(rules["allow"]) == {f"read_file({run})", "read_file(/skills)", *(f"write_file({path})" for path in writes)}
    assert "--add-dir" not in args
    assert "repo, out and tmp" in args[1]
    assert "without a report" in args[1]
