import json
import runpy
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from legion.core import _exchange_archive
from legion.core._home import resolve_directory
from legion.core._settings_models import PersonalisationSettings
from legion.core._skill_limits import load_limits
from legion.core._tool_options import read_tool_options
from legion.core._validate import load_tool_descriptor
from legion.services.dispatch._member_places import limited_environment, writable_places
from legion.services.runs._named_run import Launch, commit_changes


@pytest.mark.parametrize("resume", [None, "fixture-session"])
@pytest.mark.parametrize(("mode", "placement"), [pytest.param("Full rights", "local"), pytest.param("Limited", "local"), pytest.param("Limited", "other")])
def test_codex_start_words(mode: str, placement: str, resume: str | None) -> None:
    skill = Path(__file__).resolve().parents[3] / "plugins/legion/skills/legion-codex/member.py"
    code = runpy.run_path(str(skill))
    run = "C:/runs/space and é"
    roots = [f"{run}/{folder}" for folder in ["repo", "out", "tmp"]]
    answer = code["start"](
        {"run": run, "model": "some-model", "resume": resume, "writable": roots if placement == "local" else None},
        code["MemberOptions"](mode=mode),
    )
    args = answer["args"]
    exec_index = args.index("exec")
    assert args[exec_index : exec_index + 3] == (["exec", "resume", "-m"] if resume else ["exec", "-m", "some-model"])
    assert args[-1] == "-"
    assert answer.get("session") == resume
    if mode == "Limited" and placement == "local":
        assert answer["commits"] == "legion"
        assert "--dangerously-bypass-approvals-and-sandbox" not in args
        assert 'sandbox_mode="workspace-write"' in args
        assert 'approval_policy="never"' in args
        assert 'windows.sandbox="mxc"' in args
        assert "sandbox_workspace_write.network_access=true" in args
        assert f"sandbox_workspace_write.writable_roots={json.dumps(roots, ensure_ascii=False)}" in args
    else:
        assert "--dangerously-bypass-approvals-and-sandbox" in args
        assert "commits" not in answer


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_codex_mode_is_offered_only_on_windows(platform: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("legion.core._tool_options.sys", SimpleNamespace(platform=platform))
    tool = load_tool_descriptor("codex")
    assert tool is not None
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [], "channels": [], "tool_options": {"member": {"codex": {"mode": "Limited"}}}})
    options = read_tool_options(settings, tool, "member")
    if platform == "win32":
        assert options is not None
        assert len(options) == 1
        assert options[0].value == "Limited"
        assert options[0].default == "Full rights"
    else:
        assert options == []


def test_places_include_existing_caches_and_match_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("legion.services.dispatch._member_places.sys", SimpleNamespace(platform="win32"))
    home = tmp_path / "owner"
    run = tmp_path / "run"
    local = tmp_path / "local data"
    custom = tmp_path / "custom uv"
    packages = home / ".nuget" / "packages"
    http = local / "NuGet" / "v3-cache"
    plugins = local / "NuGet" / "plugins-cache"
    for path in [packages, http, plugins, custom, local / "npm-cache"]:
        path.mkdir(parents=True)
    environment = limited_environment(run, home, {"LOCALAPPDATA": str(local), "UV_CACHE_DIR": str(custom), "npm_config_cache": str(local / "missing")})
    assert environment == {
        "TEMP": str(run / "tmp"),
        "TMP": str(run / "tmp"),
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "NUGET_PACKAGES": str(resolve_directory(packages)),
        "NUGET_HTTP_CACHE_PATH": str(resolve_directory(http)),
        "NUGET_PLUGINS_CACHE_PATH": str(resolve_directory(plugins)),
        "npm_config_cache": None,
        "UV_CACHE_DIR": str(resolve_directory(custom)),
    }
    assert writable_places(run, environment) == [str(run / "repo"), str(run / "out"), str(run / "tmp"), *[str(resolve_directory(path)) for path in [packages, http, plugins, custom]]]
    defaults = limited_environment(run, home, {"LOCALAPPDATA": str(local)})
    assert defaults["npm_config_cache"] == str(resolve_directory(local / "npm-cache"))
    assert defaults["UV_CACHE_DIR"] is None


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        pytest.param("MXC launcher: failed to create the process security environment", "MXC launcher: failed to create the process security environment"),
        pytest.param("exec-server -32602: native MXC is unavailable on this executor", "exec-server -32602: native MXC is unavailable on this executor"),
        pytest.param("Error: failed to prepare process sandbox: invalid policy", "failed to prepare process sandbox: invalid policy"),
        pytest.param("Access to the path is denied.", None),
    ],
)
def test_codex_reports_sandbox_start_failures_only(line: str, reason: str | None) -> None:
    reader = load_limits("codex")
    assert reader is not None
    assert reader.limited_start_failure(line) == reason


@pytest.mark.parametrize(
    ("mode", "commits", "changed", "message", "expected"),
    [
        pytest.param("build", "legion", True, "Write the fixture\n", "-F"),
        pytest.param("build", "legion", True, None, "Fixture task"),
        pytest.param("build", "legion", True, "  \n", "Fixture task"),
        pytest.param("build", "legion", False, None, None),
        pytest.param("review", "legion", True, None, None),
        pytest.param("build", "member", True, None, None),
    ],
)
def test_commit_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    commits: str,
    changed: bool,
    message: str | None,
    expected: str | None,
) -> None:
    calls = []

    def git(repo: Path, *args: str, **_options: int) -> subprocess.CompletedProcess[bytes]:
        assert repo == tmp_path / "repo"
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, stdout=b"file\0" if changed else b"")

    monkeypatch.setattr(_exchange_archive, "git", git)
    if message is not None:
        (tmp_path / "out").mkdir()
        (tmp_path / "out" / "commit.md").write_text(message, encoding="utf-8")
    launch = Launch.model_validate_json(json.dumps({"args": [], "stdin": True, "mode": mode, "commits": commits, "author": ["Fixture", "fixture@example.invalid"], "commit_title": "Fixture task"}))
    commit_changes(tmp_path, launch)
    if mode == "review" or commits == "member":
        assert calls == []
    else:
        assert calls[:2] == [["add", "--all"], ["diff", "--cached", "--name-only", "-z"]]
        words = ["-F", str(tmp_path / "out" / "commit.md")] if expected == "-F" else ["-m", expected]
        assert calls[2:] == ([["commit", "--quiet", "--no-gpg-sign", *words]] if expected else [])
