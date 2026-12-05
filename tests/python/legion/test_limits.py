import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, suppress
from datetime import (
    UTC,
    datetime,
    timedelta,
    timezone,
)
from pathlib import Path
from typing import (
    Any,
    Optional,
)

import psutil
import pytest
from cli_runner import run
from conftest import REPO, Fence
from launcher_fakes import LIMITS_FAKE_CLI, write_executable

from legion.core._home import create_guardian, home_path
from legion.core._process import process_started_at
from legion.core._run import RunResult
from legion.core._settings_models import Agent
from legion.services.channels import _overseer
from legion.services.limits.limit_probes import (
    LimitsError,
    LimitRow,
    account_rows,
    claude,
    codex,
)
from legion.services.limits import (
    active_block,
    limits,
    record_hit,
    save_reading,
    snapshot,
)
from legion.services.limits.limit_probes._ping import format_used_percent

FIXTURES = REPO / "tests" / "fixtures" / "limits"
ACCESS_VALUE = "fake-access-value"
SESSION_ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
TOKEN_ARGUMENTS = ["account", "get-access-token", "--resource", "https://cognitiveservices.azure.com", "-o", "json"]
CONFIG_ENVIRONMENT = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "copilot": "COPILOT_HOME"}
FOUNDRY = {"kind": "foundry", "endpoint": "https://my-resource.cognitiveservices.azure.com", "default": "model-a", "deployments": [{"name": "model-a"}]}


def reset_time(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, UTC).astimezone().strftime("%Y-%m-%d %H:%M")


class Bench:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.home = root / "home"
        self.path = root / "bin"
        self.logs = root / "logs"
        self.azure = root / "azure"
        for folder in (self.home, self.path, self.logs, self.azure):
            folder.mkdir(parents=True)
        for name in [name for name in os.environ if name.startswith("LEGION_FAKE_")]:
            monkeypatch.delenv(name)
        # Only the fakes can be found: the real PATH is gone.
        monkeypatch.setenv("PATH", str(self.path))
        monkeypatch.setenv("LEGION_FAKE_LOG", str(self.logs))
        monkeypatch.setenv("LEGION_FAKE_HOME", str(self.home))
        monkeypatch.setenv("AZURE_CONFIG_DIR", str(self.azure))
        # The stock CLIs; legion's account launch sets each account's config folder itself.
        for name in ("git", "az", *CONFIG_ENVIRONMENT):
            write_executable(self.path, name, {})

    def config(self, account: str) -> Path:
        return self.home / ".legion" / "agents" / account

    def fake(self, **settings: str) -> None:
        for name, value in settings.items():
            self.monkeypatch.setenv(f"LEGION_FAKE_{name}", value)

    def calls(self, name: str) -> list[dict[str, Any]]:
        log = self.logs / f"{name}.jsonl"
        if not log.is_file():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def rows(self, account: str, tool: str, timeout: int = 60, **fields: Any) -> list[LimitRow]:
        agent = Agent.model_validate({"id": account, "tool": tool, "configDir": f"~/.legion/agents/{account}", **fields})
        return account_rows(agent, self.home, timeout)


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    return Bench(tmp_path, monkeypatch)


