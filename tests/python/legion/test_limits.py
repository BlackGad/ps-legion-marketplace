import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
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

import pytest
from cli_runner import run
from conftest import REPO, Fence
from launcher_fakes import LIMITS_FAKE_CLI, write_executable

from legion.core._home import (
    create_guardian,
    home_path,
    resolve_directory,
    same_path,
)
from legion.core._process import process_started_at
from legion.core._settings_models import Agent
from legion.services.channels import _overseer
from legion.services.limits.limit_probes import (
    LimitsError,
    LimitRow,
    claude,
    codex,
)
from legion.services.limits import (
    account_snapshot,
    active_block,
    check_account,
    limits,
    record_hit,
    report_lines,
    save_reading,
    snapshot,
)
from legion.services.limits.limit_probes._format import format_used_percent

FIXTURES = REPO / "tests" / "fixtures" / "limits"
SESSION_ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
CONFIG_ENVIRONMENT = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "copilot": "COPILOT_HOME"}
FOUNDRY = {"kind": "foundry", "endpoint": "https://my-resource.cognitiveservices.azure.com", "default": "model-a", "deployments": [{"name": "model-a"}]}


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

    def metadata(self, tool: str, replies: dict[str, object]) -> None:
        fixture = self.logs.parent / f"{tool}-metadata.json"
        fixture.write_text(json.dumps(replies), encoding="utf-8")
        self.fake(**{f"{tool.upper()}_METADATA": str(fixture)})

    def requests(self, tool: str) -> list[dict[str, Any]]:
        return self.calls(f"{tool}.requests")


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


@pytest.mark.integration
def test_limits_returns_rows_per_account_in_requested_order(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    reports = limits(bench.home, ["copilot-a", "claude-a"])
    assert [(item.account, item.tool) for item in reports] == [("copilot-a", "copilot"), ("claude-a", "claude")]
    assert all(item.reason == "check failed" for item in reports)
    assert [len(bench.calls(name)) for name in ("claude", "codex", "copilot", "az")] == [1, 0, 1, 0]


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


@pytest.mark.integration
@pytest.mark.parametrize(("environment", "value"), [("LEGION_ROLE", "member"), ("LEGION_TASK", "task.md")])
def test_bare_text_cli_lists_every_account_in_any_role(bench: Bench, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], environment: str, value: str) -> None:
    write_settings(bench.home, ACCOUNTS)
    monkeypatch.setenv(environment, value)
    assert run(["--home", str(bench.home), "limits"]) == 0
    output = capsys.readouterr().out
    assert "claude-a" in output
    assert "copilot-a" in output


