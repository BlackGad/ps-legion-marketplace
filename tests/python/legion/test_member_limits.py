import json
import runpy
import subprocess
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
from pydantic import ValidationError

from legion.core import _exchange_archive, _settings_io
from legion.core._home import resolve_directory
from legion.core._settings_models import PersonalisationSettings
from legion.services.dispatch._member_places import package_caches, writable_places
from legion.services.runs._named_run import Launch, commit_changes


@pytest.mark.parametrize("resume", [None, "fixture-session"])
@pytest.mark.parametrize(("mode", "placement"), [pytest.param("Full access", "local"), pytest.param("Limited", "local"), pytest.param("Limited", "other")])
@pytest.mark.parametrize("run", ["C:/runs/space and é", "/Users/owner/runs/space and é", "/home/owner/runs/space and é"])
@pytest.mark.parametrize("tool", ["codex", "claude", "copilot"])
def test_start_words(tool: str, run: str, mode: str, placement: str, resume: str | None) -> None:
    skill = Path(__file__).resolve().parents[3] / f"plugins/legion/skills/legion-{tool}/member.py"
    code = runpy.run_path(str(skill))
    windows = not run.startswith("/")
    folder = PureWindowsPath(run) if windows else PurePosixPath(run)
    roots = [str(folder / name) for name in ["repo", "out", "tmp"]]
    readable = [str(folder.parent / "uv python")]
    answer = code["start"](
        {"run": run, "model": "some-model", "resume": resume, "writable": roots if placement == "local" else None, "readable": readable if placement == "local" else None},
        code["MemberOptions"](mode=mode),
    )
    args = answer["args"]
    limited = mode == "Limited" and placement == "local"
    assert answer.get("limited", False) is limited
    assert answer.get("session") == (args[0].split("=", 1)[1] if tool == "copilot" and resume is None else resume)
    if tool == "copilot":
        assert args[0].startswith("--resume=" if resume else "--session-id=")
        assert args[1:4] == ["--model", "some-model", "-p"]
        assert str(folder / "brief.md") in args[4]
        assert args[4].startswith("This reopened session") == (resume is not None)
        assert args[5:8] == ["-s", "--allow-all-tools", "--deny-tool=shell(git push)"]
        assert args[-2:] == ["--disable-mcp-server", "legion"]
        assert args[8:-2] == (["--sandbox", "--no-ask-user"] if limited else []) + [f"--add-dir={path}" for path in [run, *([*roots, *readable] if limited else [])]]
        assert "check" not in answer
        return
    if tool == "claude":
        assert args[:6] == ["-p", "--model", "some-model", "--permission-mode", "bypassPermissions", "--strict-mcp-config"]
        rest = args[6:]
        if limited:
            assert rest[0] == "--settings"
            settings = json.loads(rest[1])
            git = "//c/runs/space and é/repo/.git" if windows else f"/{run}/repo/.git"
            deny = [f"Edit({git}/**)"] if windows else [f"Edit({git}/config)", f"Edit({git}/hooks/**)"]
            assert settings["permissions"] == {"blockWritesOutsideWorkingDirectories": True, "deny": deny}
            if windows:
                assert "sandbox" not in settings
            else:
                assert settings["sandbox"] == {
                    "enabled": True,
                    "failIfUnavailable": True,
                    "allowUnsandboxedCommands": False,
                    "autoAllowBashIfSandboxed": True,
                    "filesystem": {"allowWrite": roots},
                    "network": {"allowLocalBinding": True},
                }
            assert rest[2:8] == ["--add-dir", roots[0], "--add-dir", roots[1], "--add-dir", roots[2]]
            rest = rest[8:]
        assert rest == ["--output-format", "stream-json", "--verbose", *(["--resume", resume] if resume else [])]
        assert answer.get("minimum_version") == ("2.1.314" if limited else None)
        assert "check" not in answer
        return
    prefix = ["-c", 'mcp_servers.legion.command="legion"', "-c", 'mcp_servers.legion.args=["mcp"]', "-c", "mcp_servers.legion.enabled=false"]
    rights = ["--dangerously-bypass-approvals-and-sandbox"]
    if limited:
        rights = []
        codex_roots = [PureWindowsPath(path).as_posix() for path in roots] if windows else roots
        prefix += [
            "-c",
            'sandbox_mode="workspace-write"',
            "-c",
            'approval_policy="never"',
            "-c",
            'windows.sandbox="mxc"' if windows else "sandbox_workspace_write.exclude_slash_tmp=true",
            "-c",
            "sandbox_workspace_write.network_access=true",
            "-c",
            f"sandbox_workspace_write.writable_roots={json.dumps(codex_roots, ensure_ascii=False)}",
        ]
        check = answer["check"]
        assert check[: len(prefix) + 2] == [*prefix, "sandbox", "--"]
        command = check[len(prefix) + 2 :]
        if windows:
            assert PureWindowsPath(command[0]).name == "cmd.exe"
            assert command[1:] == ["/d", "/c", "exit", "0"]
        else:
            assert command == ["/usr/bin/true"]
    else:
        assert "check" not in answer
    last = str(folder / "out" / "report.md.last.md")
    if resume:
        assert args == [*prefix, "exec", "resume", "-m", "some-model", *rights, "-o", last, resume, "-"]
    else:
        assert args == [*prefix, "exec", "-m", "some-model", *rights, "-C", str(folder / "repo"), "-o", last, "-"]


