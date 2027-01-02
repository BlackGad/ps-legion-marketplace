import json
import runpy
import subprocess
import sys
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from unittest.mock import Mock

import pytest
from legion.console import Renderer
from legion.reports._limits_view import browser_limits, limits_view, remaining_capacity_cell
from legion.services.limits import AccountLimits
from legion.services.limits._models import LimitRow
from legion.core._plugin import tool_file
from legion.core._skill_limits import load_limits, read_notice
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


def test_saved_output_notice(tmp_path: Path) -> None:
    output = tmp_path / "stdout"
    output.write_text(
        "\n".join(
            json.dumps(event)
            for event in (
                {"event": "init", "init": {"permission_mode": "proceed-in-sandbox"}},
                {
                    "event": "step_update",
                    "step_update": {
                        "state": "ERROR",
                        "step_type": "tool",
                        "tool_name": "run_command",
                        "tool_info": {"error": {"message": "permission check failed: private details"}},
                    },
                },
                {"event": "result", "result": {"denied_actions": [{"action": "write_file"}]}},
            )
        ),
        encoding="utf-8",
    )
    assert read_notice("agy", output) == ("Your organisation's Antigravity rules limited this task. Not allowed in this task: run a command, write a file.")


@pytest.mark.parametrize(
    ("events", "notice"),
    [
        (b'{"event":"result","result":{"status":"SUCCESS"}}\n', None),
        (b'{"event":"result","result":{"denied_actions":[{"action":"unknown"}]}}\n', "Not allowed in this task: perform an action."),
        (
            b'part of a dropped line\n{"event":\xff\n{"event":"result","result":{"denied_actions":[{"action":"write_file"}]}}\n{"event":',
            "Not allowed in this task: write a file.",
        ),
    ],
)
def test_saved_output_notice_variants(tmp_path: Path, events: bytes, notice: str | None) -> None:
    output = tmp_path / "stdout"
    output.write_bytes(events)
    assert read_notice("agy", output) == notice


@pytest.mark.parametrize(
    ("status_code", "identity"),
    [
        ('print("Signed in as MEMBER@example.invalid.")', ["member@example.invalid"]),
        ('print("x" * 8192)', None),
        ('import sys; print("x" * 8192, file=sys.stderr)', None),
    ],
)
def test_usage_survives_unusable_status(status_code: str, identity: list[str] | None) -> None:
    script = str(tool_file("agy", "limits.py"))
    fixture = REPO / "tests/fixtures/limits/agy-usage.json"
    usage = [sys.executable, "-c", f"from pathlib import Path; print(Path({str(fixture)!r}).read_text(encoding='utf-8'))"]
    status = [sys.executable, "-c", status_code]
    result = subprocess.run(
        [sys.executable, "-I", script, "4096", json.dumps(usage), json.dumps(status)],
        capture_output=True,
        check=True,
        timeout=120,
    )
    reading = load_limits("agy").read_pipe(Mock(receive=lambda: json.loads(result.stdout)))
    assert reading.rows
    assert reading.identity == identity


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
    assert json.loads(args[args.index("--settings") + 1]) == {
        "useG1Credits": False,
        "permissions": {"allow": ["read_file(/skills/member)", "read_file(/skills/tool)"]},
    }
    assert plan["fallback"] == "report"
    monkeypatch.setattr("sys.stdin", StringIO(json.dumps(request | {"resume": "previous"})))
    runpy.run_path(script, run_name="__main__")
    resumed = json.loads(capsys.readouterr().out)
    assert resumed["session"] == "previous"
    assert resumed["args"][resumed["args"].index("--conversation") + 1] == "previous"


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


@pytest.mark.parametrize("quote", ["'", '"'])
def test_quoted_permission_paths(quote: str) -> None:
    member = runpy.run_path(str(tool_file("agy", "member.py")))
    run = Path("/run")
    request = {"run": str(run), "member_skills": [f"/users/O{quote}Neil/skill", "/skills/other"], "model": None, "resume": None, "writable": []}
    args = member["start"](request, member["MemberOptions"]())["args"]
    settings = json.loads(args[args.index("--settings") + 1])
    assert settings["permissions"]["allow"] == ["read_file(/skills/other)"]
    with pytest.raises(SystemExit, match="Use folders without quotes"):
        member["start"](request, member["MemberOptions"](mode="Limited"))
    with pytest.raises(SystemExit, match="Use folders without quotes"):
        member["start"](request | {"member_skills": [], "run": f"/users/O{quote}Neil/run"}, member["MemberOptions"](mode="Limited"))


def quota_table(gemini: dict, third_party: dict) -> tuple[str, str]:
    groups = [{"name": "Gemini Models", **gemini}, {"name": "Third-Party Models", **third_party}]
    reply = {"status": "SUCCESS", "command": {"data": {"groups": groups}}}
    rows = load_limits("agy").read_pipe(Mock(receive=lambda: reply)).rows
    report = AccountLimits(account="agy-a", tool="agy", running=0, state="current", rows=rows)
    output = StringIO()
    renderer = Renderer(width=110)
    renderer.write(limits_view([report]), output)
    return output.getvalue(), renderer.inline([remaining_capacity_cell(report)])


GEMINI = {"buckets": [{"window": "5h", "remaining_fraction": 0.97}, {"window": "weekly", "remaining_fraction": 1}]}


@pytest.mark.parametrize("group", [{}, {"buckets": None}, {"buckets": []}, {"buckets": [{"window": "daily"}]}, {"buckets": [{"window": "weekly"}]}])
def test_unknown_group(group: dict) -> None:
    table, capacity = quota_table(group, {"buckets": [{"window": "5h", "remaining_fraction": 1}]})
    assert any("Gemini Models" in line and "unknown" in line for line in table.splitlines())
    assert any("Third-Party Models" in line and "100%" in line for line in table.splitlines())
    assert capacity == "not known"


def test_week_without_a_fraction() -> None:
    gemini = {"buckets": [{"window": "5h", "remaining_fraction": 0.97}, {"window": "weekly"}]}
    table, capacity = quota_table(gemini, {"buckets": []})
    assert "97%" in table
    assert "unknown" in table
    assert capacity == "not known"


def test_third_party_outside_plan() -> None:
    table, capacity = quota_table(GEMINI, {"buckets": []})
    assert "Gemini Models" not in table
    assert "Third-Party Models" not in table
    assert "97%" in table
    assert capacity == "97% left"


def test_spent_group() -> None:
    table, capacity = quota_table(GEMINI, {"buckets": [{"window": "5h", "remaining_fraction": 0}]})
    assert any("Gemini Models" in line and "97%" in line for line in table.splitlines())
    assert any("Third-Party Models" in line and " 0%" in line for line in table.splitlines())
    assert capacity.startswith("0%")


def test_dashboard_names_the_window_first() -> None:
    rows = [LimitRow(limit_id=group, window="5h", used="10%") for group in ("Gemini Models", "Third-Party Models")]
    report = AccountLimits(account="agy-a", tool="agy", running=0, state="current", rows=rows)
    [box] = browser_limits([report], datetime.now(UTC), grouped=True)
    assert [line.label for line in box.windows] == ["5 hours · Gemini Models", "5 hours · Third-Party Models"]
