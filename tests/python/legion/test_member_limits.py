import json
import os
import runpy
import shlex
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import pytest
from app_fakes import make_link
from pydantic import ValidationError

from legion.core import _exchange_archive, _settings_io
from legion.core._home import resolve_directory
from legion.core._settings_models import PersonalisationSettings
from legion.services.dispatch._member_places import package_caches, writable_places
from legion.services.runs._named_run import Launch, commit_changes

git = _exchange_archive.git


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


def init_repo(repo: Path) -> None:
    repo.mkdir(parents=True)
    git(repo, "init", "--quiet", "--template=")
    git(repo, "config", "maintenance.auto", "false")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")


def copy_git(repo: Path) -> Path:
    private = repo.parent.with_name("commit-copy")
    shutil.copytree(repo / ".git", private / ".git")
    return private


@pytest.mark.integration
@pytest.mark.skipif(os.name != "nt", reason="Windows junction")
def test_limited_commit_refuses_a_file_through_a_junction(tmp_path: Path) -> None:
    root = tmp_path / "run"
    repo = root / "repo"
    init_repo(repo)
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "Initial")
    private = copy_git(repo)
    outside = tmp_path / "fixture"
    outside.mkdir()
    (outside / "empty.txt").touch()
    make_link(repo / "junction", outside)
    (repo / "result.txt").touch()
    launch = Launch(args=[], stdin=True, mode="build", author=("Fixture", "fixture@example.invalid"), commit_title="Fixture task")

    reason = commit_changes(root, launch, private)

    assert reason is not None
    assert "junction/empty.txt" in reason
    assert "filesystem link" in reason
    assert (root / "keep-checkout").is_file()
    assert (repo / "result.txt").is_file()
    assert git(private, "log", "-1", "--format=%s", stdout=subprocess.PIPE).stdout.strip() == b"Initial"


@pytest.mark.integration
def test_limited_commit_skips_ignored_legion_with_tracked_files(tmp_path: Path) -> None:
    root = tmp_path / "run"
    repo = root / "repo"
    init_repo(repo)
    (repo / ".gitignore").write_bytes(b".legion/\n")
    tracked = repo / ".legion" / "tracked.txt"
    tracked.parent.mkdir()
    tracked.write_bytes(b"admitted\n")
    git(repo, "add", ".gitignore")
    git(repo, "add", "--force", ".legion/tracked.txt")
    git(repo, "commit", "--quiet", "-m", "Initial")
    private = copy_git(repo)
    tracked.write_bytes(b"local change\n")
    (repo / "result.txt").write_bytes(b"work\n")
    launch = Launch(args=[], stdin=True, mode="build", author=("Fixture", "fixture@example.invalid"), commit_title="Fixture task")

    assert commit_changes(root, launch, private) is None
    assert git(private, "show", "HEAD:result.txt", stdout=subprocess.PIPE).stdout == b"work\n"
    assert git(private, "show", "HEAD:.legion/tracked.txt", stdout=subprocess.PIPE).stdout == b"admitted\n"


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
    root = tmp_path / "run"
    repo = root / "repo"
    init_repo(repo)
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
    private = copy_git(repo)

    (repo / "ignored.txt").touch()
    (repo / ".legion" / "temp").mkdir(parents=True)
    (repo / ".legion" / "temp" / "scratch.txt").touch()
    if changed:
        (repo / "result.txt").touch()
    if message is not None:
        (root / "out").mkdir()
        (root / "out" / "commit.md").write_bytes(message)
    launch = Launch.model_validate_json(json.dumps({"args": [], "stdin": True, "mode": mode, "author": ["Fixture", "fixture@example.invalid"], "commit_title": "Fixture task"}))
    assert commit_changes(root, launch, private) is None
    assert git(private, "log", "-1", "--format=%s", stdout=subprocess.PIPE).stdout.decode().strip() == (expected or "Initial")
    assert git(private, "ls-tree", "--name-only", "HEAD", stdout=subprocess.PIPE).stdout.decode().splitlines() == ([".gitignore", "result.txt"] if expected else [".gitignore"])
    assert git(private, "log", "-1", "--format=%an <%ae>", stdout=subprocess.PIPE).stdout.decode().strip() == "Fixture <fixture@example.invalid>"