@pytest.mark.parametrize("mode", [None, "Full access", "Limited"])
def test_member_modes_are_valid_settings(mode: str | None) -> None:
    data = json.loads(_settings_io.EMPTY)
    if mode is not None:
        data.update(member_mode=mode, tool_options={"member": {"fixture": {"mode": mode}}})
    assert PersonalisationSettings.model_validate(data).member_mode == mode


@pytest.mark.parametrize("value", ["unrestricted", True, None])
@pytest.mark.parametrize("field", ["member_mode", "tool_options"])
def test_wrong_member_mode_is_a_settings_error(field: str, value: object) -> None:
    data = json.loads(_settings_io.EMPTY)
    data[field] = value if field == "member_mode" else {"member": {"fixture": {"mode": value}}}
    with pytest.raises(ValidationError, match=field):
        PersonalisationSettings.model_validate(data)


@pytest.mark.parametrize(("platform", "xdg"), [("win32", True), ("linux", True), ("darwin", False)])
def test_places_include_existing_caches_and_match_the_environment(tmp_path: Path, platform: str, xdg: bool) -> None:
    home = tmp_path / "owner"
    run = tmp_path / "run"
    local = tmp_path / "local data"
    custom = tmp_path / "custom uv"
    packages = home / ".nuget" / "packages"
    data = local if xdg else home / ".local/share"
    nuget = data / "NuGet"
    http = nuget / ("v3-cache" if platform == "win32" else "http-cache")
    plugins = nuget / ("plugins-cache" if platform == "win32" else "plugin-cache")
    npm = local / "npm-cache" if platform == "win32" else home / ".npm"
    uv = local / "uv/cache" if platform == "win32" else local / "uv"
    python = data / "uv/python"
    for path in [packages, http, plugins, custom, npm, uv, python]:
        path.mkdir(parents=True)
    environment = {"LOCALAPPDATA": str(local), "APPDATA": str(local), "XDG_CACHE_HOME": str(local)}
    if xdg:
        environment["XDG_DATA_HOME"] = str(local)
    caches = package_caches(home, {**environment, "UV_CACHE_DIR": str(custom), "npm_config_cache": str(local / "missing")}, protected=[run], platform=platform)
    assert caches == {
        "NUGET_PACKAGES": str(resolve_directory(packages)),
        "NUGET_HTTP_CACHE_PATH": str(resolve_directory(http)),
        "NUGET_PLUGINS_CACHE_PATH": str(resolve_directory(plugins)),
        "npm_config_cache": None,
        "UV_CACHE_DIR": str(resolve_directory(custom)),
        "UV_PYTHON_INSTALL_DIR": str(resolve_directory(python)),
    }
    assert writable_places(run, caches) == [str(run / "repo"), str(run / "out"), str(run / "tmp"), *[str(resolve_directory(path)) for path in [packages, http, plugins, custom]]]
    defaults = package_caches(home, environment, protected=[run], platform=platform)
    assert defaults["npm_config_cache"] == str(resolve_directory(npm))
    assert defaults["UV_CACHE_DIR"] == str(resolve_directory(uv))
    assert defaults["UV_PYTHON_INSTALL_DIR"] == str(resolve_directory(python))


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
    launch = Launch.model_validate_json(json.dumps({"args": [], "stdin": True, "mode": mode, "author": ["Fixture", "fixture@example.invalid"], "commit_title": "Fixture task"}))
    admitted = git(repo, "rev-parse", "HEAD", stdout=subprocess.PIPE).stdout.decode().strip()
    assert commit_changes(tmp_path, launch, admitted) is None
    assert git(repo, "log", "-1", "--format=%s", stdout=subprocess.PIPE).stdout.decode().strip() == (expected or "Initial")
    assert git(repo, "ls-tree", "--name-only", "HEAD", stdout=subprocess.PIPE).stdout.decode().splitlines() == ([".gitignore", "result.txt"] if expected else [".gitignore"])
    assert git(repo, "log", "-1", "--format=%an <%ae>", stdout=subprocess.PIPE).stdout.decode().strip() == "Fixture <fixture@example.invalid>"