@pytest.mark.integration
def test_cli_limits_json_repeatable_id(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    expected = limits(bench.home, ["copilot-a", "claude-a"])
    assert run(["--home", str(bench.home), "limits", "--id", "copilot-a", "--id", "claude-a", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == [item.model_dump(mode="json") for item in expected]
    assert [len(bench.calls(name)) for name in ("claude", "codex", "copilot", "az")] == [2, 0, 2, 0]


@pytest.mark.integration
def test_cli_repeated_account_gets_one_check(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits", "--id", "codex-a", "--id", "codex-a", "--json"]) == 0
    first, second = json.loads(capsys.readouterr().out)
    assert first == second
    assert len(bench.calls("codex")) == 1


def test_cli_limits_help_describes_metadata_read(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["limits", "--help"]) == 0
    output = " ".join(capsys.readouterr().out.split())
    for text in (
        "quota",
        "without a model turn",
        "five seconds per account",
        "--id",
        "--json",
        "bare text call selects all accounts",
        "MCP tool require explicit",
    ):
        assert text in output
    assert "--ping" not in output
    assert "--timeout" not in output


def assert_disposable_folder(folder: str) -> None:
    assert Path(folder).name.startswith("legion-limits-")
    assert same_path(resolve_directory(Path(folder).parent), resolve_directory(Path(tempfile.gettempdir())))
    assert not Path(folder).exists()


@pytest.mark.integration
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
        "limit_id": None,
        "window_role": None,
        "window_minutes": None,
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


def test_account_folder_starts_at_the_home_root(tmp_path: Path) -> None:
    assert same_path(resolve_directory(home_path("~/.legion/agents/codex-a", tmp_path)), resolve_directory(tmp_path / ".legion/agents/codex-a"))
    assert same_path(resolve_directory(home_path("~\\agents", tmp_path)), resolve_directory(tmp_path / "agents"))
    assert same_path(resolve_directory(home_path(str(tmp_path / "elsewhere"), tmp_path)), resolve_directory(tmp_path / "elsewhere"))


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

CODEX_ACCOUNT = {"result": {"account": {"type": "chatgpt", "email": "member@example.test", "planType": "plus"}}}
COPILOT_AUTH = {"result": {"isAuthenticated": True, "authType": "oauth", "login": "sample-user"}}
CLAUDE_ACCOUNT = {"subtype": "success", "response": {"account": {"email": "member@example.test", "subscriptionType": "pro"}}}


def codex_replies(reply: object, *, account: object = CODEX_ACCOUNT) -> dict[str, object]:
    return {"initialize": {"result": {"userAgent": "fake"}}, "account/read": account, "account/rateLimits/read": reply}


def claude_usage_replies(observed: float) -> dict[str, object]:
    reset = datetime.fromtimestamp(observed, UTC) + timedelta(hours=1)
    return {
        "initialize": CLAUDE_ACCOUNT,
        "get_usage": {
            "subtype": "success",
            "response": {
                "observed_at": observed,
                "five_hour": {"utilization": 69, "resets_at": reset.isoformat()},
                "seven_day_sonnet": {"utilization": 0.4, "resets_at": reset.isoformat()},
            },
        },
    }


def explicit_limits(bench: Bench, capsys: pytest.CaptureFixture[str], account: str) -> dict[str, Any]:
    assert run(["--home", str(bench.home), "limits", "--id", account, "--json"]) == 0
    output = capsys.readouterr()
    [result] = json.loads(output.out)
    assert "member@example.test" not in output.out + output.err
    assert "sample-user" not in output.out + output.err
    assert "private diagnostic" not in output.out + output.err
    return result


@pytest.mark.integration
@pytest.mark.parametrize("legacy", [False, True])
def test_explicit_codex_reads_metadata_only(bench: Bench, capsys: pytest.CaptureFixture[str], legacy: bool) -> None:
    write_settings(bench.home, ACCOUNTS)
    reset = int(time.time()) + 600
    window = {"usedPercent": 12, "windowDurationMins": 300, "resetsAt": reset}
    bucket = {"limitId": "codex", "primary": window, "secondary": window | {"usedPercent": 40, "windowDurationMins": 10080}}
    data = {"rateLimits": bucket}
    if not legacy:
        data["rateLimits"] = {"primary": window | {"usedPercent": 99}}
        data["rateLimitsByLimitId"] = {"codex": bucket, "fast": {"primary": window | {"usedPercent": 75}}}
    observed = time.time() - 61
    bench.metadata("codex", codex_replies({"result": data | {"observedAt": observed}}))
    bench.monkeypatch.setenv("OPENAI_API_KEY", "ambient-decoy")
    result = explicit_limits(bench, capsys, "codex-a")
    assert result["state"] == "current"
    assert result["observed_at"] == observed
    assert [(row["limit_id"], row["window"], row["window_role"], row["window_minutes"], row["left"]) for row in result["rows"]] == [
        ("codex", "5h", "primary", 300, "88%"),
        ("codex", "7d", "secondary", 10080, "60%"),
        *([] if legacy else [("fast", "5h", "primary", 300, "25%")]),
    ]
    assert datetime.fromisoformat(result["rows"][0]["reset_at"]).timestamp() == reset
    requests = bench.requests("codex")
    assert [request["method"] for request in requests] == ["initialize", "initialized", "account/read", "account/rateLimits/read"]
    assert requests[1] == {"method": "initialized"}
    assert requests[2]["params"] == {"refreshToken": False}
    assert requests[3] == {"id": 3, "method": "account/rateLimits/read"}
    [call] = bench.calls("codex")
    assert call["arguments"] == ["app-server", "--listen", "stdio://"]
    assert call["ambient_auth"] == []
    assert same_path(resolve_directory(Path(call["config"]["CODEX_HOME"])), resolve_directory(bench.config("codex-a")))
    assert_disposable_folder(call["folder"])
    assert process_started_at(call["pid"]) is None
    assert bench.calls("git") == []


@pytest.mark.integration
@pytest.mark.parametrize(("used", "age", "blocked"), [(100, 15, True), (99.6, 15, False), (100, 300, False)])
def test_explicit_codex_blocks_only_on_fresh_exhaustion(bench: Bench, capsys: pytest.CaptureFixture[str], used: float, age: int, blocked: bool) -> None:
    write_settings(bench.home, ACCOUNTS)
    observed = time.time() - age
    reset = int(time.time()) + 600
    bench.metadata(
        "codex",
        codex_replies(
            {
                "result": {
                    "observedAt": observed,
                    "rateLimits": {
                        "primary": {"usedPercent": used, "resetsAt": reset},
                        "secondary": {"usedPercent": 20, "resetsAt": reset + 30},
                    },
                }
            }
        ),
    )
    result = explicit_limits(bench, capsys, "codex-a")
    assert (result["reset_at"] is not None) == blocked
    assert active_block(bench.home, Agent.model_validate(ACCOUNTS[1])) == (datetime.fromtimestamp(reset, UTC) if blocked else None)
    if age >= 300:
        assert (result["state"], result["observed_at"], result["rows"][0]["last_seen_left"]) == ("historical", observed, "0%")


@pytest.mark.integration
@pytest.mark.parametrize(
    ("entitlement", "overage", "remaining", "blocked", "status"),
    [
        (300, False, 0, True, None),
        (300, False, 0.4, False, "unknown"),
        (-1, False, 0, False, "unlimited"),
        (300, True, 0, False, "overage enabled"),
        (None, False, 0, False, "entitlement unknown"),
    ],
)
def test_explicit_copilot_reads_quota_without_session(
    bench: Bench,
    capsys: pytest.CaptureFixture[str],
    entitlement: int | None,
    overage: bool,
    remaining: float,
    blocked: bool,
    status: str | None,
) -> None:
    write_settings(bench.home, ACCOUNTS)
    reset = datetime.now(UTC) + timedelta(hours=1)
    bench.monkeypatch.setenv("GH_TOKEN", "ambient-decoy")
    bench.metadata(
        "copilot",
        {
            "auth.getStatus": COPILOT_AUTH,
            "account.getQuota": {
                "result": {
                    "quotaSnapshots": {
                        "premium_interactions": {
                            "entitlement": entitlement,
                            "overageAllowed": overage,
                            "remainingPercentage": remaining,
                            "resetDate": reset.isoformat(),
                        }
                    }
                }
            },
        },
    )
    result = explicit_limits(bench, capsys, "copilot-a")
    account = Agent.model_validate(ACCOUNTS[2])
    assert active_block(bench.home, account) == (reset if blocked else None)
    if status:
        assert result["rows"][0]["status"] == status
        assert result["rows"][0]["left"] == ("unknown" if entitlement == -1 else "0%")
    assert [request["method"] for request in bench.requests("copilot")] == ["auth.getStatus", "account.getQuota"]
    assert bench.requests("copilot")[1]["params"] == {}
    [call] = bench.calls("copilot")
    assert call["arguments"] == ["--headless", "--no-auto-update", "--stdio"]
    assert same_path(resolve_directory(Path(call["config"]["COPILOT_HOME"])), resolve_directory(bench.config("copilot-a")))
    assert call["ambient_auth"] == []
    assert same_path(resolve_directory(Path(call["gh_config"])), resolve_directory(Path(call["folder"])))
    assert_disposable_folder(call["folder"])
    assert process_started_at(call["pid"]) is None


@pytest.mark.integration
@pytest.mark.parametrize(
    "reply",
    [
        {"subtype": "error", "error": "unsupported"},
        {"subtype": "success", "response": {"five_hour": {"utilization": 99}, "cached": True}},
        {"subtype": "success", "response": {"five_hour": {"utilization": 5}, "observed_at": 1600000000}},
    ],
)
def test_explicit_claude_unavailable_usage_preserves_original_observation(bench: Bench, capsys: pytest.CaptureFixture[str], reply: dict[str, object]) -> None:
    write_settings(bench.home, ACCOUNTS)
    observed = time.time() - 60
    path = stored_reading(bench.home, "claude-a", {"observed_at": observed, "rows": [{"used": "50%"}]})
    before = path.read_bytes()
    bench.monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "ambient-decoy")
    bench.metadata("claude", {"initialize": CLAUDE_ACCOUNT, "get_usage": reply})
    result = explicit_limits(bench, capsys, "claude-a")
    assert result["state"] == "historical"
    assert result["observed_at"] == observed
    assert result["rows"][0]["last_seen_left"] == "50%"
    assert path.read_bytes() == before
    assert [request["request"] for request in bench.requests("claude")] == [{"subtype": "initialize", "hooks": {}}, {"subtype": "get_usage"}]
    [call] = bench.calls("claude")
    assert call["arguments"] == ["--print", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence"]
    assert same_path(resolve_directory(Path(call["config"]["CLAUDE_CONFIG_DIR"])), resolve_directory(bench.config("claude-a")))
    assert call["ambient_auth"] == []
    assert_disposable_folder(call["folder"])
    assert process_started_at(call["pid"]) is None


@pytest.mark.integration
def test_explicit_claude_reads_dated_usage_with_registered_command(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    own = bench.path.parent / "own"
    own.mkdir()
    command = write_executable(own, "claude", {"LEGION_FAKE_LOG": str(own)})
    write_settings(bench.home, [{**ACCOUNTS[0], "command": str(command)}])
    bench.monkeypatch.setenv("TELEGRAM_STATE_DIR", str(bench.home / "decoy"))
    bench.monkeypatch.setenv("telegram_bot_token", "123:decoy")
    observed = time.time() - 61
    bench.metadata("claude", claude_usage_replies(observed))
    result = explicit_limits(bench, capsys, "claude-a")
    assert result["observed_at"] == observed
    assert [(row["window"], row["left"]) for row in result["rows"]] == [("five_hour", "31%"), ("seven_day_sonnet", "100%")]
    assert bench.calls("claude") == []
    [call] = [json.loads(line) for line in (own / "claude.jsonl").read_text(encoding="utf-8").splitlines()]
    assert same_path(resolve_directory(Path(call["config"]["CLAUDE_CONFIG_DIR"])), resolve_directory(bench.config("claude-a")))
    assert call["telegram"] == [str(bench.home / ".legion/channels/telegram/.none"), False]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ("bogus-json", "check failed"),
        ({"error": {"code": -32000, "data": {"status": 401}}}, "check unauthorized"),
        ({"error": {"code": 403, "message": "private diagnostic"}}, "check unauthorized"),
        ({"result": {"rateLimits": []}}, "no limit readout"),
        ("X" * (257 * 1024), "check failed"),
    ],
)
def test_explicit_failed_reply_leaves_history_unchanged(bench: Bench, capsys: pytest.CaptureFixture[str], reply: object, reason: str) -> None:
    write_settings(bench.home, ACCOUNTS)
    observed = time.time() - 60
    path = stored_reading(bench.home, "codex-a", {"observed_at": observed, "rows": [{"used": "50%"}]})
    before = path.read_bytes()
    bench.metadata("codex", codex_replies(reply))
    result = explicit_limits(bench, capsys, "codex-a")
    assert (result["state"], result["reason"], result["observed_at"]) == ("historical", reason, observed)
    assert result["rows"][0]["left"] == "unknown"
    assert path.read_bytes() == before


@pytest.mark.integration
@pytest.mark.parametrize("account", [None, {"type": "chatgpt"}, {"type": "apiKey"}])
def test_explicit_codex_does_not_read_quota_without_bound_identity(bench: Bench, capsys: pytest.CaptureFixture[str], account: object) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.metadata("codex", codex_replies({}, account={"result": {"account": account}}))
    assert explicit_limits(bench, capsys, "codex-a")["reason"] == "account identity unavailable"
    assert [request["method"] for request in bench.requests("codex")] == ["initialize", "initialized", "account/read"]


@pytest.mark.integration
def test_explicit_copilot_does_not_use_fallback_identity(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.metadata("copilot", {"auth.getStatus": {"result": {"isAuthenticated": True, "authType": "gh-cli", "login": "sample-user"}}})
    assert explicit_limits(bench, capsys, "copilot-a")["reason"] == "account identity unavailable"
    assert [request["method"] for request in bench.requests("copilot")] == ["auth.getStatus"]


@pytest.mark.integration
def test_explicit_provider_backoff_is_separate_from_usage(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    now = time.time()
    bench.monkeypatch.setattr(time, "time", lambda: now)
    observed = now - 60
    path = stored_reading(bench.home, "codex-a", {"observed_at": observed, "rows": [{"used": "50%"}]})
    before = path.read_bytes()
    bench.metadata("codex", codex_replies({"error": {"code": 429, "data": {"headers": {"Retry-After": "30"}}}}))
    for _ in range(2):
        result = explicit_limits(bench, capsys, "codex-a")
        assert (result["reason"], result["observed_at"], result["reset_at"]) == ("check throttled", observed, None)
        assert path.read_bytes() == before
    assert len(bench.calls("codex")) == 1
    now += 30
    assert explicit_limits(bench, capsys, "codex-a")["reason"] == "check throttled"
    assert len(bench.calls("codex")) == 2


@pytest.mark.integration
def test_explicit_metadata_timeout_ends_process_tree(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    observed = time.time() - 60
    path = stored_reading(bench.home, "codex-a", {"observed_at": observed, "rows": [{"used": "50%"}]})
    before = path.read_bytes()
    bench.metadata("codex", codex_replies("hang"))
    start = time.monotonic()
    result = explicit_limits(bench, capsys, "codex-a")
    assert (result["reason"], result["state"], result["observed_at"]) == ("check timed out", "historical", observed)
    assert path.read_bytes() == before
    assert 4.5 <= time.monotonic() - start < 6.5
    [call] = bench.calls("codex")
    assert process_started_at(call["pid"]) is None
    assert process_started_at(wait_for_fixture_pid(bench.logs / "grandchild.pid")) is None
    assert_disposable_folder(call["folder"])


def wait_for_fixture_pid(path: Path) -> int:
    assert path.with_suffix(".ready").exists()
    return int(path.read_text(encoding="utf-8"))


def test_explicit_foundry_and_guest_do_not_launch_any_client(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    guest = {**ACCOUNTS[1], "id": "codex-guest", "guest": True, "configDir": "~/.legion/agents/codex-guest"}
    write_settings(bench.home, [ACCOUNTS[3], guest])
    foundry = explicit_limits(bench, capsys, "foundry-a")
    assert foundry["rows"][0]["status"] == "pay per use · current deployment headroom unknown"
    assert explicit_limits(bench, capsys, "codex-guest")["reason"] == "guest check unavailable"
    reset = datetime.now(UTC) + timedelta(hours=1)
    assert record_hit(bench.home, Agent.model_validate(guest), time.time(), reset)
    blocked = explicit_limits(bench, capsys, "codex-guest")
    assert blocked["reason"] == "guest check unavailable"
    assert datetime.fromisoformat(blocked["reset_at"]) == reset
    assert not list(bench.logs.iterdir())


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
def test_limits_snapshot_keeps_original_age_and_historical_percent(bench: Bench, age: int | None, state: str, left: str, message: str) -> None:
    write_settings(bench.home, ACCOUNTS)
    now = time.time()
    bench.monkeypatch.setattr(time, "time", lambda: now)
    observed = now - age if age is not None else None
    reading = {"observed_at": observed} if observed is not None else {}
    path = stored_reading(bench.home, "codex-a", {**reading, "rows": [{"window": "5h", "used": "50%"}]})
    before = path.read_bytes()
    report = account_snapshot(bench.home, Agent.model_validate(ACCOUNTS[1]))
    assert any(message in line for line in report_lines([report]))
    result = report.model_dump(mode="json")
    [row] = result["rows"]
    assert (result["state"], result["observed_at"], row["left"]) == (state, observed, left)
    assert row.get("last_seen_left") == ("50%" if state == "historical" else None)
    assert path.read_bytes() == before
    assert not list(bench.logs.iterdir())


@pytest.mark.integration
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
    args = ["--home", str(bench.home), "limits", "--id", "claude-a"]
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


@pytest.mark.integration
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


def test_a_later_shorter_or_equal_hit_keeps_the_latest_reset(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    account = Agent.model_validate(ACCOUNTS[1])
    now = datetime.now(UTC)
    long_reset, short_reset = now + timedelta(hours=2), now + timedelta(hours=1)
    assert record_hit(bench.home, account, now.timestamp() - 300, long_reset)
    assert record_hit(bench.home, account, now.timestamp() - 200, long_reset)
    assert record_hit(bench.home, account, now.timestamp() - 100, short_reset)
    assert active_block(bench.home, account, now=short_reset.timestamp()) == long_reset
    held = snapshot(bench.home, account, now=now.timestamp())
    assert (held.reset_at, held.observed_at) == (long_reset, now.timestamp() - 200)
    after = snapshot(bench.home, account, now=long_reset.timestamp())
    assert (after.state, after.observed_at, after.rows[0].status) == ("unknown", now.timestamp() - 100, "unknown")


@pytest.mark.integration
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


@pytest.mark.integration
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


@pytest.mark.integration
def test_bare_limits_reads_all_subscription_accounts(bench: Bench, capfd: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits"]) == 0
    captured = capfd.readouterr()
    assert "Running" in captured.out
    assert "pay per use · current deployment headroom unknown" in captured.out
    assert "unknown" in captured.out
    assert all(account["id"] in captured.out for account in ACCOUNTS)
    assert "Checking limits for codex-a" in captured.err
    assert [len(bench.calls(name)) for name in ("claude", "codex", "copilot", "az", "git")] == [1, 1, 1, 0, 0]


@pytest.mark.integration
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


@pytest.mark.integration
def test_account_rename_moves_its_saved_limits_reading(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.metadata("claude", claude_usage_replies(time.time() - 60))
    before = explicit_limits(bench, capsys, "claude-a")
    command = ["--home", str(bench.home)]
    assert run([*command, "account", "rename", "--id", "claude-a", "--new-id", "claude-b"]) == 0
    capsys.readouterr()
    bench.metadata("claude", {"initialize": CLAUDE_ACCOUNT, "get_usage": {"subtype": "error", "error": "unsupported"}})
    after = explicit_limits(bench, capsys, "claude-b")
    assert after["observed_at"] == before["observed_at"]
    assert after["rows"][0]["last_seen_left"] == "31%"
    calls = bench.calls("claude")
    assert len(calls) == 2
    expected = resolve_directory(bench.config("claude-a"))
    assert all(same_path(resolve_directory(Path(call["config"]["CLAUDE_CONFIG_DIR"])), expected) for call in calls)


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


@pytest.mark.integration
def test_codex_member_caches_only_its_session(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    bench.fake(CODEX_SESSION=str(FIXTURES / "codex-session.jsonl"), SESSION_ID=SESSION_ID, CONCURRENT="1")
    result = member_run(bench, "codex", "exec", "-")
    assert result.returncode == 0, result.stderr
    reading = snapshot(bench.home, Agent.model_validate(ACCOUNTS[1]))
    assert [row.left for row in reading.rows] == ["88%", "60%"]
    assert [call["arguments"] for call in bench.calls("codex")] == [["exec", "-"]]
    assert bench.calls("git") == []


@pytest.mark.integration
@pytest.mark.parametrize("unified_windows", [True, False], ids=["unified-windows", "single-window"])
def test_claude_member_stream_leaves_readable_fallback_and_limits(bench: Bench, tmp_path: Path, unified_windows: bool) -> None:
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
    assert snapshot(bench.home, Agent.model_validate(ACCOUNTS[0])).rows[0].left == "31%"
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


@pytest.mark.parametrize("words", [["claude-a"], ["--id", "claude-a", "codex-a"], ["--yes"], ["--ping"], ["--timeout", "8"]], ids=["positional id", "extra positional", "a flag", "ping", "timeout"])
def test_limits_takes_at_most_one_named_account_and_no_other_flags(bench: Bench, words: list[str]) -> None:
    write_settings(bench.home, ACCOUNTS)
    assert run(["--home", str(bench.home), "limits", *words]) == 2
    assert bench.calls("claude") == []


# A line whose shape does not match is skipped like unreadable JSON; the last readable event still counts.
def test_claude_skips_an_event_of_the_wrong_shape() -> None:
    good = (FIXTURES / "claude-stream.jsonl").read_text(encoding="utf-8")
    wrong = json.dumps({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"five_hour": {"utilization": "high", "resetsAt": "tomorrow"}}}})
    stream = claude.ClaudeStream()
    stream.read((good + wrong + "\n").encode("utf-8").splitlines())
    assert stream.reading is not None
    assert [(row.window, row.used) for row in stream.reading[0]] == [("five_hour", "69%"), ("seven_day", "55%")]
    invalid = claude.ClaudeStream()
    invalid.read([wrong.encode("utf-8")])
    assert invalid.reading is None


def test_codex_skips_limits_of_the_wrong_shape(tmp_path: Path) -> None:
    started = datetime.now(UTC)
    path = codex_session(tmp_path)
    metadata = path.read_text(encoding="utf-8").splitlines()[0]
    wrong = json.dumps({"timestamp": datetime.now(UTC).isoformat(), "payload": {"rate_limits": {"primary": {"used_percent": "lots", "resets_at": "soon"}}}})
    path.write_text(metadata + "\n" + wrong + "\n", encoding="utf-8")
    assert codex.member_reading(tmp_path, SESSION_ID, started) is None


REMOTE_ACCOUNTS = [{"id": "claude-remote", "tool": "claude", "worker": "build-box"}, {"id": "claude-second", "tool": "claude", "worker": "build-box"}]


def write_remote_settings(home: Path, identity: str) -> None:
    file = home / ".legion" / "configuration" / "personalisation.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"schemaVersion": 1, "agents": REMOTE_ACCOUNTS, "channels": [], "workers": [{"id": "build-box", "identity": identity}]}), encoding="utf-8")


def test_remote_limits_evidence_belongs_to_the_worker_identity_the_account_and_the_tool(bench: Bench) -> None:
    first, second = (Agent.model_validate(account) for account in REMOTE_ACCOUNTS)
    write_remote_settings(bench.home, "a" * 32)
    first_reset = datetime.now(UTC) + timedelta(hours=1)
    assert record_hit(bench.home, first, time.time(), first_reset)
    assert active_block(bench.home, first) == first_reset
    # Another account on the same worker has no evidence of its own yet.
    assert active_block(bench.home, second) is None
    # An alias pointed at another machine starts clean, and its evidence never replaces the first machine's.
    write_remote_settings(bench.home, "b" * 32)
    assert active_block(bench.home, first) is None
    other_reset = datetime.now(UTC) + timedelta(hours=3)
    assert record_hit(bench.home, first, time.time(), other_reset)
    assert active_block(bench.home, first) == other_reset
    write_remote_settings(bench.home, "a" * 32)
    assert active_block(bench.home, first) == first_reset


def test_a_local_reading_saved_before_workers_existed_stays_valid(bench: Bench) -> None:
    write_settings(bench.home, ACCOUNTS)
    agent = Agent.model_validate(ACCOUNTS[1])
    folder = os.path.normcase(str(resolve_directory(home_path(agent.config_dir, bench.home))))
    # The binding as it was computed before the worker field existed.
    old = json.dumps({"tool": "codex", "config_dir": folder, "command": None, "provider": None, "guest": None}, separators=(",", ":"), ensure_ascii=False)
    binding = hashlib.sha256(old.encode()).hexdigest()
    reset = datetime.now(UTC) + timedelta(hours=1)
    stored_reading(bench.home, "codex-a", {"observed_at": time.time(), "rows": [], "binding": binding, "block": {"observed_at": time.time(), "reset_at": reset.isoformat()}})
    assert active_block(bench.home, agent) == reset


@pytest.mark.parametrize(("reason", "expected"), [(None, "worker unreachable"), ("check failed", "check failed")])
def test_a_remote_account_without_a_probe_returns_saved_evidence_with_the_callers_reason(bench: Bench, reason: Any, expected: str) -> None:
    agent = Agent.model_validate(REMOTE_ACCOUNTS[0])
    write_remote_settings(bench.home, "a" * 32)
    reset = datetime.now(UTC) + timedelta(hours=1)
    assert record_hit(bench.home, agent, time.time(), reset)
    result = check_account(bench.home, agent, unavailable=reason)
    assert result.reason == expected
    assert result.reset_at == reset
    assert not list(bench.logs.iterdir())