@pytest.mark.integration
@pytest.mark.parametrize("nested_case", ["nested", "unborn", "scratch", "scratch unborn", "ignored", "dangling gitfile", "ordinary folder", "index only"])
def test_limited_commit_checks_nested_repositories(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nested_case: str) -> None:
    root = tmp_path / "run"
    repo = root / "repo"
    init_repo(repo)
    (repo / ".gitignore").write_text("ignored/\n", encoding="utf-8")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "Initial")
    admitted = git(repo, "rev-parse", "HEAD", stdout=subprocess.PIPE).stdout.decode().strip()
    private = copy_git(repo)
    if nested_case == "index only":
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{admitted},sub module")
    elif nested_case in {"dangling gitfile", "ordinary folder"}:
        folder = repo / "ordinary"
        folder.mkdir()
        (folder / "tracked.txt").touch()
        if nested_case == "dangling gitfile":
            (folder / ".git").write_text("gitdir: missing\n", encoding="utf-8")
    else:
        nested = repo / {"scratch": ".legion/temp/nested", "scratch unborn": ".LEGION/test/nested", "ignored": "ignored", "nested": "nested", "unborn": "nested"}[nested_case]
        init_repo(nested)
        if not nested_case.endswith("unborn"):
            git(nested, "commit", "--quiet", "--allow-empty", "-m", "Nested")
    (repo / "result.txt").write_text("Work to keep", encoding="utf-8")
    launch = Launch(args=[], stdin=True, mode="build", author=("Fixture", "fixture@example.invalid"), commit_title="Fixture task")
    trace = tmp_path / "add.jsonl"
    run = subprocess.run

    def trace_add(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        if "add" in command and "--all" in command:
            kwargs["env"]["GIT_TRACE2_EVENT"] = str(trace)
        return run(command, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "run", trace_add)
        reason = commit_changes(root, launch, private)

    events = [json.loads(line)["event"] for line in trace.read_text(encoding="utf-8").splitlines()]
    assert "cmd_name" in events
    assert "child_start" not in events
    if nested_case in {"nested", "unborn"}:
        assert reason is not None
        detail = "nested Git repository" if nested_case == "nested" else "does not have a commit checked out"
        assert detail in reason
        assert f"Copy the files out of {repo} without running Git there." in reason
        assert (root / "keep-checkout").is_file()
        assert (repo / "result.txt").read_text(encoding="utf-8") == "Work to keep"
        assert git(private, "rev-parse", "HEAD", stdout=subprocess.PIPE).stdout.decode().strip() == admitted
    else:
        assert reason is None
        expected = [b".gitignore", b"result.txt"]
        if nested_case in {"dangling gitfile", "ordinary folder"}:
            expected.insert(1, b"ordinary/tracked.txt")
        assert git(private, "ls-tree", "-r", "--name-only", "HEAD", stdout=subprocess.PIPE).stdout.splitlines() == expected


@pytest.mark.integration
@pytest.mark.parametrize("metadata", ["folder link", "file symlink", "file hardlink", "config hook", "fsmonitor", "unreadable config"])
def test_limited_commit_uses_only_legions_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, metadata: str) -> None:
    root = tmp_path / "run"
    repo = root / "repo"
    init_repo(repo)
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "Initial")
    private = copy_git(repo)
    sentinel = tmp_path / "outside.txt"
    sentinel.write_bytes(b"unchanged")
    elsewhere = tmp_path / "outside"
    elsewhere.mkdir()
    marker = tmp_path / "marker"

    if metadata == "folder link":
        logs = repo / ".git/logs"
        logs.rename(repo / ".git/original-logs")
        make_link(logs, elsewhere)
    elif metadata in {"file symlink", "file hardlink"}:
        message = repo / ".git/COMMIT_EDITMSG"
        message.unlink()
        if metadata == "file hardlink":
            message.hardlink_to(sentinel)
        else:
            try:
                message.symlink_to(sentinel)
            except OSError as error:
                if os.name == "nt" and error.winerror == 1314:
                    pytest.skip("Windows does not grant file symlinks")
                raise
    elif metadata == "unreadable config":
        (repo / ".git/config").write_text("[invalid\n", encoding="ascii")
    else:
        script = tmp_path / "record.sh"
        script.write_bytes(f"#!/bin/sh\nprintf called > {shlex.quote(marker.as_posix())}\n".encode())
        script.chmod(0o755)
        key = "hook.pre-commit.command" if metadata == "config hook" else "core.fsmonitor"
        git(repo, "config", key, f"sh {shlex.quote(script.as_posix())}")

    (repo / "result.txt").touch()
    launch = Launch(args=[], stdin=True, mode="build", author=("Fixture", "fixture@example.invalid"), commit_title="Fixture task")
    run = subprocess.run

    def require_private_git(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        # Check the subprocess boundary before allowing Git to see any fixture metadata.
        assert command[1:3] == ["-C", str(private)]
        assert f"--git-dir={private / '.git'}" in command
        assert f"--work-tree={repo}" in command
        return run(command, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "run", require_private_git)
        assert commit_changes(root, launch, private) is None

    assert sentinel.read_bytes() == b"unchanged"
    assert not list(elsewhere.iterdir())
    assert not marker.exists()
    assert git(private, "ls-tree", "--name-only", "HEAD", stdout=subprocess.PIPE).stdout.splitlines() == [b"result.txt"]


@pytest.mark.integration
def test_limited_commit_stages_the_final_files(tmp_path: Path) -> None:
    root = tmp_path / "run"
    repo = root / "repo"
    init_repo(repo)
    git(repo, "config", "core.autocrlf", "true")
    (repo / "remove.txt").touch()
    (repo / "old name.txt").write_bytes(b"keep this\n")
    executable = repo / "tool.sh"
    executable.write_bytes(b"first\n")
    executable.chmod(0o755)
    git(repo, "add", "--all")
    git(repo, "update-index", "--chmod=+x", "tool.sh")
    git(repo, "commit", "--quiet", "-m", "Initial")
    private = copy_git(repo)

    (repo / "remove.txt").unlink()
    if os.name == "nt":
        odd_name = "étrange [name].txt"
    elif sys.platform == "darwin":
        odd_name = "new\tline\n[name].txt"
    else:
        odd_name = os.fsdecode(b"new\tline\n\xff.txt")
    (repo / "old name.txt").rename(repo / odd_name)
    executable.write_bytes(b"second\r\n")
    (repo / ".gitattributes").write_bytes(b"*.bin filter=fixture\n")
    (repo / "raw.bin").write_bytes(b"\x00fixture\xff")
    expected_modes = {b".gitattributes": b"100644", b"raw.bin": b"100644", b"tool.sh": b"100755", os.fsencode(odd_name): b"100644"}
    if os.name != "nt":
        (repo / "link").symlink_to("raw.bin")
        expected_modes[b"link"] = b"120000"
    launch = Launch(args=[], stdin=True, mode="build", author=("Fixture", "fixture@example.invalid"), commit_title="Fixture task")

    assert commit_changes(root, launch, private) is None

    entries = git(private, "ls-tree", "-z", "HEAD", stdout=subprocess.PIPE).stdout.split(b"\0")
    modes = {entry.split(b"\t", 1)[1]: entry.split(b" ", 1)[0] for entry in entries if entry}
    assert modes == expected_modes
    assert git(private, "show", f"HEAD:{odd_name}", stdout=subprocess.PIPE).stdout == b"keep this\n"
    assert git(private, "show", "HEAD:tool.sh", stdout=subprocess.PIPE).stdout == b"second\n"
    assert git(private, "show", "HEAD:raw.bin", stdout=subprocess.PIPE).stdout == b"\x00fixture\xff"