@pytest.mark.integration
@pytest.mark.parametrize("change", ["new gitlink", "untracked nested repo", "existing gitlink", "filter config", "config include"])
def test_limited_commit_checks_checkout_before_staging(tmp_path: Path, change: str) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git = _exchange_archive.git
    git(repo, "init", "--quiet", "--template=")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "Initial")
    initial = git(repo, "rev-parse", "HEAD", stdout=subprocess.PIPE).stdout.decode().strip()
    if change.endswith("gitlink"):
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{initial},sub module")
    if change == "existing gitlink":
        git(repo, "commit", "--quiet", "-m", "With submodule")
    if change == "untracked nested repo":
        nested = repo / "nested"
        nested.mkdir()
        git(nested, "init", "--quiet", "--template=")
        git(nested, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--quiet", "--allow-empty", "-m", "Nested")
    if change == "filter config":
        git(repo, "config", "filter.fixture.required", "true")
    if change == "config include":
        git(repo, "config", "include.path", "fixture-config")
    admitted = git(repo, "rev-parse", "HEAD", stdout=subprocess.PIPE).stdout.decode().strip()
    (repo / "result.txt").write_text("Work to keep", encoding="utf-8")
    launch = Launch(args=[], stdin=True, mode="build", author=("Fixture", "fixture@example.invalid"), commit_title="Fixture task")

    reason = commit_changes(tmp_path, launch, admitted)

    if change == "existing gitlink":
        assert reason is None
        assert git(repo, "ls-tree", "--name-only", "HEAD", stdout=subprocess.PIPE).stdout.splitlines() == [b"result.txt", b"sub module"]
        return
    detail = "it adds a nested Git repository" if change in {"new gitlink", "untracked nested repo"} else "its Git configuration can load commands"
    assert reason == f"Could not commit the member's changes because {detail}, so the work was kept at {repo}."
    assert (tmp_path / "keep-checkout").is_file()
    assert (repo / "result.txt").read_text(encoding="utf-8") == "Work to keep"
    assert git(repo, "rev-parse", "HEAD", stdout=subprocess.PIPE).stdout.decode().strip() == admitted
    if change != "untracked nested repo":
        assert b"result.txt" not in git(repo, "ls-files", stdout=subprocess.PIPE).stdout
