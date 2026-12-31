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


def test_limited_permissions() -> None:
    member = runpy.run_path(str(tool_file("agy", "member.py")))
    run = Path("/run")
    writes = [str(run / name) for name in ("repo", "out", "tmp")]
    request = {"run": str(run), "member_skills": ["/skills"], "model": None, "resume": None, "readable": ["/python"], "writable": [*writes, f"{run}-cache"]}
    plan = member["start"](request, member["MemberOptions"](mode="Limited"))
    assert plan["limited"]
    args = plan["args"]
    settings = json.loads(args[args.index("--settings") + 1])
    assert settings["agentMode"] == ""
    rules = settings["permissions"]
    assert set(rules["allow"]) == {f"read_file({run})", "read_file(/skills)", *(f"write_file({path})" for path in writes)}
    assert "--add-dir" not in args
