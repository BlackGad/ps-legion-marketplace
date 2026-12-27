import json
import runpy
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from legion.core import _exchange_archive
from legion.core._home import resolve_directory
from legion.core._settings_models import PersonalisationSettings
from legion.core._tool_options import read_tool_options
from legion.core._validate import load_tool_descriptor
from legion.services.dispatch._member_places import package_caches, writable_places
from legion.services.runs._named_run import Launch, commit_changes


@pytest.mark.parametrize("resume", [None, "fixture-session"])
@pytest.mark.parametrize(("mode", "placement"), [pytest.param("Full access", "local"), pytest.param("Limited", "local"), pytest.param("Limited", "other")])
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
        assert answer["check"][:exec_index] == args[:exec_index]
        assert answer["check"][exec_index : exec_index + 2] == ["sandbox", "--"]
        assert "--dangerously-bypass-approvals-and-sandbox" not in args
        assert 'sandbox_mode="workspace-write"' in args
        assert 'approval_policy="never"' in args
        assert 'windows.sandbox="mxc"' in args
        assert "sandbox_workspace_write.network_access=true" in args
        assert f"sandbox_workspace_write.writable_roots={json.dumps(roots, ensure_ascii=False)}" in args
    else:
        assert "--dangerously-bypass-approvals-and-sandbox" in args
        assert "commits" not in answer
        assert "check" not in answer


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
        assert options[0].default == "Full access"
    else:
        assert options == []


def test_places_include_existing_caches_and_match_the_environment(tmp_path: Path) -> None:
    home = tmp_path / "owner"
    run = tmp_path / "run"
    local = tmp_path / "local data"
    custom = tmp_path / "custom uv"
    packages = home / ".nuget" / "packages"
    http = local / "NuGet" / "v3-cache"
    plugins = local / "NuGet" / "plugins-cache"
    for path in [packages, http, plugins, custom, local / "npm-cache"]:
        path.mkdir(parents=True)
    caches = package_caches(home, {"LOCALAPPDATA": str(local), "UV_CACHE_DIR": str(custom), "npm_config_cache": str(local / "missing")}, protected=[run])
    assert caches == {
        "NUGET_PACKAGES": str(resolve_directory(packages)),
        "NUGET_HTTP_CACHE_PATH": str(resolve_directory(http)),
        "NUGET_PLUGINS_CACHE_PATH": str(resolve_directory(plugins)),
        "npm_config_cache": None,
        "UV_CACHE_DIR": str(resolve_directory(custom)),
    }
    assert writable_places(run, caches) == [str(run / "repo"), str(run / "out"), str(run / "tmp"), *[str(resolve_directory(path)) for path in [packages, http, plugins, custom]]]
    defaults = package_caches(home, {"LOCALAPPDATA": str(local)}, protected=[run])
    assert defaults["npm_config_cache"] == str(resolve_directory(local / "npm-cache"))
    assert defaults["UV_CACHE_DIR"] is None


def test_unsafe_cache_values_are_missing(tmp_path: Path) -> None:
    home = tmp_path / "owner"
    protected = [tmp_path / name / "protected" for name in ["legion", "accounts", "repo", "run"]]
    for folder in [home, *protected]:
        folder.mkdir(parents=True)
    for path in [Path(), Path(tmp_path.anchor), home, *protected, *(path.parent for path in protected)]:
        caches = package_caches(home, {"UV_CACHE_DIR": str(path)}, protected=protected)
        assert caches["UV_CACHE_DIR"] is None, path


@pytest.mark.integration
@pytest.mark.parametrize("ignored", ["ignored.txt\n", "ignored.txt\n.legion/\n"])
@pytest.mark.parametrize(
    ("mode", "changed", "message", "expected"),
    [
        ("build", True, b"Write the fixture\n", "Write the fixture"),
        ("build", True, None, "Fixture task"),
        ("build", True, b" \n", "Fixture task"),
        ("build", True, "Write the fixture".encode("utf-16"), "Fixture task"),
        ("build", True, b"Commit\x00message", "Fixture task"),
        ("build", False, None, None),
        ("review", True, None, None),
    ],
)
def test_commit_changes(tmp_path: Path, mode: str, changed: bool, message: bytes | None, expected: str | None, ignored: str) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git = _exchange_archive.git
    git(repo, "init", "--quiet", "--template=")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    (repo / ".gitignore").write_text(ignored, encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "--quiet", "-m", "Initial")
    hooks = repo / ".git" / "hooks"
    hooks.mkdir()
    hook = hooks / "pre-commit"
    hook.write_bytes(b"#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    git(repo, "config", "commit.gpgsign", "true")
    git(repo, "config", "user.signingkey", "unavailable-test-key")

    (repo / "ignored.txt").touch()
    (repo / ".legion" / "temp").mkdir(parents=True)
    (repo / ".legion" / "temp" / "scratch.txt").touch()
    if changed:
        (repo / "result.txt").touch()
    if message is not None:
        (tmp_path / "out").mkdir()
        (tmp_path / "out" / "commit.md").write_bytes(message)
    launch = Launch.model_validate_json(json.dumps({"args": [], "stdin": True, "mode": mode, "commits": "legion", "author": ["Fixture", "fixture@example.invalid"], "commit_title": "Fixture task"}))
    commit_changes(tmp_path, launch)
    assert git(repo, "log", "-1", "--format=%s", stdout=subprocess.PIPE).stdout.decode().strip() == (expected or "Initial")
    assert git(repo, "ls-tree", "--name-only", "HEAD", stdout=subprocess.PIPE).stdout.decode().splitlines() == ([".gitignore", "result.txt"] if expected else [".gitignore"])
    assert git(repo, "log", "-1", "--format=%an <%ae>", stdout=subprocess.PIPE).stdout.decode().strip() == "Fixture <fixture@example.invalid>"
