import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import anyio
import pytest
from cli_runner import run
from dispatch_fakes import reserve
from lease_fakes import register_launch, write_lease
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent

from legion.core._home import settings_path
from legion.core._run import RunResult
from legion.mcp.server import build
from legion.services import limits
from legion.services.dispatch import _journal
from legion.services.limits.limit_probes import LimitRow, Measurement


@pytest.fixture
def overseer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    repo, home = tmp_path / "repo", tmp_path / "home"
    settings = settings_path(home)
    settings.parent.mkdir(parents=True)
    settings.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "agents": [
                    {"id": "codex-a", "tool": "codex", "configDir": "~/codex-a", "command": sys.executable},
                    {"id": "claude-a", "tool": "claude", "configDir": "~/claude-a", "command": sys.executable},
                    {"id": "claude-guest", "tool": "claude", "configDir": "~/claude-guest", "worker": "container"},
                ],
                "channels": [],
            }
        ),
        encoding="utf-8",
    )
    launch = register_launch(home, "codex", "codex-a", repo=repo)
    write_lease(repo, account="codex-a", launchId=launch, session="holder-thread")
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
    monkeypatch.setenv("CODEX_THREAD_ID", "holder-thread")
    monkeypatch.setenv("LEGION_HOME", str(home))
    monkeypatch.setattr("legion.services.repository._repository.run_command", lambda *_args: RunResult(exit_code=0, output=str(repo), error="", timed_out=False))
    return repo, home


def test_takeover_limits_refresh_at_five_minutes(overseer: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, _ = overseer
    observed = datetime(2026, 12, 12, tzinfo=UTC).timestamp()
    now = observed
    probes: list[str] = []

    def probe(tool: str, *_args: object) -> Measurement:
        probes.append(tool)
        return Measurement([LimitRow(window="weekly", used="15%" if now == observed else "85%")], now, {})

    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(limits, "probe", probe)
    command = ["takeover-brief", "--json", "--repo", str(repo)]
    assert run(command) == 0
    first = json.loads(capsys.readouterr().out)["limits"]
    assert len(first) == 2
    assert first[0].startswith("codex-a: weekly 85% left")
    assert first[1].startswith("claude-a: weekly 85% left")
    assert probes == ["codex", "claude"]

    now = observed + 299.999
    assert run(command) == 0
    assert json.loads(capsys.readouterr().out)["limits"] == first
    assert probes == ["codex", "claude"]

    now = observed + 300
    assert run(command) == 0
    refreshed = json.loads(capsys.readouterr().out)["limits"]
    assert refreshed[0].startswith("codex-a: weekly 15% left")
    assert refreshed[1].startswith("claude-a: weekly 15% left")
    assert probes == ["codex", "claude", "codex", "claude"]


def test_close_limits_are_shared_with_the_takeover_brief(overseer: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = overseer
    now = datetime(2026, 12, 12, tzinfo=UTC)
    assert reserve(home, "finished", repo=repo)
    assert _journal.claim(home, "finished", 1, 1)
    assert _journal.finish(home, "finished", 1, "done", exit_code=0)
    probes: list[str] = []

    def probe(tool: str, *_args: object) -> Measurement:
        probes.append(tool)
        if tool == "codex":
            return Measurement([], now.timestamp(), {}, unlimited=True)
        rows = [
            LimitRow(window="low-window", used="71%", reset_at=now + timedelta(hours=1)),
            LimitRow(window="at-low-threshold", used="70%"),
            LimitRow(window="expiring-window", used="49%", reset_at=now + timedelta(hours=24)),
            LimitRow(window="at-unused-threshold", used="50%", reset_at=now + timedelta(hours=1)),
            LimitRow(window="later-window", used="20%", reset_at=now + timedelta(hours=24, seconds=1)),
            LimitRow(window="past-window", used="20%", reset_at=now - timedelta(seconds=1)),
        ]
        return Measurement(rows, now.timestamp(), {})

    monkeypatch.setattr(time, "time", now.timestamp)
    monkeypatch.setattr(limits, "probe", probe)
    assert run(["dispatch-close", "finished"]) == 0
    closed, row = capsys.readouterr().out.splitlines()
    assert closed == "closed: dispatch finished"
    assert "low-window 29% left (resets 2026-12-12 01:00:00+00:00, low)" in row
    assert "at-low-threshold 30% left |" in row
    assert "expiring-window 51% left (resets 2026-12-13 00:00:00+00:00, expiring unused)" in row
    assert row.count(", low)") == row.count("expiring unused") == 1
    assert probes == ["claude"]

    async def check() -> None:
        async with create_connected_server_and_client_session(build(home)) as session:
            meta = {"threadId": "holder-thread"}
            result = await session.call_tool("dispatch_close", {"id": "finished"}, meta=meta)
            assert not result.isError
            assert result.content == [TextContent(type="text", text=f"skip: dispatch finished (already closed)\n{row}")]
            brief = await session.call_tool("takeover_brief", {"repo": str(repo)}, meta=meta)
            assert not brief.isError
            assert brief.structuredContent is not None
            assert brief.structuredContent["limits"] == ["codex-a: unlimited", row]

    anyio.run(check)
    assert probes == ["claude", "codex"]
