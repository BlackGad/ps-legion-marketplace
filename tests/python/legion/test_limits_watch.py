import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from legion.core._lease_record import lease_path
from legion.hook import _hook, _limits_watch
from legion.hook._limits_watch import watch_limits

NOW = datetime(2026, 12, 1, 12, 0).astimezone().timestamp()


def stamp(delta: timedelta) -> str:
    return (datetime.fromtimestamp(NOW, UTC).astimezone() + delta).strftime("%Y-%m-%d %H:%M")


class Overseer:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.home = tmp_path / "home"
        self.repo = tmp_path / "repo"
        self.pings: list[list[str]] = []
        (self.home / ".legion" / "configuration").mkdir(parents=True)
        (self.home / ".legion" / "temp" / "limits").mkdir(parents=True)
        self.repo.joinpath(".legion", "temp").mkdir(parents=True)
        self.repo.joinpath(".git").mkdir()  # The repository root the hook finds.
        self.settings([{"id": "claude-a", "tool": "claude", "configDir": "x"}])
        self.lease("claude", "claude-a")
        monkeypatch.setattr(_limits_watch.shutil, "which", lambda _name: "legion")

    def settings(self, agents: list[dict[str, object]]) -> None:
        (self.home / ".legion" / "configuration" / "personalisation.json").write_text(json.dumps({"agents": agents}), encoding="utf-8")

    def lease(self, tool: str, account: str) -> None:
        lease_path(self.repo).write_text(json.dumps({"tool": tool, "account": account, "launchId": "l1"}), encoding="utf-8")

    def reading(self, *rows: tuple[str, str, timedelta], age: timedelta = timedelta(minutes=5)) -> None:
        data = {"observed_at": NOW - age.total_seconds(), "rows": [{"window": w, "used": u, "resets": stamp(r), "status": "allowed"} for w, u, r in rows]}
        (self.home / ".legion" / "temp" / "limits" / "claude-a.json").write_text(json.dumps(data), encoding="utf-8")

    def watch(self, at: timedelta = timedelta(0), environment: dict[str, str] | None = None) -> str:
        return watch_limits(self.repo, self.home, environment or {}, NOW + at.total_seconds(), self.pings.append)


@pytest.fixture
def overseer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Overseer:
    return Overseer(tmp_path, monkeypatch)


def test_under_twenty_percent_left_warns_once_with_the_reset_time(overseer: Overseer) -> None:
    overseer.reading(("five_hour", "81%", timedelta(hours=2)))
    warning = overseer.watch()
    assert "19% left in its five_hour window" in warning
    assert f"resets {stamp(timedelta(hours=2))}" in warning
    assert overseer.watch() == ""
    # A new window (new reset time) warns again.
    overseer.reading(("five_hour", "95%", timedelta(hours=7)))
    assert "5% left" in overseer.watch()


def test_exactly_twenty_percent_left_is_fine(overseer: Overseer) -> None:
    # A window of unknown length has no pace to project, so only the percentage counts.
    overseer.reading(("monthly", "80%", timedelta(hours=2)))
    assert overseer.watch() == ""
    overseer.reading(("monthly", "81%", timedelta(hours=2)))
    assert "19% left" in overseer.watch()


def test_pace_that_empties_the_window_within_an_hour_warns(overseer: Overseer) -> None:
    # 50% used after 4 of 5 hours resets in 1 h: 50% left lasts 4 h at that pace, so it is fine.
    overseer.reading(("five_hour", "50%", timedelta(hours=1)))
    assert overseer.watch() == ""
    # 60% used after 1 of 5 hours: 40% left is gone in 40 min, before the reset in 4 h.
    overseer.reading(("five_hour", "60%", timedelta(hours=4)))
    assert "40% left" in overseer.watch()


def test_pace_that_reaches_the_reset_first_does_not_warn(overseer: Overseer) -> None:
    # 75% used after 4.5 of 5 hours: empty in 1.5 h at that pace, reset in 30 min.
    overseer.reading(("five_hour", "75%", timedelta(minutes=30)))
    assert overseer.watch() == ""


def test_reading_older_than_an_hour_is_not_used_and_triggers_one_ping(overseer: Overseer) -> None:
    overseer.reading(("five_hour", "95%", timedelta(hours=2)), age=timedelta(hours=1, seconds=1))
    assert overseer.watch() == ""
    assert overseer.pings == [["legion", "limits", "--id", "claude-a", "--ping"]]
    assert overseer.watch(timedelta(minutes=59)) == ""
    assert len(overseer.pings) == 1
    assert overseer.watch(timedelta(hours=1, seconds=1)) == ""
    assert len(overseer.pings) == 2


def test_reading_of_exactly_an_hour_is_still_used(overseer: Overseer) -> None:
    overseer.reading(("five_hour", "95%", timedelta(hours=2)), age=timedelta(hours=1))
    assert "5% left" in overseer.watch()
    assert overseer.pings == []


def test_missing_reading_pings_and_a_passed_reset_is_ignored(overseer: Overseer) -> None:
    assert overseer.watch() == ""
    assert len(overseer.pings) == 1
    overseer.reading(("five_hour", "95%", -timedelta(minutes=1)))
    assert overseer.watch() == ""


def test_ping_carries_the_configured_home(overseer: Overseer) -> None:
    assert overseer.watch(environment={"LEGION_HOME": "/h"}) == ""
    assert overseer.pings == [["legion", "--home", "/h", "limits", "--id", "claude-a", "--ping"]]


@pytest.mark.parametrize("case", ["member", "codex lease", "no lease", "provider account", "unknown account"])
def test_only_the_overseers_own_claude_subscription_is_watched(overseer: Overseer, case: str) -> None:
    overseer.reading(("five_hour", "95%", timedelta(hours=2)))
    environment = {}
    if case == "member":
        environment = {"LEGION_ROLE": "member"}
    elif case == "codex lease":
        overseer.lease("codex", "claude-a")
    elif case == "no lease":
        lease_path(overseer.repo).unlink()
    elif case == "provider account":
        overseer.settings([{"id": "claude-a", "tool": "claude", "configDir": "x", "provider": {"default": "m"}}])
    else:
        overseer.lease("claude", "claude-z")
    assert overseer.watch(environment=environment) == ""
    assert overseer.pings == []


def test_the_hook_prints_the_warning_as_tool_call_context(overseer: Overseer, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    overseer.reading(("monthly", "95%", timedelta(hours=2)))
    monkeypatch.setattr(_hook.time, "time", lambda: NOW)
    monkeypatch.setattr(_hook.sys, "stdin", None)
    monkeypatch.setattr(_hook.Path, "cwd", lambda: overseer.repo)
    monkeypatch.setenv("LEGION_HOME", str(overseer.home))
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    assert _hook.main(["--limits-watch"]) == 0
    output = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert output["hookEventName"] == "PostToolUse"
    assert "5% left" in output["additionalContext"]
    assert _hook.main(["--limits-watch"]) == 0
    assert capsys.readouterr().out == ""
