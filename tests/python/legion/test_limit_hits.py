import json
import time
from pathlib import Path
from datetime import (
    UTC,
    datetime,
    timedelta,
    tzinfo,
)

import pytest
from container_fakes import Containers
from test_contained import CONTAINED_WAIT, configure_guest
from test_contained import containers as containers_fixture
from test_dispatch import DispatchBench, git
from test_dispatch import dispatch as dispatch_fixture

from legion.core._settings_models import Agent
from legion.services.dispatch._admit import selected_account
from legion.services.limits import active_block, save_reading, snapshot
from legion.services.limits._models import LimitRow

dispatch = dispatch_fixture
containers = containers_fixture

CODEX_HIT = "ERROR: You've hit your usage limit. Upgrade to Pro, or try again at 8:52 PM.\n"
COPILOT_HIT = "Error: You have exceeded your monthly quota.\n"


def account_of(home: Path, id: str) -> Agent:
    agent = selected_account(home, id)
    assert agent is not None
    return agent


def next_clock(zone: tzinfo | None) -> datetime:
    now = datetime.now(zone)
    clock = now.replace(hour=20, minute=52, second=0, microsecond=0)
    return clock if clock > now else clock + timedelta(days=1)


def pending_line(bench: DispatchBench, id: str) -> str:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        result = bench.wait(id, "1")
        if "limit reached on" in result.stdout:
            assert result.stdout.startswith("pending: " + id) or result.stdout.startswith("overdue: " + id)
            return next(line for line in result.stdout.splitlines() if line.startswith("limit reached on"))
        time.sleep(0.1)
    pytest.fail("wait never showed the limit hit")


def test_codex_hit_is_confirmed_at_exit_and_survives_the_old_reading(dispatch: DispatchBench) -> None:
    account = account_of(dispatch.home, "codex-a")
    assert save_reading(dispatch.home, account, [LimitRow(window="5h", used="50%")], time.time() - 8 * 3600)
    (dispatch.temp / "emit-err").write_text(CODEX_HIT, encoding="utf-8")
    dispatch.start("first", tool="codex")
    result = dispatch.wait("first")
    reset = next_clock(None).astimezone(UTC)
    line = f"limit reached on codex-a, resets {reset.isoformat(sep=' ')}"
    assert active_block(dispatch.home, account) == reset
    shown = snapshot(dispatch.home, account)
    assert shown.reset_at == reset
    # A late completion carrying the old reading cannot take the block away.
    save_reading(dispatch.home, account, [LimitRow(window="5h", used="50%")], time.time() - 8 * 3600)
    assert active_block(dispatch.home, account) == reset
    assert result.returncode == 1
    assert f"failed: first exit 0 after 0 min: {line}" in result.stdout


def test_copilot_terminal_quota_diagnostic_fails_the_run_without_a_reset(dispatch: DispatchBench) -> None:
    (dispatch.temp / "emit-err").write_text(COPILOT_HIT, encoding="utf-8")
    (dispatch.temp / "fail").touch()
    dispatch.start("first", tool="copilot")
    result = dispatch.wait("first")
    assert result.returncode == 1
    assert "limit reached on copilot-a, resets unknown" in result.stdout
    account = account_of(dispatch.home, "copilot-a")
    assert active_block(dispatch.home, account) is None
    assert snapshot(dispatch.home, account).rows[0].status == "limit reached, resets unknown"


def test_claude_rejected_window_is_recorded_but_does_not_end_the_work(dispatch: DispatchBench) -> None:
    reset = int(time.time()) + 3600
    event = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": reset, "rateLimitType": "five_hour"}}
    (dispatch.temp / "emit-out").write_text(json.dumps(event) + "\n", encoding="utf-8")
    (dispatch.temp / "hold").touch()
    dispatch.start("first", tool="claude")
    line = pending_line(dispatch, "first")
    assert line == f"limit reached on claude-a, resets {datetime.fromtimestamp(reset, UTC).isoformat(sep=' ')}"
    (dispatch.temp / "hold").unlink()
    result = dispatch.wait("first")
    assert result.returncode == 0
    assert result.stdout.startswith("done: first")
    assert line in result.stdout


def test_codex_hit_with_a_stated_date_blocks_until_that_date(dispatch: DispatchBench) -> None:
    (dispatch.temp / "emit-err").write_text("ERROR: You've hit your usage limit. Try again at Dec 25th, 2099 8:52 PM.\n", encoding="utf-8")
    dispatch.start("first", tool="codex")
    dispatch.wait("first")
    reset = datetime(2099, 12, 25, 20, 52).astimezone(UTC)
    assert active_block(dispatch.home, account_of(dispatch.home, "codex-a")) == reset


@pytest.mark.parametrize("stated", ["Feb 31st, 2099", "Foo 3rd, 2099"])
def test_codex_hit_with_an_invalid_stated_date_has_an_unknown_reset(dispatch: DispatchBench, stated: str) -> None:
    (dispatch.temp / "emit-err").write_text(f"ERROR: You've hit your usage limit. Try again at {stated} 8:52 PM.\n", encoding="utf-8")
    dispatch.start("first", tool="codex")
    result = dispatch.wait("first")
    assert "limit reached on codex-a, resets unknown" in result.stdout
    assert active_block(dispatch.home, account_of(dispatch.home, "codex-a")) is None


@pytest.mark.parametrize(
    ("tool", "stream", "text"),
    [
        ("codex", "emit-out", CODEX_HIT),
        ("copilot", "emit-out", COPILOT_HIT),
        ("codex", "emit-err", CODEX_HIT + "the member went on working\n"),
        ("codex", "emit-err", "ERROR: request failed with 429 Too Many Requests\n"),
        ("claude", "emit-out", json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning", "resetsAt": 4102444800}}) + "\n"),
        ("claude", "emit-out", json.dumps({"type": "assistant", "message": "Claude AI usage limit reached|4102444800"}) + "\n"),
    ],
)
def test_quotes_warnings_and_generic_errors_are_not_hits(dispatch: DispatchBench, tool: str, stream: str, text: str) -> None:
    (dispatch.temp / stream).write_text(text, encoding="utf-8")
    dispatch.start("first", tool=tool)
    result = dispatch.wait("first")
    assert result.returncode == 0
    assert "limit reached" not in result.stdout
    assert active_block(dispatch.home, account_of(dispatch.home, f"{tool}-a")) is None


def test_contained_guest_hit_is_read_in_the_guest_zone_and_blocks_the_import(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch, tool="codex")
    (containers.state / "emit-err").write_text(CODEX_HIT, encoding="utf-8")
    dispatch.start("boxed", account=agent.id)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    reset = next_clock(UTC)
    line = f"limit reached on {agent.id}, resets {reset.isoformat(sep=' ')}"
    assert active_block(dispatch.home, account_of(dispatch.home, agent.id)) == reset
    assert result.returncode == 1, result.stdout
    assert line in result.stdout
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
    assert not list(containers.state.glob("*.container"))


def test_claude_error_result_with_a_quota_rejection_fails_a_zero_exit(dispatch: DispatchBench) -> None:
    reset = int(time.time()) + 3600
    result = {"type": "result", "is_error": True, "result": f"Claude AI usage limit reached|{reset}"}
    (dispatch.temp / "emit-out").write_text(json.dumps(result) + "\n", encoding="utf-8")
    dispatch.start("first", tool="claude")
    finished = dispatch.wait("first")
    assert finished.returncode == 1
    assert f"limit reached on claude-a, resets {datetime.fromtimestamp(reset, UTC).isoformat(sep=' ')}" in finished.stdout