@pytest.mark.parametrize("selection", [[], [""], [" "], ["nobody"], ["claude-a", "nobody"], ["claude-a", ""]])
def test_limits_prevalidates_whole_selection_without_probes(bench: Bench, selection: list[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    expected = "name at least one account" if not selection else f"unknown account '{selection[-1]}'"
    with pytest.raises(LimitsError, match=expected):
        limits(bench.home, selection)
    assert [bench.calls(name) for name in ("claude", "codex", "copilot", "az", "git")] == [[], [], [], [], []]


@pytest.mark.parametrize("selection", ["ab", "a", b"ab"])
def test_limits_rejects_scalar_selection_without_probes(bench: Bench, selection: Any) -> None:
    write_settings(bench.home, [{"id": account, "tool": "claude", "configDir": f"~/{account}"} for account in ("a", "b")])

    with pytest.raises(LimitsError, match="pass account ids as a list or tuple"):
        limits(bench.home, selection)
    assert not list(bench.logs.iterdir())


@pytest.mark.parametrize("interface", ["service", "text", "json", "manual"])
def test_limits_rejects_duplicate_configured_ids_without_probes(bench: Bench, interface: str, capsys: pytest.CaptureFixture[str]) -> None:
    # The second definition would change a subscription check into a provider check.
    agents = [ACCOUNTS[2], ACCOUNTS[0], {**ACCOUNTS[3], "id": "claude-a"}]
    write_settings(bench.home, agents)
    if interface == "service":
        with pytest.raises(LimitsError, match="duplicate account id 'claude-a'"):
            limits(bench.home, ["copilot-a", "claude-a"])
    else:
        words = [] if interface == "manual" else ["--id", "copilot-a", "--id", "claude-a"]
        if interface == "json":
            words.append("--json")
        assert run(["--home", str(bench.home), "limits", *words]) == 1
        assert "duplicate account id 'claude-a'" in capsys.readouterr().err
    assert not list(bench.logs.iterdir())


def test_limits_returns_rows_per_account_in_requested_order(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    reports = limits(bench.home, ["copilot-a", "claude-a"], timeout=10)
    assert [(item.account, item.tool) for item in reports] == [("copilot-a", "copilot"), ("claude-a", "claude")]
    assert reports[0].rows == [LimitRow(status="no readout")]
    assert [len(bench.calls(name)) for name in ("claude", "codex", "copilot", "az")] == [0, 0, 0, 0]


@pytest.mark.parametrize(
    "words",
    [
        ["--json"],
        ["--id", ""],
        ["--id", " "],
        ["--json", "--id", ""],
        ["--id", "claude-a", "--id", ""],
        ["--id", "claude-a", "--id", "nobody"],
        ["--json", "--id", "claude-a", "--id", "nobody"],
    ],
)
def test_automated_cli_rejects_missing_or_invalid_selection_before_probes(bench: Bench, words: list[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits", *words]) == 1
    assert not list(bench.logs.iterdir())


@pytest.mark.parametrize(("environment", "value"), [("LEGION_ROLE", "member"), ("LEGION_TASK", "task.md")])
def test_bare_text_cli_lists_every_account_in_any_role(bench: Bench, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], environment: str, value: str) -> None:
    write_settings(bench.home, ACCOUNTS)
    monkeypatch.setenv(environment, value)
    assert run(["--home", str(bench.home), "limits"]) == 0
    output = capsys.readouterr().out
    assert "claude-a" in output
    assert "copilot-a" in output


def test_cli_limits_json_repeatable_id(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    expected = limits(bench.home, ["copilot-a", "claude-a"])
    assert run(["--home", str(bench.home), "limits", "--id", "copilot-a", "--id", "claude-a", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == [item.model_dump(mode="json") for item in expected]
    assert [len(bench.calls(name)) for name in ("claude", "codex", "copilot", "az")] == [0, 0, 0, 0]


def test_cli_limits_help_explains_probe_cost_and_side_effects(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["limits", "--help"]) == 0
    output = " ".join(capsys.readouterr().out.split())
    for text in (
        "quota",
        "billable",
        "disposable",
        "session record",
        "az account get-access-token",
        "120",
        "--id",
        "--ping",
        "--json",
        "bare text call selects all accounts",
        "MCP tool require explicit",
    ):
        assert text in output


def assert_disposable_folder(folder: str) -> None:
    assert Path(folder).name.startswith("legion-limits-")
    assert Path(folder).parent.resolve() == Path(tempfile.gettempdir()).resolve()
    assert not Path(folder).exists()


def test_claude_reads_every_unified_window(bench: Bench) -> None:
    bench.fake(STDOUT=str(FIXTURES / "claude-stream.jsonl"))
    assert bench.rows("claude-a", "claude") == [
        LimitRow(window="five_hour", used="69%", resets=reset_time(1795350000), status="allowed"),
        LimitRow(window="seven_day", used="55%", resets=reset_time(1795654800), status="allowed"),
    ]
    [call] = bench.calls("claude")
    assert call["arguments"] == ["-p", "--output-format", "stream-json", "--verbose", "ping"]
    assert call["stdin"] == ""
    assert Path(call["config"]["CLAUDE_CONFIG_DIR"]).resolve() == bench.config("claude-a").resolve()
    assert_disposable_folder(call["folder"])
    assert bench.calls("git") == []


def test_fake_cli_does_not_log_inherited_secret_or_read_external_provider(bench: Bench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    external = tmp_path / "external-provider.json"
    external.write_text("private-provider-content", encoding="utf-8")
    monkeypatch.setenv("COPILOT_HOME", str(bench.config("copilot-a")))
    monkeypatch.setenv("COPILOT_PROVIDERS_CONFIG", str(external))
    monkeypatch.setenv("UNRELATED_SECRET", "private-environment-content")
    monkeypatch.setenv("LEGION_FAKE_NAME", "copilot")
    subprocess.run([sys.executable, str(LIMITS_FAKE_CLI)], input="", text=True, check=True)
    [call] = bench.calls("copilot")
    assert "private-environment-content" not in json.dumps(call)
    assert call["providers"] is None


def test_claude_without_an_event_has_no_readout(bench: Bench) -> None:
    bench.fake(STDOUT=str(FIXTURES / "claude-no-event.jsonl"))
    assert bench.rows("claude-a", "claude") == [LimitRow(status="no limit readout")]


def test_claude_event_without_windows_names_its_type(bench: Bench, tmp_path: Path) -> None:
    stream = tmp_path / "stream.jsonl"
    event = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 1795350000, "rateLimitType": "five_hour"}}
    stream.write_text("not json\n" + json.dumps(event) + "\n", encoding="utf-8")
    bench.fake(STDOUT=str(stream), EXIT="1")
    assert bench.rows("claude-a", "claude") == [LimitRow(window="five_hour", used="unknown", resets=reset_time(1795350000), status="rejected")]


def test_claude_failures_tell_the_quota_from_other_errors(bench: Bench, tmp_path: Path) -> None:
    quota = tmp_path / "quota.txt"
    quota.write_text("Claude AI usage limit reached|1795350000\n", encoding="utf-8")
    bench.fake(STDOUT=str(quota), EXIT="1")
    assert bench.rows("claude-a", "claude") == [LimitRow(status="limit reached")]
    failure = tmp_path / "failure.txt"
    failure.write_text("\n  Invalid API key  \nsecond line\n", encoding="utf-8")
    bench.fake(STDOUT="", STDERR=str(failure))
    assert bench.rows("claude-a", "claude") == [LimitRow(status="ping failed: Invalid API key")]


def test_codex_reads_only_its_own_session(bench: Bench) -> None:
    bench.fake(SESSION=str(FIXTURES / "codex-session.jsonl"), CONCURRENT="1")
    assert bench.rows("codex-a", "codex") == [
        LimitRow(window="5h", used="12%", resets=reset_time(1795350000), status="unknown"),
        LimitRow(window="7d", used="40%", resets=reset_time(1795654800), status="unknown"),
    ]
    [call] = bench.calls("codex")
    assert call["arguments"] == ["exec", "ping"]
    assert call["stdin"] == ""
    assert Path(call["config"]["CODEX_HOME"]).resolve() == bench.config("codex-a").resolve()
    assert_disposable_folder(call["folder"])
    # Codex needs a git folder: the ping folder is initialised first.
    [git] = bench.calls("git")
    assert git["arguments"][:1] == ["-C"]
    assert Path(git["arguments"][1]).resolve() == Path(call["folder"]).resolve()
    assert git["arguments"][2:] == ["init", "-q"]


def test_codex_null_windows_have_no_readout(bench: Bench) -> None:
    bench.fake(SESSION=str(FIXTURES / "codex-session-null.jsonl"))
    assert bench.rows("codex-a", "codex") == [LimitRow(status="no limit readout")]


def test_codex_quota_error_names_the_retry_time(bench: Bench) -> None:
    bench.fake(STDERR=str(FIXTURES / "codex-quota.txt"), EXIT="1")
    assert bench.rows("codex-a", "codex") == [LimitRow(resets="2:57 PM", status="limit reached")]


@pytest.mark.parametrize(
    ("fake", "timeout", "status"),
    [({"GIT_EXIT": "5"}, 60, "error: git init failed (exit code 5)"), ({"GIT_SLEEP": "60"}, 10, "error: git init timed out")],
    ids=["exit-code", "timeout"],
)
def test_codex_ping_stops_when_git_init_fails(bench: Bench, fake: dict[str, str], timeout: int, status: str) -> None:
    bench.fake(**fake)
    assert bench.rows("codex-a", "codex", timeout=timeout) == [LimitRow(status=status)]
    assert len(bench.calls("git")) == 1
    assert bench.calls("codex") == []


def test_codex_init_and_ping_share_one_deadline(bench: Bench) -> None:
    bench.fake(GIT_DELAY="5", CODEX_DELAY="5", SESSION=str(FIXTURES / "codex-session.jsonl"))
    assert bench.rows("codex-a", "codex", timeout=8) == [LimitRow(status="ping timed out")]
    assert len(bench.calls("git")) == len(bench.calls("codex")) == 1


def test_codex_without_git_is_an_error(bench: Bench) -> None:
    next(bench.path.glob("git*")).unlink()
    assert bench.rows("codex-a", "codex") == [LimitRow(status="error: git is not installed")]
    assert bench.calls("codex") == []


@pytest.mark.parametrize(
    ("exit_code", "timed_out", "expected"),
    [(1, False, "ping failed: probe failed"), (-1, True, "ping timed out"), (0, False, "no limit readout")],
    ids=["failed", "timeout", "unrelated session"],
)
def test_codex_never_reuses_another_sessions_windows(tmp_path: Path, exit_code: int, timed_out: bool, expected: str) -> None:
    sessions = tmp_path / "codex" / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "old.jsonl").write_text((FIXTURES / "codex-session.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
    ping = RunResult(exit_code=exit_code, output="", error="probe failed", timed_out=timed_out)
    assert codex.rows(ping, tmp_path / "codex", datetime.now(UTC)) == [LimitRow(status=expected)]


def test_codex_refuses_a_linked_session_file(fence: Fence) -> None:
    started = datetime.now(UTC)
    session = codex_session(fence.temp / "outside")
    linked = fence.temp / "codex" / "sessions" / session.name
    linked.parent.mkdir(parents=True)
    try:
        linked.symlink_to(session)
    except OSError as error:
        pytest.skip(f"file symlinks unavailable: {error}")
    assert codex.member_reading(linked.parent.parent, SESSION_ID, started) is None


@pytest.mark.parametrize(("minutes", "expected"), [(300, "5h"), (10080, "7d"), (90, "90m"), (None, "primary")])
def test_codex_window_name_from_its_length(minutes: Optional[int], expected: str) -> None:
    assert codex.window_name(minutes, "primary") == expected


def test_copilot_answer_has_no_readout(bench: Bench) -> None:
    assert bench.rows("copilot-a", "copilot") == [LimitRow(status="answers; no limit readout")]
    [call] = bench.calls("copilot")
    assert call["arguments"] == ["-p", "ping", "-s"]
    assert call["stdin"] == ""
    assert Path(call["config"]["COPILOT_HOME"]).resolve() == bench.config("copilot-a").resolve()
    assert_disposable_folder(call["folder"])


@pytest.mark.skipif(sys.platform != "win32", reason="Windows directory sharing violation")
def test_ping_removes_the_working_folder_after_a_sharing_violation(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    rmdir = os.rmdir
    blocked = False

    def briefly_locked(path: str | os.PathLike[str], *, dir_fd: int | None = None) -> None:
        nonlocal blocked
        if not blocked and Path(path).name.startswith("legion-limits-"):
            blocked = True
            raise OSError(None, "sharing violation", path, 32)
        rmdir(path, dir_fd=dir_fd)

    monkeypatch.setattr(os, "rmdir", briefly_locked)
    assert bench.rows("copilot-a", "copilot") == [LimitRow(status="answers; no limit readout")]
    assert blocked
    [call] = bench.calls("copilot")
    assert_disposable_folder(call["folder"])


def test_copilot_quota_is_the_limit_and_other_failures_are_not(bench: Bench) -> None:
    bench.fake(STDERR=str(FIXTURES / "copilot-quota.txt"), EXIT="1")
    assert bench.rows("copilot-a", "copilot") == [LimitRow(status="limit reached")]
    bench.fake(STDERR=str(FIXTURES / "codex-session-null.jsonl"))
    [row] = bench.rows("copilot-a", "copilot")
    assert row.status.startswith("ping failed: ")


def wait_for_ping_child(bench: Bench) -> int:
    marker = bench.logs / "grandchild.pid"
    deadline = time.monotonic() + 30
    while not marker.is_file() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert marker.is_file(), "the fake ping never started its grandchild"
    pid = int(marker.read_text(encoding="utf-8"))
    assert process_started_at(pid) is not None
    return pid


def assert_ping_child_exited(pid: int) -> None:
    deadline = time.monotonic() + 10
    while process_started_at(pid) is not None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert process_started_at(pid) is None


def test_slow_ping_times_out_and_ends_its_whole_tree(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.fake(SLEEP="12")
    assert run(["--home", str(bench.home), "limits", "--id", "copilot-a", "--ping", "--timeout", "8"]) == 0
    assert "check timed out" in capsys.readouterr().out
    marker = bench.logs / "grandchild.pid"
    assert marker.is_file(), "the fake ping never started its grandchild"
    assert_ping_child_exited(int(marker.read_text(encoding="utf-8")))
    assert_disposable_folder(bench.calls("copilot")[0]["folder"])


def test_interrupted_ping_ends_its_process_tree(bench: Bench, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.fake(SLEEP="60")
    grandchild = None
    children: list[psutil.Process] = []

    def interrupt_after_start(process, **_kwargs):
        nonlocal grandchild
        grandchild = psutil.Process(wait_for_ping_child(bench))
        root = psutil.Process(process.pid)
        children.extend([*root.children(recursive=True), root])
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupt_after_start)
    try:
        assert run(["--home", str(bench.home), "limits", "--id", "copilot-a", "--ping"]) == 1
        assert "Aborted!" in capsys.readouterr().err
        assert grandchild is not None
        assert_ping_child_exited(grandchild.pid)
        assert_disposable_folder(bench.calls("copilot")[0]["folder"])
    finally:
        for child in reversed(children):
            if child.is_running():
                with suppress(psutil.NoSuchProcess):
                    child.kill()


def test_foundry_token_ok_never_shows_the_token(bench: Bench, tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    answer = tmp_path / "token.json"
    answer.write_text(json.dumps({"accessToken": ACCESS_VALUE, "expiresOn": "2026-11-18T18:30:00+00:00"}), encoding="utf-8")
    bench.fake(AZ_STDOUT=str(answer))
    rows = bench.rows("foundry-a", "claude", provider=FOUNDRY)
    assert rows == [LimitRow(used="-", resets="-", status="token ok")]
    [call] = bench.calls("az")
    assert call["arguments"] == TOKEN_ARGUMENTS
    assert Path(call["config"]["AZURE_CONFIG_DIR"]).resolve() == bench.azure.resolve()
    captured = capfd.readouterr()
    assert ACCESS_VALUE not in captured.out + captured.err + repr(rows)
    assert bench.calls("claude") == []


def test_foundry_failure_gives_a_fixed_error_without_login(bench: Bench, tmp_path: Path) -> None:
    error = tmp_path / "error.txt"
    error.write_text("ERROR: Please run 'az login' to setup account.\nmore detail\n", encoding="utf-8")
    bench.fake(AZ_STDERR=str(error), AZ_EXIT="1")
    assert bench.rows("foundry-a", "codex", provider=FOUNDRY) == [LimitRow(used="-", resets="-", status="az could not get a token (exit code 1)")]
    assert [call["arguments"] for call in bench.calls("az")] == [TOKEN_ARGUMENTS]


@pytest.mark.parametrize("stream", ["AZ_STDOUT", "AZ_STDERR"])
def test_foundry_failure_never_shows_az_output(bench: Bench, tmp_path: Path, capfd: pytest.CaptureFixture[str], stream: str) -> None:
    answer = tmp_path / "answer.txt"
    answer.write_text(json.dumps({"accessToken": ACCESS_VALUE}), encoding="utf-8")
    bench.fake(**{stream: str(answer)}, AZ_EXIT="3")
    rows = bench.rows("foundry-a", "claude", provider=FOUNDRY)
    assert rows == [LimitRow(used="-", resets="-", status="az could not get a token (exit code 3)")]
    captured = capfd.readouterr()
    assert ACCESS_VALUE not in captured.out + captured.err + repr(rows)


def test_foundry_answer_without_a_token_is_not_ok(bench: Bench, tmp_path: Path) -> None:
    answer = tmp_path / "empty.json"
    answer.write_text("{}", encoding="utf-8")
    bench.fake(AZ_STDOUT=str(answer))
    assert bench.rows("foundry-a", "claude", provider=FOUNDRY)[0].status == "az returned no access token"
    answer.write_text("not json", encoding="utf-8")
    assert bench.rows("foundry-a", "claude", provider=FOUNDRY)[0].status == "az returned no access token"


def test_foundry_without_az_names_the_install(bench: Bench) -> None:
    next(bench.path.glob("az*")).unlink()
    assert bench.rows("foundry-a", "copilot", provider=FOUNDRY)[0].status == "az is not installed; ask legion to install the Azure CLI"


# The ping runs the account's own program when it has one, with its config folder; the stock CLI is not used then.
def test_limits_rows_use_account_command(bench: Bench) -> None:
    own = bench.path.parent / "own"
    own.mkdir()
    command = write_executable(own, "claude", {"LEGION_FAKE_LOG": str(own)})
    write_executable(bench.path, "claude", {"LEGION_FAKE_CLAUDE_EXIT": "99"})
    bench.fake(STDOUT=str(FIXTURES / "claude-stream.jsonl"))
    assert bench.rows("claude-a", "claude", command=str(command))[0].window == "five_hour"
    assert bench.calls("claude") == []
    [call] = [json.loads(line) for line in (own / "claude.jsonl").read_text(encoding="utf-8").splitlines()]
    assert Path(call["config"]["CLAUDE_CONFIG_DIR"]).resolve() == bench.config("claude-a").resolve()


def test_missing_program_names_the_installer(bench: Bench) -> None:
    next(bench.path.glob("claude*")).unlink()
    assert bench.rows("claude-a", "claude") == [LimitRow(status="error: claude is not installed; run legion tool install --tool claude")]


def test_tool_without_a_recipe_says_so(bench: Bench) -> None:
    assert bench.rows("claude-a", "gemini") == [LimitRow(status="no limits reader for gemini")]


@pytest.mark.parametrize(("percent", "expected"), [(12.0, "12%"), (12.5, "12%"), (13.5, "14%"), (68.99999, "69%")])
def test_used_percent_rounds_like_powershell(percent: float, expected: str) -> None:
    assert format_used_percent(percent) == expected


@pytest.mark.parametrize(
    ("used", "left"),
    [("38%", "62%"), ("0%", "100%"), ("100%", "0%"), ("120%", "0%"), ("-5%", "100%"), ("unknown", "unknown"), ("-", "-")],
)
def test_left_is_what_the_used_percent_leaves(used: str, left: str) -> None:
    assert LimitRow(used=used).left == left


def test_json_row_has_used_and_left() -> None:
    assert LimitRow(window="5h", used="38%").model_dump(mode="json") == {
        "window": "5h",
        "used": "38%",
        "left": "62%",
        "resets": "unknown",
        "status": "unknown",
        "reset_at": None,
        "last_seen_left": None,
    }


def codex_session(folder: Path, suffix: str = "", session: str = SESSION_ID) -> Path:
    path = folder / "sessions" / f"rollout-2026-11-22T00-00-00-{SESSION_ID}{suffix}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    metadata = {"type": "session_meta", "payload": {"id": session}}
    fixture = (FIXTURES / "codex-session.jsonl").read_text(encoding="utf-8").splitlines()[1:]
    records = [{"timestamp": datetime.now(UTC).isoformat(), **json.loads(line)} for line in fixture]
    path.write_text("".join(json.dumps(record) + "\n" for record in [metadata, *records]), encoding="utf-8")
    return path


def test_codex_keeps_the_latest_valid_record(tmp_path: Path) -> None:
    started = datetime.now(UTC)
    path = codex_session(tmp_path)
    later = {"timestamp": datetime.now(UTC).isoformat(), "rate_limits": {"primary": {"used_percent": 77.0, "window_minutes": 300}}}
    with path.open("a", encoding="utf-8") as lines:
        lines.write(json.dumps(later) + '\n{"rate_limits": broken\n["rate_limits"]\n')
    reading = codex.member_reading(tmp_path, SESSION_ID, started)
    assert reading is not None
    assert [(row.window, row.used) for row in reading[0]] == [("5h", "77%")]


def test_codex_reads_past_unusable_session_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started = datetime.now(UTC)
    codex_session(tmp_path, "_valid")
    wrong_id = codex_session(tmp_path, "_wrong-id", session="other")
    wrong_id.write_text(wrong_id.read_text(encoding="utf-8").replace('"used_percent": 12', '"used_percent": 99'), encoding="utf-8")
    codex_session(tmp_path, "_binary").write_bytes(b"\xff\xfe not utf-8\n")
    locked = codex_session(tmp_path, "_locked")
    real_open = Path.open

    def refuse_locked(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == locked:
            raise PermissionError(13, "Permission denied")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", refuse_locked)
    reading = codex.member_reading(tmp_path, SESSION_ID, started)
    assert reading is not None
    assert [(row.window, row.used) for row in reading[0]] == [("5h", "12%"), ("7d", "40%")]


def test_foundry_az_that_never_answers_is_stopped(bench: Bench) -> None:
    bench.fake(AZ_SLEEP="60")
    assert bench.rows("foundry-a", "claude", timeout=3, provider=FOUNDRY) == [LimitRow(used="-", resets="-", status="az timed out")]


def test_account_folder_starts_at_the_home_root(tmp_path: Path) -> None:
    assert home_path("~/.legion/agents/codex-a", tmp_path).resolve() == (tmp_path / ".legion/agents/codex-a").resolve()
    assert home_path("~\\agents", tmp_path).resolve() == (tmp_path / "agents").resolve()
    assert home_path(str(tmp_path / "elsewhere"), tmp_path).resolve() == (tmp_path / "elsewhere").resolve()


def write_settings(home: Path, agents: list[dict[str, Any]]) -> None:
    file = home / ".legion" / "configuration" / "personalisation.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"schemaVersion": 1, "agents": agents, "channels": []}), encoding="utf-8")


ACCOUNTS = [
    {"id": "claude-a", "tool": "claude", "configDir": "~/.legion/agents/claude-a"},
    {"id": "codex-a", "tool": "codex", "configDir": "~/.legion/agents/codex-a"},
    {"id": "copilot-a", "tool": "copilot", "configDir": "~/.legion/agents/copilot-a"},
    {"id": "foundry-a", "tool": "claude", "configDir": "~/.legion/agents/foundry-a", "provider": FOUNDRY},
]


def stored_reading(home: Path, account: str, data: dict[str, object]) -> Path:
    path = home / ".legion/temp/limits" / f"{account}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("age", "state", "left", "message"),
    [
        (299, "current", "50%", "50% left, 4 min ago"),
        (300, "historical", "unknown", "unknown · last seen 50% left, 5 min ago"),
        (28800, "historical", "unknown", "unknown · last seen 50% left, 8 h ago"),
        (None, "historical", "unknown", "unknown · last seen 50% left, age unavailable"),
    ],
)
def test_limits_snapshot_keeps_original_age_and_historical_percent(bench: Bench, capsys: pytest.CaptureFixture[str], age: int | None, state: str, left: str, message: str) -> None:
    write_settings(bench.home, ACCOUNTS)
    now = time.time()
    bench.monkeypatch.setattr(time, "time", lambda: now)
    observed = now - age if age is not None else None
    reading = {"observed_at": observed} if observed is not None else {}
    path = stored_reading(bench.home, "codex-a", {**reading, "rows": [{"window": "5h", "used": "50%"}]})
    before = path.read_bytes()
    args = ["--home", str(bench.home), "limits", "--id", "codex-a"]
    assert run(args) == 0
    assert message in capsys.readouterr().out
    assert run([*args, "--json"]) == 0
    [result] = json.loads(capsys.readouterr().out)
    [row] = result["rows"]
    assert (result["state"], result["observed_at"], row["left"]) == (state, observed, left)
    assert row.get("last_seen_left") == ("50%" if state == "historical" else None)
    assert path.read_bytes() == before
    assert not list(bench.logs.iterdir())


@pytest.mark.parametrize("history", [True, False])
def test_failed_limits_refresh_shows_history_without_private_diagnostics(bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str], history: bool) -> None:
    write_settings(bench.home, ACCOUNTS)
    observed = time.time() - 60
    path = bench.home / ".legion/temp/limits/claude-a.json"
    if history:
        stored_reading(bench.home, "claude-a", {"observed_at": observed, "rows": [{"window": "5h", "used": "50%"}]})
    before = path.read_bytes() if history else None
    error = tmp_path / "failure.txt"
    error.write_text("private diagnostic", encoding="utf-8")
    bench.fake(CLAUDE_STDOUT="", CLAUDE_STDERR=str(error), CLAUDE_EXIT="1")
    args = ["--home", str(bench.home), "limits", "--id", "claude-a", "--ping"]
    assert run(args) == 0
    output = capsys.readouterr().out
    assert "private diagnostic" not in output
    assert ("unknown · last seen 50% left, 1 min ago" in output) == history
    assert run([*args, "--json"]) == 0
    output = capsys.readouterr().out
    assert "private diagnostic" not in output
    [result] = json.loads(output)
    assert result["reason"] == "check failed"
    assert result["state"] == ("historical" if history else "unknown")
    assert result["observed_at"] == (observed if history else None)
    assert result["rows"][0]["left"] == "unknown"
    assert (path.read_bytes() if path.exists() else None) == before


def test_limits_copilot_hits_survive_late_readings_and_account_rename(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    account = Agent.model_validate(ACCOUNTS[2])
    now = datetime.now(UTC)
    early_reset = now + timedelta(hours=1)
    late_reset = (now + timedelta(hours=2)).astimezone(timezone(timedelta(hours=-5)))
    assert record_hit(bench.home, account, now.timestamp() - 600, early_reset)
    assert record_hit(bench.home, account, now.timestamp() - 400, late_reset)
    assert not save_reading(bench.home, account, [LimitRow(window="monthly", used="50%")], now.timestamp() - 500)
    assert save_reading(bench.home, account, [LimitRow(window="monthly", used="50%")], now.timestamp())
    assert active_block(bench.home, account, now=early_reset.timestamp()) == late_reset
    assert active_block(bench.home, account, now=late_reset.timestamp()) is None
    after_reset = snapshot(bench.home, account, now=late_reset.timestamp())
    assert after_reset.state == "historical"
    assert after_reset.rows[0].left == "unknown"

    command = ["--home", str(bench.home)]
    assert run([*command, "account", "rename", "--id", "copilot-a", "--new-id", "copilot-b"]) == 0
    capsys.readouterr()
    assert not record_hit(bench.home, account, now.timestamp(), early_reset)
    assert run([*command, "limits", "--id", "copilot-b"]) == 0
    assert f"out until {late_reset.astimezone(UTC).isoformat(sep=' ')}" in capsys.readouterr().out
    assert run([*command, "limits", "--id", "copilot-b", "--json"]) == 0
    [result] = json.loads(capsys.readouterr().out)
    assert result["observed_at"] == now.timestamp() - 400
    assert result["reset_at"] == late_reset.astimezone(UTC).isoformat().replace("+00:00", "Z")
    assert result["rows"][0]["left"] == "unknown"

    replacement = {**ACCOUNTS[2], "id": "copilot-b", "configDir": "~/.legion/agents/replacement"}
    write_settings(bench.home, [replacement])
    assert not record_hit(bench.home, account.model_copy(update={"id": "copilot-b"}), now.timestamp(), early_reset)
    assert run([*command, "limits", "--id", "copilot-b", "--json"]) == 0
    [result] = json.loads(capsys.readouterr().out)
    assert result["state"] == "unknown"
    assert result.get("reset_at") is None


@pytest.mark.parametrize("reset", [None, datetime.fromisoformat("2099-01-01T00:00:00"), datetime(2000, 1, 1, tzinfo=UTC)], ids=["missing", "naive", "past"])
def test_undated_hit_supersedes_a_positive_reading(bench: Bench, capsys: pytest.CaptureFixture[str], reset: datetime | None) -> None:
    write_settings(bench.home, ACCOUNTS)
    account = Agent.model_validate(ACCOUNTS[1])
    now = time.time()
    assert save_reading(bench.home, account, [LimitRow(used="50%")], now - 60)
    assert record_hit(bench.home, account, now, reset)
    assert not save_reading(bench.home, account, [LimitRow(used="50%")], now - 30)
    assert active_block(bench.home, account) is None
    assert run(["--home", str(bench.home), "limits", "--id", "codex-a", "--json"]) == 0
    [result] = json.loads(capsys.readouterr().out)
    assert (result["state"], result["observed_at"], result["rows"][0]["left"]) == ("unknown", now, "unknown")
    assert result["rows"][0]["status"] == "limit reached, resets unknown"
    assert result["rows"][0].get("last_seen_left") is None


def test_only_an_explicit_dated_block_outlives_rounded_exhaustion(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    account = Agent.model_validate(ACCOUNTS[1])
    now = datetime.now(UTC)
    reset = now + timedelta(minutes=2)
    stored_reading(bench.home, account.id, {"observed_at": now.timestamp() - 2, "rows": [{"used": "100%", "resets": reset.strftime("%Y-%m-%d %H:%M")}]})
    assert active_block(bench.home, account) is None
    rows = [LimitRow(used="100%", reset_at=reset)]
    assert save_reading(bench.home, account, rows, now.timestamp() - 1)
    assert active_block(bench.home, account) is None
    assert save_reading(bench.home, account, rows, now.timestamp(), blocked_until=reset)
    assert active_block(bench.home, account, now=reset.timestamp() - 0.000001) == reset
    assert active_block(bench.home, account, now=reset.timestamp()) is None
    assert run(["--home", str(bench.home), "limits", "--id", "codex-a", "--json"]) == 0
    [result] = json.loads(capsys.readouterr().out)
    assert result["reset_at"] == reset.isoformat().replace("+00:00", "Z")
    assert result["rows"][0]["left"] == "unknown"


def test_limits_reports_all_accounts_without_launching_tools(bench: Bench, capfd: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits"]) == 0
    captured = capfd.readouterr()
    assert "Running" in captured.out
    assert "pay per use, model model-a" in captured.out
    assert "no readout" in captured.out
    assert "unknown" in captured.out
    assert all(account["id"] in captured.out for account in ACCOUNTS)
    assert captured.err == ""
    assert not list(bench.logs.iterdir())


def test_limits_counts_members_on_one_account_under_two_awake_guardians(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "home"
    git = shutil.which("git")
    assert git is not None
    write_settings(home, [{**ACCOUNTS[2], "command": sys.executable}])
    release = tmp_path / "release"
    ready: list[Path] = []
    wrappers: list[subprocess.Popen[str]] = []
    with ExitStack() as children:
        try:
            for guardian in ("first", "second"):
                repo = tmp_path / guardian
                project = repo / ".legion/configuration/project.json"
                project.parent.mkdir(parents=True)
                project.write_text('{"schemaVersion":1}', encoding="utf-8")
                subprocess.run([git, "-C", str(repo), "init", "--quiet"], check=True)
                create_guardian(home, guardian, f"# {guardian}\n")
                marker = repo / "member-ready"
                ready.append(marker)
                member = f"from pathlib import Path\nimport time\nPath({str(marker)!r}).touch()\nwhile not Path({str(release)!r}).exists(): time.sleep(0.05)"
                member_command = [sys.executable, "-m", "legion.cli", "--home", str(home), "run", "--account", "copilot-a", "--", "-c", member]
                tool = f"import os, subprocess, sys; sys.exit(subprocess.call({member_command!r}, env=os.environ | {{'LEGION_ROLE': 'member'}}))"
                launch = _overseer.Launch(account="copilot-a", home=str(home), arguments=["-c", tool], guardian=guardian, assign=True)
                payload = base64.urlsafe_b64encode(launch.model_dump_json().encode()).decode()
                wrapper = children.enter_context(
                    subprocess.Popen(
                        [sys.executable, "-m", _overseer.__name__, str(repo), payload],
                        cwd=repo,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                )
                wrappers.append(wrapper)
            deadline = time.monotonic() + 25
            while not all(path.exists() for path in ready) and all(wrapper.poll() is None for wrapper in wrappers) and time.monotonic() < deadline:
                time.sleep(0.05)
            assert all(path.exists() for path in ready)
            assert run(["--home", str(home), "limits"]) == 0
            assert next(line for line in capsys.readouterr().out.splitlines() if line.startswith("copilot-a")).split()[:3] == ["copilot-a", "copilot", "2"]
            assert run(["--home", str(home), "limits", "--id", "copilot-a", "--json"]) == 0
            assert json.loads(capsys.readouterr().out)[0]["running"] == 2
        finally:
            release.touch()
            for wrapper in wrappers:
                _, errors = wrapper.communicate(timeout=20)
                assert wrapper.returncode == 0, errors
    assert limits(home, ["copilot-a"])[0].running == 0


def test_limits_for_one_account_pings_only_that_account(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits", "--id", "copilot-a", "--ping"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "Limits check for copilot-a: no limit readout."
    assert [len(bench.calls(name)) for name in ("claude", "codex", "copilot", "az")] == [0, 0, 1, 0]


@pytest.mark.parametrize("words", [[], ["--id", "claude-a", "--id", "copilot-a"]])
def test_ping_requires_one_account(bench: Bench, capsys: pytest.CaptureFixture[str], words: list[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits", "--ping", *words]) == 2
    assert "--ping requires exactly one --id" in capsys.readouterr().err
    assert not list(bench.logs.iterdir())


def test_ping_saves_last_reading(bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.fake(CLAUDE_STDOUT=str(FIXTURES / "claude-stream.jsonl"))
    arguments = ["--home", str(bench.home), "limits", "--id", "claude-a"]
    assert run([*arguments, "--ping"]) == 0
    assert capsys.readouterr().err == "Checking claude-a...\n"
    reading = bench.home / ".legion" / "temp" / "limits" / "claude-a.json"
    saved = reading.read_bytes()
    assert json.loads(saved)["observed_at"] > 0

    failure = tmp_path / "failure.txt"
    failure.write_text("private diagnostic", encoding="utf-8")
    bench.fake(CLAUDE_STDOUT="", CLAUDE_STDERR=str(failure), CLAUDE_EXIT="1")
    assert run([*arguments, "--ping"]) == 0
    assert "check failed" in capsys.readouterr().out
    assert reading.read_bytes() == saved
    assert run(arguments) == 0
    assert "31% left, just now" in capsys.readouterr().out
    assert len(bench.calls("claude")) == 2


def test_limits_ping_uses_empty_channel_state(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.fake(CLAUDE_STDOUT=str(FIXTURES / "claude-stream.jsonl"))
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(bench.home / "decoy"))
    monkeypatch.setenv("telegram_bot_token", "123:decoy")
    assert run(["--home", str(bench.home), "limits", "--id", "claude-a", "--ping"]) == 0
    [call] = bench.calls("claude")
    assert call["telegram"] == [str(bench.home / ".legion/channels/telegram/.none"), False]


def test_interactive_claude_needs_its_own_saved_reading(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, [ACCOUNTS[0], {"id": "claude-b", "tool": "claude", "configDir": "~/.legion/agents/claude-b"}])
    bench.fake(CLAUDE_STDOUT=str(FIXTURES / "claude-stream.jsonl"))
    command = ["--home", str(bench.home)]
    assert run([*command, "limits", "--id", "claude-b", "--ping"]) == 0
    capsys.readouterr()
    launch = subprocess.run(
        [sys.executable, "-m", "legion.cli", *command, "run", "--account", "claude-a"],
        cwd=bench.home,
        input="",
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert launch.returncode == 0, launch.stderr
    selection = [*command, "limits", "--id", "claude-a", "--id", "claude-b", "--json"]
    assert run(selection) == 0
    overseer, other = json.loads(capsys.readouterr().out)
    assert overseer["observed_at"] is None
    assert overseer["rows"] == [LimitRow().model_dump()]
    assert [(row["window"], row["left"]) for row in other["rows"]] == [("five_hour", "31%"), ("seven_day", "45%")]
    assert len(bench.calls("claude")) == 2

    assert run([*command, "limits", "--id", "claude-a", "--ping"]) == 0
    capsys.readouterr()
    assert run(selection) == 0
    overseer, same_other = json.loads(capsys.readouterr().out)
    assert overseer["observed_at"] is not None
    assert overseer["rows"] == other["rows"]
    assert same_other == other
    assert [Path(call["config"]["CLAUDE_CONFIG_DIR"]) for call in bench.calls("claude")] == [
        bench.config("claude-b"),
        bench.config("claude-a"),
        bench.config("claude-a"),
    ]


def test_account_rename_moves_its_saved_limits_reading(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.fake(CLAUDE_STDOUT=str(FIXTURES / "claude-stream.jsonl"))
    command = ["--home", str(bench.home)]
    assert run([*command, "limits", "--id", "claude-a", "--ping"]) == 0
    assert run([*command, "account", "rename", "--id", "claude-a", "--new-id", "claude-b"]) == 0
    capsys.readouterr()

    assert run([*command, "limits", "--id", "claude-b"]) == 0
    output = capsys.readouterr().out
    assert "claude-b" in output
    assert "31% left" in output
    assert len(bench.calls("claude")) == 1


def member_run(bench: Bench, tool: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    bench.monkeypatch.setenv("LEGION_ROLE", "member")
    return subprocess.run(
        [sys.executable, "-m", "legion.cli", "--home", str(bench.home), "run", "--account", f"{tool}-a", "--", *arguments],
        cwd=bench.home,
        input="work\n",
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )


def test_codex_member_caches_only_its_session_without_a_ping(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.fake(CODEX_SESSION=str(FIXTURES / "codex-session.jsonl"), SESSION_ID=SESSION_ID, CONCURRENT="1")
    result = member_run(bench, "codex", "exec", "-")
    assert result.returncode == 0, result.stderr
    assert run(["--home", str(bench.home), "limits", "--id", "codex-a"]) == 0
    output = capsys.readouterr().out
    assert "88% left, just now" in output
    assert "60% left, just now" in output
    assert [call["arguments"] for call in bench.calls("codex")] == [["exec", "-"]]
    assert bench.calls("git") == []


@pytest.mark.parametrize("unified_windows", [True, False], ids=["unified-windows", "single-window"])
def test_claude_member_stream_leaves_readable_fallback_and_limits(bench: Bench, tmp_path: Path, capsys: pytest.CaptureFixture[str], unified_windows: bool) -> None:
    write_settings(bench.home, ACCOUNTS)
    stream = tmp_path / "stream.jsonl"
    session = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    if unified_windows:
        events = (FIXTURES / "claude-stream.jsonl").read_text(encoding="utf-8")
    else:
        events = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning", "utilization": 0.69}}) + "\n"
    final_result = json.dumps({"type": "result", "result": "# Finished\n\nChecked the changes ✓.", "session_id": session})
    stream.write_text(events + final_result + "\n", encoding="utf-8")
    bench.fake(CLAUDE_STDOUT=str(stream))
    result = member_run(bench, "claude", "-p", "--output-format", "stream-json", "--verbose")
    assert result.returncode == 0, result.stderr
    assert result.stdout == "# Finished\n\nChecked the changes ✓.\n"
    assert f"legion: session id {session}" in result.stderr
    assert run(["--home", str(bench.home), "limits", "--id", "claude-a"]) == 0
    assert "31% left, just now" in capsys.readouterr().out
    assert len(bench.calls("claude")) == 1


@pytest.mark.parametrize(
    ("agents", "words", "message"),
    [
        (None, [], 'No legion settings yet at "{path}". Run legion add <tool> to add an account.'),
        (ACCOUNTS, ["--id", "nobody"], "unknown account 'nobody'"),
        (ACCOUNTS, ["--id", "Claude-A"], "unknown account 'Claude-A'"),
    ],
    ids=["no settings", "unknown account", "account names are exact"],
)
def test_limits_errors_exit_one(bench: Bench, capsys: pytest.CaptureFixture[str], agents: list[dict[str, Any]] | None, words: list[str], message: str) -> None:
    if agents is not None:
        write_settings(bench.home, agents)
    assert run(["--home", str(bench.home), "limits", *words]) == 1
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", message.format(path=bench.home / ".legion/configuration/personalisation.json") + "\n")
    assert bench.calls("claude") == []


def test_limits_with_unreadable_settings_exits_one(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, [{"id": "claude-a"}])
    assert run(["--home", str(bench.home), "limits"]) == 1
    assert capsys.readouterr().err.startswith("legion settings are not valid: ")


def test_limits_without_accounts_says_to_add_one(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, [])
    assert run(["--home", str(bench.home), "limits"]) == 0
    assert capsys.readouterr().out == "No accounts yet; run legion add.\n"


@pytest.mark.parametrize("words", [["claude-a"], ["--id", "claude-a", "codex-a"], ["--yes"]], ids=["positional id", "extra positional", "a flag"])
def test_limits_takes_at_most_one_named_account_and_no_other_flags(bench: Bench, words: list[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits", *words]) == 2
    assert bench.calls("claude") == []


# A line whose shape does not match is skipped like unreadable JSON; the last readable event still counts.
def test_claude_skips_an_event_of_the_wrong_shape() -> None:
    good = (FIXTURES / "claude-stream.jsonl").read_text(encoding="utf-8")
    wrong = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"five_hour": {"utilization": "high", "resetsAt": "tomorrow"}}}})
    rows = claude.rows(RunResult(exit_code=0, output=good + wrong + "\n", error="", timed_out=False))
    assert [(row.window, row.used) for row in rows] == [("five_hour", "69%"), ("seven_day", "55%")]
    assert claude.rows(RunResult(exit_code=0, output=wrong + "\n", error="", timed_out=False)) == [LimitRow(status="no limit readout")]


def test_codex_skips_limits_of_the_wrong_shape(tmp_path: Path) -> None:
    started = datetime.now(UTC)
    path = codex_session(tmp_path)
    metadata = path.read_text(encoding="utf-8").splitlines()[0]
    wrong = json.dumps({"timestamp": datetime.now(UTC).isoformat(), "payload": {"rate_limits": {"primary": {"used_percent": "lots", "resets_at": "soon"}}}})
    path.write_text(metadata + "\n" + wrong + "\n", encoding="utf-8")
    assert codex.member_reading(tmp_path, SESSION_ID, started) is None


@pytest.mark.parametrize("answer", ['{"accessToken": 42}', '{"accessToken": ""}', "[]"])
def test_foundry_token_of_the_wrong_shape_is_not_ok(bench: Bench, tmp_path: Path, answer: str) -> None:
    file = tmp_path / "answer.json"
    file.write_text(answer, encoding="utf-8")
    bench.fake(AZ_STDOUT=str(file))
    assert bench.rows("foundry-a", "claude", provider=FOUNDRY)[0].status == "az returned no access token"
