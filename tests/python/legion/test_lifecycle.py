# Exercise the lifecycle through Click, executable CLIs, and the files they leave.

import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import (
    Callable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import redirect_stderr, redirect_stdout, suppress
from dataclasses import dataclass
from functools import partialmethod
from pathlib import Path
from unittest.mock import Mock
from typing import Any

import httpx
import psutil
import pytest
from click.testing import CliRunner, Result

from app_fakes import make_link
from dispatch_fakes import reserve
import fake_cli
import fake_uv
from fake_cli import (
    CONFIG,
    PLUGIN,
    plugin_root,
    write_shim,
)
from launcher_fakes import agent, only_on_path
<<<<<<< HEAD
from lease_fakes import register_launch
from teams_fakes import write_teams_binding
=======
>>>>>>> main
from legion.cli import main
from legion.core import _process, _stop_event
from legion.core._apply import apply
from legion.core._home import create_guardian
from legion.core._run import RunResult
from settings_fakes import settings_for

from legion.core._settings_models import Agent, Worker
from legion.services.dispatch import _contained, _journal
<<<<<<< HEAD
from legion.services.channels import _overseer
from legion.services.installation import _constraints, _handover, _uv_tool
=======
from legion.services.installation import (
    _constraints,
    _knowledge_hub,
    _user_path,
    _uv_tool,
)
>>>>>>> main
from legion.services.lifecycle import (
    _catalog,
    _lifecycle,
    _plugins,
    _targets,
)
from legion.services.repository._repository import write_guardian
from legion.services.workers import _container

REPO = Path(__file__).resolve().parents[3]
TEST_GIT = shutil.which("git")
WAITING = "Waiting for running Legion sessions to exit..."
REMOVAL = "legion command removal scheduled." if sys.platform == "win32" else "legion command removed."
PURGE = "legion command removal scheduled, followed by Legion data removal." if sys.platform == "win32" else "legion command removed and Legion data purged."
NO_CLI = "No coding CLI is installed. Run legion setup to install one."
QUESTION = "Apply? [y/N]"
UPDATED = "987.6.5"
OLD_CHANNEL_ROWS = "Replace accounts in each channel row with its guardian in personalisation.json, then run legion validate."


def read_json(file: Path) -> dict[str, Any]:
    return json.loads(file.read_text(encoding="utf-8"))


def calls(path: Path) -> list[list[str]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def ordered(output: str, *parts: str) -> None:
    remaining = output
    for part in parts:
        assert part in remaining, f"Missing {part!r} in order in:\n{output}"
        remaining = remaining.split(part, 1)[1]


@dataclass
class Lifecycle:
    home: Path
    bin_dir: Path
    source: Path
    uv: Path
    version: str

    @property
    def settings(self) -> Path:
        return self.home / ".legion/configuration/personalisation.json"

    def enable(self, *tools: str) -> None:
        for tool in tools:
            write_shim(self.bin_dir, tool, Path(__file__).with_name("fake_cli.py"))

    def invoke(self, *args: str, answer: str | None = None, code: int = 0) -> Result:
        result = CliRunner().invoke(main, ["--home", str(self.home), *args], input=answer)
        assert result.exit_code == code, (result.output, result.exception)
        return result

    def install(self, answer: str = "y\n", code: int = 0) -> Result:
        return self.invoke("install", "--source", str(self.source), answer=answer, code=code)

    def add(self, tool: str) -> Result:
        return self.invoke("add", tool, "--source", str(self.source), "--yes")

    def outlander(self, tool: str) -> Path:
        return self.home / f".{tool}"

    def account(self, tool: str) -> Path:
        return self.home / ".legion/agents" / f"{tool}1"

    def assert_plugin(self, tool: str, folder: Path, version: str) -> None:
        assert read_json(plugin_root(tool, folder) / "plugin.json")["version"] == version
        assert read_json(folder / "fake-cli.json")["plugins"] == [PLUGIN]

    def publish_update(self) -> None:
        manifest_path = self.source / "plugins/legion/plugin.json"
        manifest = read_json(manifest_path)
        manifest["version"] = UPDATED
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def invoke_in_child(self, *args: str, answer: str, code: int = 0) -> str:
        # The handover waits for its parent to exit, so give CliRunner a short-lived process.
        command = ["--home", str(self.home), *args]
        child = subprocess.run(
            [sys.executable, str(Path(__file__)), json.dumps(command), answer],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=30,
        )
        exit_code, output = json.loads(child.stdout)
        assert exit_code == code, (output, child.stderr)
        return output

    def await_removal(self, *paths: Path) -> None:
        pending = (self.uv, self.home / ".legion/run/stop", *paths)
        deadline = time.monotonic() + 15
        while any(path.exists() for path in pending):
            if time.monotonic() > deadline:
                log = self.home / ".legion/temp/uv-tool.log"
                detail = log.read_text(encoding="utf-8") if log.exists() else ""
                pytest.fail(f"Handover left {[path for path in pending if path.exists()]}\n{detail}")
            time.sleep(0.05)


@pytest.fixture
def lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lifecycle:
    home = tmp_path.resolve() / "home with spaces"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    for name in (*CONFIG.values(), "FAKE_CLI_FAIL", "FAKE_CLI_FAIL_FOLDER", "FAKE_UV_FAIL", "FAKE_UV_EXTRAS_LISTING", "LEGION_BOOTSTRAP_POWERSHELL"):
        monkeypatch.delenv(name, raising=False)
    bin_dir = tmp_path.resolve() / "bin with spaces"
    write_shim(bin_dir, "uv", Path(__file__).with_name("fake_uv.py"))
    only_on_path(monkeypatch, bin_dir)
    uv = tmp_path / "fake-uv.json"
    monkeypatch.setenv("FAKE_UV_STATE", str(uv))
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(bin_dir))
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    source = tmp_path.resolve() / "checkout with spaces"
    for relative in (".claude-plugin/marketplace.json", "plugins/legion/tools.json", "plugins/legion/plugin.json", "plugins/legion/pyproject.toml"):
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / relative, target)
    version = read_json(source / "plugins/legion/plugin.json")["version"]
    return Lifecycle(home, bin_dir, source, uv, version)


@pytest.fixture
def recorded_tool_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    # Feed the CLI and uv responses through the process adapter. Use the same fake
    # programs as the integration cases so the listing formats and fixture files agree.
    def invoke(
        command: str,
        arguments: Sequence[str],
        timeout: float | None = None,
        env: Mapping[str, str] | None = None,
        cwd: Path | None = None,
        *,
        progress: Callable[[str], None] | None = None,
    ) -> RunResult:
        assert timeout is None or timeout > 0
        tool = Path(command).stem
        out, err = io.StringIO(), io.StringIO()
        with monkeypatch.context() as invocation, redirect_stdout(out), redirect_stderr(err):
            if cwd is not None:
                invocation.chdir(cwd)
            if env is not None:
                for name in (*CONFIG.values(), "NO_COLOR"):
                    if name in env:
                        invocation.setenv(name, env[name])
            if tool == "uv":
                code = fake_uv.main(list(arguments))
            else:
                assert tool in CONFIG, command
                code = fake_cli.main(tool, list(arguments))
        output = out.getvalue()
        if progress is not None:
            for line in output.splitlines():
                progress(line)
        return RunResult(exit_code=code, output=output, error=err.getvalue(), timed_out=False)

    monkeypatch.setattr(_plugins, "run_command", invoke)
    monkeypatch.setattr(_uv_tool, "run_command", invoke)
    monkeypatch.setattr(_constraints, "run_command", invoke)


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_announces_marketplace_before_the_listing_returns(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    lifecycle.enable("codex")
    lifecycle.outlander("codex").mkdir()
    run = _plugins.run_command
    seen: list[str] = []

    def listing(command: str, arguments: Sequence[str], **options: Any) -> RunResult:
        if "marketplace" in arguments and "list" in arguments:
            seen.append(capsys.readouterr().out)
        return run(command, arguments, **options)

    monkeypatch.setattr(_plugins, "run_command", listing)
    assert main.main(["--home", str(lifecycle.home), "update", "--source", str(lifecycle.source), "--dry-run"], standalone_mode=False) == 0
    assert len(seen) == 1
    ordered(seen[0], "Checking the update source...", "Checking Codex marketplaces")
    assert str(lifecycle.outlander("codex")) in seen[0]
    assert capsys.readouterr().out.splitlines()[-1] == "Preview complete. Nothing changed."


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_scans_the_plugin_cache_once_after_the_announced_probes(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    cache = plugin_root("codex", lifecycle.outlander("codex"))
    scan = Path.rglob
    progress: list[str] = []

    def record_scan(folder: Path, pattern: str) -> Iterator[Path]:
        if folder == cache and pattern == "plugin.json":
            progress.append(capsys.readouterr().out)
        return scan(folder, pattern)

    monkeypatch.setattr(Path, "rglob", record_scan)
    assert main.main(["--home", str(lifecycle.home), "update", "--source", str(lifecycle.source), "--dry-run"], standalone_mode=False) == 0

    assert len(progress) == 1, progress
    ordered(progress[0], "Checking Codex marketplaces", "Checking Codex plugins")
    assert capsys.readouterr().out.splitlines()[-1] == "Preview complete. Nothing changed."


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_displays_the_id_of_a_custom_catalog_tool(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.outlander("codex").mkdir()
    path = lifecycle.source / "plugins/legion/tools.json"
    catalog = read_json(path)
    entry = next(tool for tool in catalog["tools"] if tool["id"] == "codex")
    catalog["tools"] = [{**entry, "id": "custom"}]
    path.write_text(json.dumps(catalog), encoding="utf-8")

    output = lifecycle.invoke("update", "--source", str(lifecycle.source), "--dry-run").output

    ordered(output, "Checking custom marketplaces", "Checking custom plugins", "Preview complete. Nothing changed.")


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_reports_an_account_missing_from_the_selected_catalog(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    path = lifecycle.source / "plugins/legion/tools.json"
    catalog = read_json(path)
    assert catalog["wiki"]
    catalog["tools"] = [tool for tool in catalog["tools"] if tool["id"] != "codex"]
    path.write_text(json.dumps(catalog), encoding="utf-8")
    lifecycle.settings.parent.mkdir(parents=True)
    settings = {
        "schemaVersion": 1,
        "agents": [{"id": "codex1", "tool": "codex", "configDir": str(lifecycle.account("codex"))}],
        "channels": [],
        "knowledgeEnabled": True,
    }
    lifecycle.settings.write_text(json.dumps(settings), encoding="utf-8")
    monkeypatch.setattr(_knowledge_hub, "needs_initialization", lambda _home: False)

    output = lifecycle.invoke("update", "--source", str(lifecycle.source), "--dry-run", code=1).output

    ordered(output, "Checking the knowledge hub...", "codex1 knowledge check failed. The selected catalog does not list codex.", "Checking the installed Legion command...")
    assert [line for line in output.splitlines() if line.startswith("Update failed")] == ["Update failed. Nothing changed."]
    assert output.splitlines()[-1] == "Update failed. Nothing changed."


def test_update_reports_one_result_when_planning_raises_unexpectedly(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken_catalog(*_args: object) -> None:
        raise RuntimeError("test error in catalog loading")

    monkeypatch.setattr(_lifecycle, "load_catalog", broken_catalog)

    output = lifecycle.invoke("update", "--source", str(lifecycle.source), "--dry-run", code=1).output

    assert output.splitlines() == ["Checking the update source...", "Update failed. Unexpected error (RuntimeError)."]


@pytest.mark.parametrize("interrupted", ["pointer", "initial-commit", None])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_repairs_interrupted_hub_initialization(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, interrupted: str | None) -> None:
    monkeypatch.setattr(_user_path, "persistent_folders", list)
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text('{"schemaVersion":1,"agents":[],"channels":[],"knowledgeEnabled":true}', encoding="utf-8")
    _knowledge_hub.initialize(lifecycle.home, [])
    hub = lifecycle.home / ".legion/knowledge"
    head = hub / ".git/HEAD"
    pointer = lifecycle.home / ".config/llm-wiki/config.json"
    if interrupted == "pointer":
        pointer.unlink()
    else:
        pointer.write_text('{"hub_path":"~/other-hub"}', encoding="utf-8")
    if interrupted == "initial-commit":
        (hub / ".git").mkdir()
        write_shim(lifecycle.bin_dir, "git", Path(__file__).with_name("fake_cli.py"))

        def run_git(_command: str, args: Sequence[str], *, cwd: Path) -> RunResult:
            assert cwd == hub
            match list(args):
                case ["rev-parse", "--show-toplevel"]:
                    output = str(hub)
                case ["rev-parse", "--verify", "HEAD"]:
                    return RunResult(exit_code=0 if head.exists() else 1, output="", error="", timed_out=False)
                case ["config", _]:
                    output = "fixture identity"
                case ["add", "-A"]:
                    output = ""
                case ["commit", "-m", _]:
                    head.touch()
                    output = ""
                case _:
                    pytest.fail(f"Unexpected git arguments: {args}")
            return RunResult(exit_code=0, output=output, error="", timed_out=False)

        monkeypatch.setattr(_knowledge_hub, "run_command", run_git)

    arguments = ("update", "--source", str(lifecycle.source))
    preview = lifecycle.invoke(*arguments, "--dry-run").output
    assert ("Prepare the knowledge hub" in preview) == (interrupted is not None)
    if interrupted == "pointer":
        assert not pointer.exists()
    if interrupted == "initial-commit":
        assert not head.exists()

    lifecycle.invoke(*arguments, "--yes")

    assert read_json(pointer)["hub_path"] == ("~/.legion/knowledge" if interrupted == "pointer" else "~/other-hub")
    if interrupted == "initial-commit":
        assert head.exists()
    assert "Prepare the knowledge hub" not in lifecycle.invoke(*arguments, "--dry-run").output


@pytest.mark.parametrize("verb", ["update", "setup"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_only_summarizes_a_failed_knowledge_git_command(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, verb: str) -> None:
    monkeypatch.setattr(_user_path, "persistent_folders", list)
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text('{"schemaVersion":1,"agents":[],"channels":[],"knowledgeEnabled":true}', encoding="utf-8")
    write_shim(lifecycle.bin_dir, "git", Path(__file__).with_name("fake_cli.py"))

    def run_git(_command: str, args: Sequence[str], *, cwd: Path) -> RunResult:
        assert cwd == lifecycle.home / ".legion/knowledge"
        if args[0] == "commit":
            return RunResult(exit_code=23, output="", error="raw commit hook diagnostic", timed_out=False)
        return RunResult(exit_code=0, output="fixture identity", error="", timed_out=False)

    monkeypatch.setattr(_knowledge_hub, "run_command", run_git)
    arguments = ("update", "--source", str(lifecycle.source)) if verb == "update" else ("setup", "--knowledge")
    output = lifecycle.invoke(*arguments, "--yes", code=1).output

    if verb == "update":
        ordered(output, "knowledge hub failed: git commit exited with code 23", "then run legion update again", "Update incomplete.")
        assert "raw commit hook diagnostic" not in output
    else:
        assert "git failed: raw commit hook diagnostic" in output


@pytest.mark.parametrize("tool", list(CONFIG))
def test_lifecycle_targets_keep_stock_and_host_accounts_and_skip_guests(lifecycle: Lifecycle, tool: str) -> None:
    lifecycle.enable(tool)
    catalog = _catalog.load_catalog(lifecycle.source, "release")
    entry = _catalog.catalog_tool(catalog, tool)
    outlander = lifecycle.outlander(tool)
    managed = lifecycle.account(tool)
    agents = [
        agent("default", outlander, tool),
        agent("managed", managed, tool),
        agent("container", lifecycle.home / "container", "codex" if tool == "codex" else "claude").model_copy(update={"worker": "container"}),
        agent("other", lifecycle.home / "other", "codex" if tool == "claude" else "claude"),
        Agent.model_validate({"id": "remote", "tool": tool, "worker": "build-box"}),
    ]

    settings = settings_for(*agents)
    settings.workers = [Worker(id="build-box", identity="a" * 32)]
    assert _targets.folders(lifecycle.home, entry, settings) == [(outlander, tool), (managed, tool)]


@pytest.mark.integration
def test_fresh_install_without_a_cli(lifecycle: Lifecycle) -> None:
    result = lifecycle.install()
    ordered(
        result.output,
        NO_CLI,
        *(f"skip: {tool} (not installed)" for tool in CONFIG),
        "Install plan:",
        QUESTION + "\n",
        WAITING,
        f"Preparing locked dependencies for legion {lifecycle.version}...",
        f"Installing legion {lifecycle.version} with uv...",
        f"legion command {lifecycle.version} installed",
    )
    state = read_json(lifecycle.uv)
    assert state["version"] == lifecycle.version
    assert Path(state["source"]) == lifecycle.source / "plugins/legion"
    commands = calls(lifecycle.uv.with_suffix(".log"))
    assert ["export", "--frozen", "--no-default-groups", "--extra", "mcp", "--no-emit-project", "--no-hashes"] in commands
    (install,) = [command for command in commands if command[:2] == ["tool", "install"]]
    assert not Path(install[4]).exists()
    assert commands.count(["tool", "update-shell"]) == int(sys.platform == "win32")
    assert not lifecycle.settings.exists()
    assert not any(lifecycle.outlander(tool).exists() for tool in CONFIG)


@pytest.mark.integration
def test_uv_install_failure_keeps_the_plugin_copy(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    monkeypatch.setenv("FAKE_UV_FAIL", "install")
    result = lifecycle.install(code=1)
    ordered(result.output, f"claude plugin install {PLUGIN}", WAITING, "Results:", "failed: uv tool install exited 1")
    lifecycle.assert_plugin("claude", lifecycle.outlander("claude"), lifecycle.version)
    assert not lifecycle.uv.exists()
    (install,) = [command for command in calls(lifecycle.uv.with_suffix(".log")) if command[:2] == ["tool", "install"]]
    assert not Path(install[4]).exists()
    assert not (lifecycle.home / ".legion/run/stop").exists()


@pytest.mark.integration
def test_uv_export_failure_stops_before_installing(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_UV_FAIL", "export")
    result = lifecycle.install(code=1)
    assert "failed: uv export failed" in result.output
    assert not any(command[:2] == ["tool", "install"] for command in calls(lifecycle.uv.with_suffix(".log")))
    assert not (lifecycle.home / ".legion/run/stop").exists()


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_warns_about_each_active_dispatch_before_asking(lifecycle: Lifecycle) -> None:
    assert reserve(lifecycle.home, "waiting")
    assert reserve(lifecycle.home, "working")
    me = psutil.Process()
    assert _journal.claim(lifecycle.home, "working", me.pid, me.create_time())
    assert reserve(lifecycle.home, "finished")
    assert _journal.claim(lifecycle.home, "finished", 235, time.time())
    assert _journal.finish(lifecycle.home, "finished", 235, "done", exit_code=0)
    result = lifecycle.invoke("update", "--source", str(lifecycle.source), answer="n\n")
    warnings = [line for line in result.output.split(QUESTION)[0].splitlines() if "force-ended" in line]
    assert len(warnings) == 2
    for warning, id in zip(warnings, ("waiting", "working"), strict=True):
        assert all(value in warning for value in (id, "claude-a", "started", "stopped", "30 seconds"))
    assert not _stop_event.stop_path(lifecycle.home).exists()
    assert result.output.splitlines()[-1] == "Update declined. Nothing changed."
    assert result.output.count(QUESTION) == 1


@pytest.mark.parametrize("purge", [False, True])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_uninstall_and_dry_run_refuse_active_dispatches(lifecycle: Lifecycle, purge: bool) -> None:
    home = lifecycle.home
    # A slow host must not let the waiting run's claim window lapse mid-test.
    assert reserve(home, "waiting", claim_seconds=3600)
    assert reserve(home, "running", claim_seconds=3600)
    pid = os.getpid()
    assert _journal.claim(home, "running", pid, psutil.Process(pid).create_time())
    assert reserve(home, "expired", claim_seconds=-1)
    args = ["uninstall", *(["--purge"] if purge else [])]
    reason = "active dispatches: "
    for option in ("--dry-run", "--yes"):
        result = lifecycle.invoke(*args, option, code=1)
        match = re.search(rf"{reason}([^;\n]+);", result.output)
        assert match is not None, result.output
        assert set(match[1].split(", ")) == {"waiting", "running"}
        assert "expired" not in result.output
        assert not _stop_event.stop_path(home).exists()
    expired = _journal.get(home, "expired")
    assert expired is not None
    assert expired["state"] == "failed"
    _journal.fail_unclaimed(home, "waiting", "fixture finished")
    assert _journal.finish(home, "running", pid, "done", exit_code=0)
    result = lifecycle.invoke(*args, "--dry-run")
    assert reason not in result.output


def assert_update_refuses_surviving_runner(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, runner: psutil.Process) -> None:
    home = lifecycle.home
    attempts = 0
    original_signals = {"terminate": psutil.Process.terminate, "kill": psutil.Process.kill}

    def deny_runner(process: psutil.Process, *, action: str) -> None:
        nonlocal attempts
        if process == runner:
            attempts += 1
            raise psutil.AccessDenied(process.pid)
        original_signals[action](process)

    args = ("update", "--source", str(lifecycle.source), "--yes")
    with monkeypatch.context() as denial:
        denial.setattr(_process, "STOP_SECONDS", 0.2)
        for action in original_signals:
            denial.setattr(psutil.Process, action, partialmethod(deny_runner, action=action))
        first = lifecycle.invoke(*args, code=1)
        assert not lifecycle.uv.exists()
        assert _journal.worktree_conflict(home, "wt") is None
        assert _journal.close_dispatch(home, "working") == "closed: dispatch working"
        retry = lifecycle.invoke(*args, code=1)
    for result in (first, retry):
        ordered(result.output, "Warning: dispatch working", f"process {runner.pid} (dispatch working)")
    assert attempts == 4
    assert not lifecycle.uv.exists()
    assert _journal.worktree_conflict(home, "wt") is None


@pytest.mark.parametrize("scenario", ["plain", "reused-pid", "denied-child", "denied-runner"])
@pytest.mark.integration
def test_update_force_stops_only_the_recorded_dispatch_process_tree(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    home = lifecycle.home
    worktree = home / "wt"
    worktree.mkdir()
    ready = worktree / "ready"
    observed = worktree / "stop-observed"
    script = """
import os, subprocess, sys, time
from contextlib import nullcontext
from pathlib import Path
from legion.core import _stop_event

home, ready, observed = map(Path, sys.argv[1:4])
registration = nullcontext() if sys.argv[4] == 'denied-runner' else _stop_event.registered(home, account=('claude-a', 'claude', 'member'))
with registration:
    child_script = '''
import os, sys, time
from pathlib import Path
from legion.core import _stop_event
with _stop_event.registered(Path(sys.argv[1])):
    flag = Path(sys.argv[2])
    flag.write_text(str(os.getpid()), encoding='utf-8')
    time.sleep(90)
'''
    child_ready = ready.with_suffix('.child')
    child = subprocess.Popen([sys.executable, '-c', child_script, str(home), str(child_ready)])
    while not child_ready.is_file() or not child_ready.stat().st_size:
        time.sleep(0.01)
    marker = ready.with_suffix('.tmp')
    marker.write_text(f'{os.getpid()} {child_ready.read_text(encoding="utf-8")}', encoding='utf-8')
    marker.replace(ready)
    while not ready.with_name('release').exists():
        if _stop_event.stop_raised(home) and not observed.exists():
            observed.touch()
        time.sleep(0.01)
    child.terminate()
    child.wait()
"""
    runner = subprocess.Popen([sys.executable, "-c", script, str(home), str(ready), str(observed), scenario])
    dispatch_process = child = None
    try:
        deadline = time.monotonic() + 15
        while True:
            with suppress(FileNotFoundError, PermissionError):
                if content := ready.read_text(encoding="utf-8"):
                    break
            assert runner.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.01)
        pid, child_pid = map(int, content.split())
        dispatch_process = psutil.Process(pid)
        child = psutil.Process(child_pid)
        assert reserve(home, "working")
        started = dispatch_process.create_time()
        assert _journal.claim(home, "working", pid, started - 10 if scenario == "reused-pid" else started)
        monkeypatch.setattr(_stop_event, "WAIT_SECONDS", 0.5)
        if scenario == "denied-child":
            terminate = psutil.Process.terminate

            def deny_child(process: psutil.Process) -> None:
                if process == child:
                    raise psutil.AccessDenied(process.pid)
                terminate(process)

            monkeypatch.setattr(psutil.Process, "terminate", deny_child)
            monkeypatch.setattr(_process, "STOP_SECONDS", 0.2)

        if scenario == "denied-runner":
            assert_update_refuses_surviving_runner(lifecycle, monkeypatch, dispatch_process)
        else:
            result = lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes", code=int(scenario == "reused-pid"))
            if scenario == "reused-pid":
                assert "legion is still running" in result.output
        assert observed.exists()
        row = _journal.get(home, "working")
        if scenario == "reused-pid":
            assert row is not None
            assert row["state"] == "lost"
            assert _stop_event.still_running(dispatch_process)
            assert _stop_event.still_running(child)
        elif scenario == "denied-runner":
            assert _stop_event.still_running(dispatch_process)
            assert not _stop_event.still_running(child)
        else:
            runner.wait(timeout=5)
            assert not _stop_event.still_running(dispatch_process)
            assert not _stop_event.still_running(child)
            result = lifecycle.invoke("wait", "working", "--timeout", "0", code=3)
            assert "stopped: working: force-stopped by legion update" in result.output
            assert read_json(lifecycle.uv)["version"] == lifecycle.version
        assert worktree.is_dir()
        assert not _stop_event.stop_path(home).exists()
    finally:
        if dispatch_process is not None:
            with suppress(psutil.NoSuchProcess):
                _process.end_tree(dispatch_process)
        elif runner.poll() is None:
            with suppress(psutil.NoSuchProcess):
                _process.end_tree(psutil.Process(runner.pid))
        runner.wait(timeout=5)


@pytest.mark.integration
def test_install_previews_uv_and_changes_nothing(lifecycle: Lifecycle) -> None:
    result = lifecycle.invoke("install", "--source", str(lifecycle.source), "--dry-run")
    ordered(result.output, "running legion sessions", "tool install", "--constraints", "--reinstall", "tool update-shell", "Nothing changed (dry run).")
    assert not lifecycle.uv.exists()


@pytest.mark.usefixtures("recorded_tool_commands")
def test_base_install_and_setup_without_teams_imports(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "keyring", None)
    monkeypatch.setitem(sys.modules, "microsoft_teams", None)
    lifecycle.install()
    lifecycle.invoke("setup", "--yes")
    (install,) = [command for command in calls(lifecycle.uv.with_suffix(".log")) if command[:2] == ["tool", "install"]]
    assert install[2].endswith("[mcp]")


@pytest.mark.parametrize("extras_listing", ["current", "unsupported"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_base_update_does_not_read_uv_receipt(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, extras_listing: str) -> None:
    monkeypatch.setenv("FAKE_UV_EXTRAS_LISTING", extras_listing)
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)
    lifecycle.install()
    receipt = Path(os.environ["UV_TOOL_DIR"]) / "legion/uv-receipt.toml"
    receipt.write_text("synthetic receipt format\n", encoding="utf-8")
    lifecycle.publish_update()

    lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes")

    commands = calls(lifecycle.uv.with_suffix(".log"))
    assert ["tool", "list", "--show-extras", "--color", "never"] in commands
    assert [command for command in commands if command[:2] == ["tool", "install"]][-1][2].endswith("[mcp]")
    assert read_json(lifecycle.uv)["version"] == UPDATED


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_refuses_other_extras_listing_failures(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.install()
    lifecycle.publish_update()
    before = lifecycle.uv.read_bytes()
    monkeypatch.setenv("FAKE_UV_EXTRAS_LISTING", "failed")

    result = lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes", code=1)

    assert "Could not check installed Legion extras." in result.stderr
    assert lifecycle.uv.read_bytes() == before


@pytest.mark.parametrize("mode", ["fresh", "same-version"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_teams_refuses_older_uv_without_changes(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    if mode == "same-version":
        lifecycle.install()
    log = lifecycle.uv.with_suffix(".log")
    prior_calls = len(calls(log)) if log.exists() else 0
    before_tool = lifecycle.uv.read_bytes() if lifecycle.uv.exists() else None
    before_home = {path: None if path.is_dir() else path.read_bytes() for path in lifecycle.home.rglob("*")}
    monkeypatch.setenv("FAKE_UV_EXTRAS_LISTING", "unsupported")
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)

    for approval in ((), ("--yes",)):
        result = lifecycle.invoke("setup", "--teams", *approval, code=1)
        assert "uv self update" in result.stderr
        assert "package manager" in result.stderr
        assert {path: None if path.is_dir() else path.read_bytes() for path in lifecycle.home.rglob("*")} == before_home
        assert (lifecycle.uv.read_bytes() if lifecycle.uv.exists() else None) == before_tool
    commands = calls(log)[prior_calls:]
    assert ["tool", "list", "--show-extras", "--color", "never"] in commands
    assert all(command[:2] == ["tool", "list"] for command in commands)


@pytest.mark.parametrize("mode", ["fresh", "same-version"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_teams_previews_applies_and_skips_on_repeat(lifecycle: Lifecycle, mode: str) -> None:
    already_installed = mode != "fresh"
    if already_installed:
        lifecycle.install()
    log = lifecycle.uv.with_suffix(".log")
    before = lifecycle.uv.read_bytes() if already_installed else None

    def installs() -> list[list[str]]:
        return [command for command in calls(log) if command[:2] == ["tool", "install"]]

    preview = lifecycle.invoke("setup", "--teams").output
    assert "Teams" in preview
    assert "Nothing changed. Run again with --yes to apply." in preview.splitlines()
    assert not lifecycle.settings.exists()
    assert (lifecycle.uv.read_bytes() if lifecycle.uv.exists() else None) == before
    assert len(installs()) == int(already_installed)

    lifecycle.invoke("setup", "--teams", "--yes")
    assert len(installs()) == int(already_installed) + 1
    assert installs()[-1][2].endswith("[mcp,teams]")
    assert ["export", "--frozen", "--no-default-groups", "--extra", "mcp", "--extra", "teams", "--no-emit-project", "--no-hashes"] in calls(log)

    result = lifecycle.invoke("setup", "--teams", "--yes")
    assert "already done" in result.output
    assert len(installs()) == int(already_installed) + 1


@pytest.mark.usefixtures("recorded_tool_commands")
def test_packaged_setup_teams_requires_a_source(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.install()
    bundle = lifecycle.home.parent / "wheel-data"
    bundle.mkdir()
    shutil.copyfile(lifecycle.source / "plugins/legion/plugin.json", bundle / "plugin.json")
    monkeypatch.setattr(_lifecycle, "PLUGIN_ROOT", bundle)
    shutil.rmtree(lifecycle.source)

    before = lifecycle.uv.read_bytes()
    result = lifecycle.invoke("setup", "--teams", "--yes", code=1)

    assert "does not provide the Teams extra" in result.stderr
    assert not lifecycle.settings.exists()
    assert lifecycle.uv.read_bytes() == before


@pytest.mark.parametrize("replacement", ["with-teams", "without-teams", "unreadable", "mixed-copies"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_teams_checks_marketplace_for_accounts_awaiting_copies(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, replacement: str) -> None:
    lifecycle.enable("claude", "codex")
    marketplace = read_json(lifecycle.source / ".claude-plugin/marketplace.json")["name"]
    root = lifecycle.source / "plugins/legion"
    project = root / "pyproject.toml"
    bundle = lifecycle.home.parent / "wheel-data"
    bundle.mkdir()
    shutil.copyfile(root / "plugin.json", bundle / "plugin.json")
    if replacement != "with-teams":
        shutil.copyfile(project, bundle / "pyproject.toml")
    monkeypatch.setattr(_lifecycle, "PLUGIN_ROOT", bundle)

    repo, branch = "example/fork", "release/teams"
    claude, codex = lifecycle.account("claude"), lifecycle.account("codex")
    claude.mkdir(parents=True)
    codex.mkdir()
    installed = []
    if replacement == "mixed-copies":
        copy = plugin_root("claude", claude)
        shutil.copytree(root, copy)
        manifest = copy / "plugin.json"
        manifest.write_text(json.dumps({**read_json(manifest), "version": "0.0.1"}), encoding="utf-8")
        (copy / "pyproject.toml").write_text(project.read_text(encoding="utf-8").split("\nteams =")[0] + "\n", encoding="utf-8")
        installed.append(PLUGIN)
    claude_state = claude / "fake-cli.json"
    claude_state.write_text(json.dumps({"marketplaces": {marketplace: {"root": str(lifecycle.source), "source": {"repo": repo, "ref": branch}}}, "plugins": installed}), encoding="utf-8")
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text(
        json.dumps({"schemaVersion": 1, "agents": [{"id": folder.name, "tool": tool, "configDir": str(folder)} for tool, folder in (("claude", claude), ("codex", codex))], "channels": []}),
        encoding="utf-8",
    )
    default_repo = _lifecycle.DEFAULT_SOURCE
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    fetched: list[str] = []

    def get_bytes(url: str, _timeout: float) -> bytes:
        fetched.append(url)
        text = project.read_text(encoding="utf-8")
        if f"/{repo}/{branch}/" in url:
            if replacement == "unreadable":
                raise httpx.ConnectError("synthetic failure")
            if replacement == "without-teams":
                text = text.split("\nteams =")[0]
        return text.encode("utf-8")

    def snapshot() -> dict[Path, bytes | None]:
        return {path: None if path.is_dir() else path.read_bytes() for path in lifecycle.home.rglob("*") if path.name != "fake-cli.log"}

    monkeypatch.setattr(_catalog, "get_bytes", get_bytes)
    before = snapshot()
    refused = replacement != "with-teams"
    result = lifecycle.invoke("setup", "--teams", "--yes", code=int(refused))

    if replacement == "mixed-copies":
        assert f"https://raw.githubusercontent.com/{default_repo}/stable/plugins/legion/pyproject.toml" in fetched
        ordered(result.stderr, "does not provide the Teams extra", "Run `legion update` first, then repeat `legion setup --teams`.")
    else:
        assert f"https://raw.githubusercontent.com/{repo}/{branch}/plugins/legion/pyproject.toml" in fetched
    if refused:
        assert ("Could not check the Teams extra" if replacement == "unreadable" else "does not provide the Teams extra") in result.stderr
        assert snapshot() == before
        assert not lifecycle.uv.exists()
    else:
        assert f"https://raw.githubusercontent.com/{default_repo}/stable/plugins/legion/pyproject.toml" in fetched
        lifecycle.assert_plugin("claude", claude, lifecycle.version)
        lifecycle.assert_plugin("codex", codex, lifecycle.version)
        assert read_json(lifecycle.uv)["extras"] == ["mcp", "teams"]


@pytest.mark.usefixtures("recorded_tool_commands")
def test_packaged_setup_teams_uses_the_default_folders_marketplace_copy(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    lifecycle.invoke("install", "--yes")
    bundle = lifecycle.home.parent / "wheel-data"
    bundle.mkdir()
    shutil.copyfile(lifecycle.source / "plugins/legion/plugin.json", bundle / "plugin.json")
    monkeypatch.setattr(_lifecycle, "PLUGIN_ROOT", bundle)
    shutil.rmtree(lifecycle.source)
    assert not lifecycle.settings.exists()

    lifecycle.invoke("setup", "--teams", "--yes")

    state = read_json(lifecycle.uv)
    assert state["extras"] == ["mcp", "teams"]
    assert Path(state["source"]) == plugin_root("claude", lifecycle.outlander("claude"))


@pytest.mark.parametrize("approval", ["interactive", "flag"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_teams_runs_the_home_version_check_on_approval(lifecycle: Lifecycle, approval: str) -> None:
    lifecycle.install()
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")

    lifecycle.invoke("setup", "--teams", answer="n\n")
    assert stamp.read_text(encoding="utf-8") == "0.0.1\n"

    if approval == "interactive":
        lifecycle.invoke("setup", "--teams", answer="y\n")
    else:
        lifecycle.invoke("setup", "--teams", "--yes")
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version


@pytest.mark.parametrize("replacement", ["with-teams", "without-teams", "unreadable"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_checks_remote_teams_source_before_changing_plugin_copies(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, replacement: str) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    lifecycle.install()
    lifecycle.invoke("setup", "--teams", "--yes")
    lifecycle.publish_update()
    root = lifecycle.source / "plugins/legion"
    project = root / "pyproject.toml"
    if replacement == "without-teams":
        project.write_text(project.read_text(encoding="utf-8").split("\nteams =")[0] + "\n", encoding="utf-8")
    source = "example/fork"
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_LOCATION", f"{source}#stable")

    def get_bytes(url: str, _timeout: float) -> bytes:
        assert url.startswith(f"https://raw.githubusercontent.com/{source}/stable/plugins/legion/")
        name = url.rsplit("/", 1)[-1]
        if name == "pyproject.toml" and replacement == "unreadable":
            raise httpx.ConnectError("synthetic failure")
        return (root / name).read_bytes()

    monkeypatch.setattr(_catalog, "get_bytes", get_bytes)
    folders = [lifecycle.account("claude"), lifecycle.outlander("claude")]
    state_files = [folder / "fake-cli.json" for folder in folders]
    before = [file.read_bytes() for file in state_files]
    refused = replacement != "with-teams"

    output = lifecycle.invoke("update", "--source", source, "--yes", code=int(refused)).output

    version = lifecycle.version if refused else UPDATED
    for folder in folders:
        lifecycle.assert_plugin("claude", folder, version)
    assert read_json(lifecycle.uv)["version"] == version
    if refused:
        assert [file.read_bytes() for file in state_files] == before
        assert ("Could not check the Teams extra" if replacement == "unreadable" else "does not provide the Teams extra") in output


@pytest.mark.parametrize("replacement_supports_teams", [True, False])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_preserves_installed_teams_or_refuses_source(lifecycle: Lifecycle, replacement_supports_teams: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.install()
    lifecycle.invoke("setup", "--teams", "--yes")
    monkeypatch.setitem(sys.modules, "keyring", None)
    monkeypatch.setitem(sys.modules, "microsoft_teams", None)
    monkeypatch.setenv("FORCE_COLOR", "1")
    lifecycle.publish_update()
    if not replacement_supports_teams:
        project = lifecycle.source / "plugins/legion/pyproject.toml"
        project.write_text(project.read_text(encoding="utf-8").split("\nteams =")[0] + "\n", encoding="utf-8")
    output = lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes", code=int(not replacement_supports_teams)).output
    installs = [command for command in calls(lifecycle.uv.with_suffix(".log")) if command[:2] == ["tool", "install"]]
    assert len(installs) == (3 if replacement_supports_teams else 2)
    assert installs[-1][2].endswith("[mcp,teams]")
    if replacement_supports_teams:
        assert read_json(lifecycle.uv)["version"] == UPDATED
    else:
        assert "does not provide the Teams extra" in output
        assert read_json(lifecycle.uv)["version"] == lifecycle.version
        assert not (lifecycle.home / ".legion/run/stop").exists()


@pytest.mark.usefixtures("recorded_tool_commands")
def test_update_ignores_older_unchanged_copy_without_teams(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    lifecycle.install()
    lifecycle.invoke("setup", "--teams", "--yes")
    old_source = lifecycle.source.with_name("old checkout")
    shutil.copytree(lifecycle.source, old_source)
    folder = lifecycle.account("claude")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    marketplace = read_json(old_source / ".claude-plugin/marketplace.json")["name"]
    state["marketplaces"][marketplace] = str(old_source)
    state_file.write_text(json.dumps(state), encoding="utf-8")
    old_root = old_source / "plugins/legion"
    old_version = "0.0.1"
    manifest = read_json(old_root / "plugin.json")
    manifest["version"] = old_version
    (old_root / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (old_root / "pyproject.toml").unlink()
    old_copy = plugin_root("claude", folder)
    shutil.rmtree(old_copy)
    shutil.copytree(old_root, old_copy)
    lifecycle.publish_update()

    lifecycle.invoke("update", "--yes")

    lifecycle.assert_plugin("claude", folder, old_version)
    lifecycle.assert_plugin("claude", lifecycle.outlander("claude"), UPDATED)
    assert read_json(lifecycle.uv)["version"] == UPDATED
    assert read_json(lifecycle.uv)["extras"] == ["mcp", "teams"]


@pytest.mark.usefixtures("recorded_tool_commands")
def test_detached_replacement_passes_installed_teams_to_uv(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.install()
    lifecycle.invoke("setup", "--teams", "--yes")
    lifecycle.publish_update()
    tool = Path(os.environ["UV_TOOL_DIR"]) / "legion"
    monkeypatch.setattr(_uv_tool, "sys", SimpleNamespace(platform="win32", prefix=str(tool)))
    start = Mock()
    monkeypatch.setattr(_handover, "start", start)

    output = lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes").output

    assert "replacement scheduled" in output
    command, cleanup = start.call_args.args
    assert command[1:4] == ["tool", "install", f"{lifecycle.source / 'plugins/legion'}[mcp,teams]"]
    pins = Path(command[5])
    assert "keyring==25.7.0" in pins.read_text(encoding="utf-8")
    assert pins.parent in cleanup
    assert read_json(lifecycle.uv)["version"] == lifecycle.version


def test_invalid_marketplace_source_is_redacted(lifecycle: Lifecycle) -> None:
    source = "https://example.invalid/repo?access_token=synthetic-unique-marker"
    result = lifecycle.invoke("install", "--dry-run", "--source", source, code=1)
    for output in (result.stdout, result.stderr):
        assert "synthetic-unique-marker" not in output
        assert "example.invalid" not in output
    assert "local checkout or a GitHub owner/repository" in result.stderr
    assert not list(lifecycle.home.iterdir())


def test_install_requires_uv_to_apply(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    only_on_path(monkeypatch, lifecycle.bin_dir / "empty")
    assert "uv is missing" in lifecycle.invoke("install", "--dry-run").output
    assert "failed: uv is missing" in lifecycle.install(code=1).output
    assert not lifecycle.uv.exists()


def test_install_refuses_a_linked_legion_folder(lifecycle: Lifecycle) -> None:
    elsewhere = lifecycle.home.with_name("linked")
    elsewhere.mkdir()
    make_link(lifecycle.home / ".legion", elsewhere)
    assert "contains a link" in lifecycle.install(code=1).output
    assert not list(elsewhere.iterdir())
    assert not lifecycle.uv.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows schedules replacement from the installed uv environment")
@pytest.mark.integration
def test_update_from_the_installed_tool_waits_until_it_exits(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    lifecycle.invoke("setup", "--teams", "--yes")
    lifecycle.publish_update()
    installed = Path(os.environ["UV_TOOL_DIR"]) / "legion"
    shutil.copytree(sys.prefix, installed, dirs_exist_ok=True)
    python = installed / Path(sys.executable).relative_to(sys.prefix)
    args = ["--home", str(lifecycle.home), "update", "--source", str(lifecycle.source), "--yes"]
    child = subprocess.run([str(python), __file__, json.dumps(args), ""], capture_output=True, text=True, encoding="utf-8", check=True, timeout=30)
    code, output = json.loads(child.stdout)
    assert code == 0, output
    assert output.splitlines()[-1] == f"Legion command replacement scheduled. Check {lifecycle.home / _uv_tool.HANDOVER_LOG} before restarting."
    receipt = lifecycle.home / ".legion/uv-source"
    stop = lifecycle.home / ".legion/run/stop"
    deadline = time.monotonic() + 15
    while not receipt.is_file() or stop.exists():
        assert time.monotonic() < deadline, (lifecycle.home / ".legion/temp/uv-tool.log").read_text(encoding="utf-8")
        time.sleep(0.05)
    assert read_json(lifecycle.uv)["version"] == UPDATED
    commands = calls(lifecycle.uv.with_suffix(".log"))
    assert [command for command in commands if command[:2] == ["tool", "install"]][-1][2].endswith("[mcp,teams]")


@pytest.mark.integration
def test_fresh_install_with_clis(lifecycle: Lifecycle) -> None:
    lifecycle.enable(*CONFIG)
    result = lifecycle.install()
    ordered(
        result.output,
        "Install plan:",
        *(f"Install legion for {tool} in {lifecycle.outlander(tool)}" for tool in CONFIG),
        QUESTION + "\n",
        "claude plugin marketplace add",
        f"claude plugin install {PLUGIN}",
        f"codex plugin add {PLUGIN}",
        f"copilot plugin install {PLUGIN}",
        WAITING,
        "Results:",
        *(f"installed legion {lifecycle.version}" for _ in CONFIG),
        f"legion command {lifecycle.version} installed",
    )
    for tool in CONFIG:
        lifecycle.assert_plugin(tool, lifecycle.outlander(tool), lifecycle.version)
    assert read_json(lifecycle.uv) == {"version": lifecycle.version, "source": str(lifecycle.source / "plugins/legion"), "extras": ["mcp"]}
    assert not lifecycle.settings.exists()


@pytest.mark.integration
def test_repeat_install_skips_existing_plugins_and_uv(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    folder = lifecycle.outlander("codex")
    files = [folder / "fake-cli.json", plugin_root("codex", folder) / "plugin.json", lifecycle.uv]
    before = [path.read_bytes() for path in files]
    cli_log, uv_log = folder / "fake-cli.log", lifecycle.uv.with_suffix(".log")
    cli_count, uv_count = len(calls(cli_log)), len(calls(uv_log))
    result = lifecycle.install()
    assert result.output.splitlines() == ["Nothing to do. Legion is already installed for the available targets."]
    assert [path.read_bytes() for path in files] == before
    assert all("list" in args for args in calls(cli_log)[cli_count:])
    assert all(args[1] in ("list", "dir") for args in calls(uv_log)[uv_count:])
    assert not lifecycle.settings.exists()


@pytest.mark.integration
def test_unchanged_checkout_update_reports_it_is_current(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    result = lifecycle.invoke("update", "--source", str(lifecycle.source))
    assert result.output.splitlines()[-1] == "Legion is already up to date."
    assert "Planned changes" not in result.output


@pytest.mark.integration
def test_status_and_install_use_stock_default_folders(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude", "codex")
    overrides = {tool: lifecycle.home / f"override-{tool}" for tool in CONFIG}
    for tool, variable in CONFIG.items():
        monkeypatch.setenv(variable, str(overrides[tool]))
    lifecycle.add("claude")
    lifecycle.install()
    account = lifecycle.account("claude")
    claude, codex = (lifecycle.outlander(tool) for tool in ("claude", "codex"))
    logs = [folder / "fake-cli.log" for folder in (account, claude, codex)]
    before = [calls(log) for log in logs]
    result = lifecycle.invoke("status")
    ordered(
        result.output,
        "accounts\n",
        f"claude1  claude  local  {account}  legion {lifecycle.version}",
        "outlanders\n",
        f"claude  {claude}  legion {lifecycle.version}",
        f"codex  {codex}  legion {lifecycle.version}",
    )
    after = [calls(log) for log in logs]
    assert after[0][len(before[0]) :] == [["plugin", "list", "--json"], ["plugin", "marketplace", "list", "--json"]]
    assert after[1:] == before[1:]
    report = json.loads(lifecycle.invoke("status", "--json").output)
    assert [row["tool"] for row in report["outlanders"]] == ["claude", "codex"]
    assert [calls(log) for log in logs] == after
    assert not any(folder.exists() for folder in overrides.values())
    assert not lifecycle.outlander("copilot").exists()


@pytest.mark.integration
def test_install_repairs_unregistered_marketplace_with_cached_plugin(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    folder = lifecycle.outlander("claude")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    state["marketplaces"] = {}
    state_file.write_text(json.dumps(state), encoding="utf-8")
    assert f"claude  {folder}  legion {lifecycle.version}" in lifecycle.invoke("status").output
    result = lifecycle.install()
    ordered(result.output, "claude plugin marketplace add", f"claude plugin install {PLUGIN}")
    lifecycle.assert_plugin("claude", folder, lifecycle.version)


@pytest.mark.parametrize("tool", CONFIG)
@pytest.mark.usefixtures("recorded_tool_commands")
def test_install_enables_a_disabled_plugin_with_a_cached_version(lifecycle: Lifecycle, tool: str) -> None:
    lifecycle.enable(tool)
    lifecycle.install()
    folder = lifecycle.outlander(tool)
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    state["disabled"] = [PLUGIN]
    state_file.write_text(json.dumps(state), encoding="utf-8")
    assert f"{tool}  {folder}  legion {lifecycle.version}" in lifecycle.invoke("status").output
    result = lifecycle.install()
    assert f"{tool} plugin {'add' if tool == 'codex' else 'install'} {PLUGIN}" in result.output
    assert "plugin marketplace add" not in result.output
    assert read_json(state_file)["disabled"] == []


@pytest.mark.parametrize("fault", ["disabled", "orphaned"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_repairs_a_managed_cache_without_an_enabled_registration(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    folder = lifecycle.account("claude")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    if fault == "disabled":
        state["disabled"] = [PLUGIN]
    else:
        state["marketplaces"] = {}
    state_file.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(lifecycle.source))
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")
    first_run = lifecycle.invoke("status")
    assert read_json(state_file) == state
    lifecycle.invoke("setup", "--yes")
    repaired = read_json(state_file)
    assert repaired["marketplaces"]
    assert not repaired.get("disabled")
    assert "Some steps need approval. Run legion setup." in first_run.output


@pytest.mark.integration
def test_account_command_off_path_does_not_create_an_outlander(lifecycle: Lifecycle) -> None:
    folder = lifecycle.account("claude")
    private_bin = lifecycle.home / "registered bin"
    write_shim(private_bin, "claude", Path(__file__).with_name("fake_cli.py"))
    [command] = private_bin.iterdir()
    lifecycle.settings.parent.mkdir(parents=True)
    settings = {"schemaVersion": 1, "agents": [{"id": "claude1", "tool": "claude", "configDir": str(folder), "command": str(command)}], "channels": []}
    lifecycle.settings.write_text(json.dumps(settings), encoding="utf-8")
    lifecycle.install()
    lifecycle.assert_plugin("claude", folder, lifecycle.version)
    report = json.loads(lifecycle.invoke("status", "--json").output)
    assert report["outlanders"] == []
    assert not lifecycle.outlander("claude").exists()


@pytest.mark.integration
def test_uv_uses_registered_claude_copy_when_a_newer_cache_remains(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    folder = lifecycle.outlander("claude")
    active = plugin_root("claude", folder)
    stale = active / "stale/plugin.json"
    stale.parent.mkdir()
    stale.write_text('{"name":"legion","version":"999.0.0"}', encoding="utf-8")
    registration = {"plugins": {PLUGIN: [{"scope": "user", "installPath": str(active)}]}}
    (folder / "plugins/installed_plugins.json").write_text(json.dumps(registration), encoding="utf-8")
    assert f"claude  {folder}  legion {lifecycle.version}" in lifecycle.invoke("status").output
    lifecycle.uv.unlink()
    lifecycle.invoke("install", "--yes")
    assert read_json(lifecycle.uv) == {"version": lifecycle.version, "source": str(active), "extras": ["mcp"]}


@pytest.mark.integration
def test_outlander_keeps_a_manually_installed_wiki(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    folder = lifecycle.outlander("codex")
    wiki = "wiki@llm-wiki"
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    state["marketplaces"]["llm-wiki"] = str(lifecycle.source)
    state["plugins"].append(wiki)
    state_file.write_text(json.dumps(state), encoding="utf-8")
    root = plugin_root("codex", folder, wiki)
    root.mkdir(parents=True)
    (root / "plugin.json").write_text('{"name":"wiki","version":"1.0.0"}', encoding="utf-8")
    lifecycle.settings.parent.mkdir(parents=True, exist_ok=True)
    lifecycle.settings.write_text('{"schemaVersion":1,"agents":[],"channels":[],"knowledgeEnabled":true}', encoding="utf-8")
    lifecycle.invoke("update", "--yes")
    lifecycle.invoke_in_child("uninstall", answer="y\n")
    lifecycle.await_removal()
    assert read_json(state_file) == {"marketplaces": {"llm-wiki": str(lifecycle.source)}, "plugins": [wiki]}
    upgrades = [args for args in calls(folder / "fake-cli.log") if args[:3] == ["plugin", "marketplace", "upgrade"]]
    assert not upgrades  # A current local marketplace needs no upgrade.


@pytest.fixture
def knowledge_ready(lifecycle: Lifecycle) -> Lifecycle:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    folder = lifecycle.account("claude")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    wiki = "wiki@llm-wiki"
    state["marketplaces"]["llm-wiki"] = {"repo": "nvk/llm-wiki", "ref": "v1.0.0"}
    state["plugins"].append(wiki)
    state_file.write_text(json.dumps(state), encoding="utf-8")
    root = plugin_root("claude", folder, wiki)
    root.mkdir(parents=True)
    (root / "plugin.json").write_text('{"name":"wiki","version":"1.0.0"}', encoding="utf-8")

    lifecycle.invoke("setup", "--knowledge", "--yes")
    return lifecycle


@pytest.mark.usefixtures("recorded_tool_commands")
def test_knowledge_setup_after_add_keeps_the_home_unchanged_on_repeat(knowledge_ready: Lifecycle) -> None:
    lifecycle = knowledge_ready

    def home_snapshot() -> dict[Path, bytes | None]:
        return {path.relative_to(lifecycle.home): None if path.is_dir() else path.read_bytes() for path in lifecycle.home.rglob("*") if path.name != "fake-cli.log"}

    before = home_snapshot()
    lifecycle.invoke("setup", "--knowledge", "--yes")

    assert home_snapshot() == before
    assert before[Path(".legion/version")] == f"{lifecycle.version}\n".encode()


@pytest.mark.integration
def test_repeat_knowledge_setup_reports_the_hub_and_pinned_wiki_already_done(knowledge_ready: Lifecycle) -> None:
    lifecycle = knowledge_ready
    folder = lifecycle.account("claude")
    log = folder / "fake-cli.log"
    before = len(calls(log))
    output = lifecycle.invoke("setup", "--knowledge", "--yes").output
    assert f"skip: wiki@llm-wiki in {folder} (already done)" in output
    rows = output.split("Results:\n", 1)[1].splitlines()
    assert any(row.startswith("knowledge hub ") and row.endswith("  already done") for row in rows)
    assert any(row.startswith("claude1 knowledge ") and row.endswith("  already done") for row in rows)
    assert all("list" in args for args in calls(log)[before:])


@pytest.mark.usefixtures("recorded_tool_commands")
def test_knowledge_update_skips_guest_accounts(knowledge_ready: Lifecycle) -> None:
    env = knowledge_ready
    env.install()
    folder = env.home / ".legion/agents/claude-g"
    folder.mkdir()
    settings = read_json(env.settings)
    settings["agents"].append({"id": "claude-g", "tool": "claude", "configDir": str(folder), "worker": "container"})
    env.settings.write_text(json.dumps(settings), encoding="utf-8")
    env.publish_update()
    result = env.invoke("update", answer="y\n")
    assert "claude-g knowledge" not in result.output
    assert not (folder / "fake-cli.log").exists()


@pytest.mark.parametrize("missing", [None, "legion", "wiki"], ids=["ready", "legion-missing", "wiki-missing"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_status_after_version_change_reports_pending_work(knowledge_ready: Lifecycle, missing: str | None) -> None:
    lifecycle = knowledge_ready
    folder = lifecycle.account("claude")
    if missing == "legion":
        (plugin_root("claude", folder) / "plugin.json").unlink()
    elif missing == "wiki":
        state_file = folder / "fake-cli.json"
        state = read_json(state_file)
        state["plugins"].remove("wiki@llm-wiki")
        state_file.write_text(json.dumps(state), encoding="utf-8")
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")

    result = lifecycle.invoke("status")

    assert result.stderr == ""
    assert "Prepare the knowledge hub" not in result.output
    approval = "Some steps need approval. Run legion setup."
    if missing == "legion":
        ordered(result.output, "Finish plan:", "Install legion for claude", approval)
    elif missing == "wiki":
        ordered(result.output, "Ensure llm-wiki", approval)
    else:
        assert "Finish plan:" not in result.output
        assert approval not in result.output
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version


@pytest.mark.parametrize("answer", ["n\n", ""], ids=["no", "eof"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_declined_install_leaves_home_untouched(lifecycle: Lifecycle, answer: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    lifecycle.enable("claude")
    before = list(lifecycle.home.iterdir())
    changes = _lifecycle.plan(lifecycle.home, "install", source=lifecycle.source, source_explicit=True)
    monkeypatch.setattr(sys, "stdin", io.StringIO(answer))

    assert apply(changes).exit_code == 0

    ordered(capsys.readouterr().out, "Install plan:", "Install legion for claude in", QUESTION, "\nNothing changed. Run again with --yes to apply.\n")
    assert list(lifecycle.home.iterdir()) == before
    assert not lifecycle.uv.exists()
    assert all(args in (["tool", "list", "--color", "never"], ["tool", "dir", "--bin"]) for args in calls(lifecycle.uv.with_suffix(".log")))


@pytest.mark.integration
def test_add_new_account(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    folder = lifecycle.account("claude")
    run = lifecycle.home / ".legion/run"
    run.mkdir(parents=True)
    code = """
import sys, time
from pathlib import Path
from legion.core import _stop_event

home = Path(sys.argv[1])
with _stop_event.registered(home):
    (home / "registered").touch()
    while not _stop_event.stop_raised(home):
        time.sleep(0.02)
    (home / "stopped").touch()
"""
    with subprocess.Popen([sys.executable, "-c", code, str(lifecycle.home)]) as session:
        try:
            deadline = time.monotonic() + 10
            while not (lifecycle.home / "registered").exists():
                assert session.poll() is None
                assert time.monotonic() < deadline, "Session did not register"
                time.sleep(0.02)
            result = lifecycle.invoke("add", "claude", "--worker", "local", "--source", str(lifecycle.source), answer="y\n")
            assert session.poll() is None
            assert not (lifecycle.home / "stopped").exists()
            assert not _stop_event.stop_path(lifecycle.home).exists()
        finally:
            if session.poll() is None:
                session.kill()
    ordered(
        result.output,
        "Add Claude account claude1 on this machine.",
        str(folder),
        QUESTION,
        "claude plugin marketplace add",
        f"claude plugin install {PLUGIN}",
        "Results:",
        f"installed legion {lifecycle.version}",
        "Sign in:",
    )
    assert WAITING not in result.output
    assert result.output.count(QUESTION) == 1
    assert ["plugin", "marketplace", "add", lifecycle.source.as_posix()] in calls(folder / "fake-cli.log")
    [agent] = read_json(lifecycle.settings)["agents"]
    assert (agent["id"], agent["tool"], Path(agent["configDir"]).expanduser()) == ("claude1", "claude", folder)
    lifecycle.assert_plugin("claude", folder, lifecycle.version)
    assert not lifecycle.uv.exists()
    assert not lifecycle.outlander("claude").exists()


@pytest.mark.integration
def test_add_chooses_a_fresh_folder(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    old = lifecycle.account("codex")
    old.mkdir(parents=True)
    login = old / "auth.json"
    login.write_text("old login", encoding="utf-8")
    args = ("add", "codex", "--source", str(lifecycle.source))
    refused = lifecycle.invoke(*args, "--id", old.name, "--yes", code=1)
    assert "already has data" in refused.output
    assert not lifecycle.settings.exists()
    output = lifecycle.invoke(*args, "--yes").output
    fresh = old.with_name("codex2")
    assert "Add Codex account codex2 on this machine." in output
    assert str(fresh) in output
    assert "Sign in:" in output
    assert login.read_text(encoding="utf-8") == "old login"
    assert not (fresh / login.name).exists()


def test_account_configuration_requires_an_existing_account(lifecycle: Lifecycle) -> None:
    result = lifecycle.invoke("account", "add", "--id", "codex1", "--tool", "codex", code=1)
    assert "Create it with legion add codex" in result.output
    assert not lifecycle.settings.exists()


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("answer", [None, "n\n", "y\n"])
def test_explicit_local_add_is_account_scoped(lifecycle: Lifecycle, answer: str | None) -> None:
    lifecycle.enable("claude")
    result = lifecycle.invoke("add", "claude", "--worker", "local", "--source", str(lifecycle.source), answer=answer)
    ordered(result.output, "Add Claude account claude1 on this machine.", QUESTION)
    assert not lifecycle.uv.exists()
    assert not lifecycle.outlander("claude").exists()
    assert "Docker" not in result.output
    if answer == "y\n":
        assert result.output.splitlines()[-1].startswith("Sign in: ")
        assert read_json(lifecycle.settings)["agents"][0]["id"] == "claude1"
        assert "worker" not in read_json(lifecycle.settings)["agents"][0]
    else:
        assert not lifecycle.settings.exists()


@pytest.mark.usefixtures("recorded_tool_commands")
def test_add_refuses_a_changed_preview_before_installing(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    args = ["add", "claude", "--id", "claude-a", "--source", str(lifecycle.source)]
    preview = lifecycle.invoke(*args)
    approval = re.search(r"--approval ([0-9a-f]{64})", preview.output)
    assert approval is not None
    default = lifecycle.home / ".legion/agents/claude-a"
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text(json.dumps({"schemaVersion": 1, "channels": [], "agents": [{"id": "claude-a", "tool": "claude", "configDir": str(default)}]}), encoding="utf-8")
    output = lifecycle.invoke(*args, "--approval", approval[1], "--yes", code=1).output
    assert "The add plan changed." in output
    assert not default.exists()
    assert not lifecycle.uv.exists()


@pytest.mark.usefixtures("recorded_tool_commands")
def test_add_finishes_partial_account_with_knowledge_work_scoped_to_its_folder(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    other = lifecycle.home / ".legion/agents/claude-other"
    other.mkdir(parents=True)
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text(
        json.dumps({"schemaVersion": 1, "knowledgeEnabled": True, "channels": [], "agents": [{"id": "claude-other", "tool": "claude", "configDir": str(other)}]}),
        encoding="utf-8",
    )
    args = ["add", "claude", "--id", "claude1", "--source", str(lifecycle.source), "--yes"]
    monkeypatch.setenv("FAKE_CLI_FAIL", "plugin install")
    result = lifecycle.invoke(*args, code=1)
    assert "Add failed." in result.output
    assert [row["id"] for row in read_json(lifecycle.settings)["agents"]] == ["claude-other", "claude1"]
    assert not (other / "fake-cli.log").exists()
    monkeypatch.delenv("FAKE_CLI_FAIL")
    preview = lifecycle.invoke(*args[:-1])
    ordered(preview.output, "Ensure llm-wiki for claude1", QUESTION, "Nothing changed.")
    assert "claude-other" not in preview.output
    # The bundled fake only installs local marketplace copies. Seed the stock
    # tool's remote wiki registration to exercise the ready-plugin retry.
    folder = lifecycle.account("claude")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    state["marketplaces"]["llm-wiki"] = {"repo": "nvk/llm-wiki", "ref": "v1.0.0"}
    state["plugins"].append("wiki@llm-wiki")
    state_file.write_text(json.dumps(state), encoding="utf-8")
    root = plugin_root("claude", folder, "wiki@llm-wiki")
    root.mkdir(parents=True)
    (root / "plugin.json").write_text('{"name":"wiki","version":"1.0.0"}', encoding="utf-8")
    result = lifecycle.invoke(*args)
    assert "Sign in:" in result.output
    assert "Ensure llm-wiki" not in result.output
    assert read_json(plugin_root("claude", folder) / "plugin.json")["version"] == lifecycle.version
    assert read_json(state_file)["plugins"] == ["wiki@llm-wiki", PLUGIN]
    assert not (other / "fake-cli.log").exists()
    assert not (lifecycle.home / ".legion/knowledge").exists()
    assert not lifecycle.uv.exists()


@pytest.mark.parametrize("answer", [None, "n\n", "y\n"])
def test_container_add_uses_only_approved_prerequisites_and_profile(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, answer: str | None) -> None:
    folder = lifecycle.account("codex")
    actions: list[str] = []
    steps = [_container.Prerequisite(tool="devcontainer", hint="Install the Dev Container CLI: npm install -g @devcontainers/cli", command=["npm", "install", "-g", "@devcontainers/cli"])]

    def install(approved: list[_container.Prerequisite]) -> None:
        assert approved == steps
        actions.append("install")
        assert not lifecycle.settings.exists()
        assert not folder.exists()

    monkeypatch.chdir(lifecycle.home.anchor)
    monkeypatch.setattr(_container, "container_prerequisites", lambda: steps)
    monkeypatch.setattr(_container, "apply_prerequisites", install)
    result = lifecycle.invoke("add", "codex", "--worker", "container", answer=answer)
    ordered(result.output, "Add Codex account codex1 in a local container.", steps[0].hint, str(folder), QUESTION)
    assert not lifecycle.uv.exists()
    if answer == "y\n":
        assert actions == ["install"]
        assert (folder / "config.toml").read_text(encoding="utf-8") == 'cli_auth_credentials_store = "file"\n'
        assert read_json(lifecycle.settings)["agents"][0]["worker"] == "container"
        assert result.output.splitlines()[-1].endswith("worker signin container --account codex1")
    else:
        assert not actions
        assert not lifecycle.settings.exists()
        assert not folder.exists()


@pytest.mark.parametrize("explicit_home", [False, True])
def test_container_add_retries_an_occupied_folder_with_one_fresh_id(lifecycle: Lifecycle, tmp_path: Path, explicit_home: bool) -> None:
    home = tmp_path / "alternate home" if explicit_home else lifecycle.home
    occupied = home / ".legion/agents/codex1"
    occupied.mkdir(parents=True)
    keep = occupied / "keep.txt"
    keep.write_text("preserve this profile", encoding="utf-8")
    home_args = ["--home", str(home)] if explicit_home else []

    result = CliRunner().invoke(main, [*home_args, "add", "codex", "--id", "codex1", "--worker", "container", "--yes"])

    assert result.exit_code == 1, result.output
    assert "is occupied" in result.output
    prefix = f"legion --home '{home}'" if explicit_home else "legion"
    assert result.output.splitlines()[-1] == f"Retry: {prefix} add codex --id codex2 --worker container"
    assert result.output.count(" add codex ") == 1
    assert list(occupied.iterdir()) == [keep]
    assert keep.read_text(encoding="utf-8") == "preserve this profile"
    assert not (home / ".legion/agents/codex2").exists()


def test_container_add_leaves_owner_prerequisites_as_instructions(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    docker = _container.Prerequisite(tool="docker", hint="Run sudo apt-get install docker.io yourself, then start Docker.", command=["sudo", "apt-get", "install", "docker.io"], owner_only=True)
    cli = _container.Prerequisite(tool="devcontainer", hint="Install the Dev Container CLI: npm install -g @devcontainers/cli", command=["npm", "install", "-g", "@devcontainers/cli"])
    install = Mock()
    monkeypatch.setattr(_container, "container_prerequisites", lambda: [docker, cli])
    monkeypatch.setattr(_container, "apply_prerequisites", install)

    result = lifecycle.invoke("add", "codex", "--worker", "container", answer="y\n", code=1)

    ordered(result.output, docker.hint, cli.hint, QUESTION)
    install.assert_not_called()
    assert not lifecycle.account("codex").exists()
    assert not lifecycle.settings.exists()
    assert result.output.splitlines()[-1].endswith("add codex --id codex1 --worker container")


def test_container_add_rechecks_prerequisites_when_none_were_listed(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_container, "container_prerequisites", list)

    def refuse(approved: list[_container.Prerequisite]) -> None:
        assert not approved
        raise ValueError("Start the local Docker engine.")

    monkeypatch.setattr(_container, "apply_prerequisites", refuse)
    result = lifecycle.invoke("add", "codex", "--worker", "container", "--yes", code=1)
    assert "Start the local Docker engine." in result.output
    assert result.output.splitlines()[-1].endswith("add codex --id codex1 --worker container")
    assert not lifecycle.settings.exists()


def test_container_add_refuses_a_native_linux_login_with_the_wrong_uid(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(lifecycle.home.anchor)
    monkeypatch.setenv("DOCKER_HOST", "unix:///fixture.sock")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setattr(_container, "current_platform", lambda: "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 1001, raising=False)
    monkeypatch.setattr(_container, "find_command", lambda name: lifecycle.home / name)
    monkeypatch.setattr(_contained, "run_command", lambda *_args: RunResult(exit_code=0, output="native", error="", timed_out=False))
    monkeypatch.setattr(_container, "container_prerequisites", list)
    monkeypatch.setattr(_container, "apply_prerequisites", lambda _steps: None)

    result = lifecycle.invoke("add", "codex", "--worker", "container", "--yes", code=1)

    assert "Use a Linux login with UID 1000" in result.output
    assert not lifecycle.settings.exists()
    assert not lifecycle.account("codex").exists()


@pytest.mark.parametrize("failed_file", ["settings", "config"])
def test_container_add_retries_the_same_id_after_a_write_failure(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, failed_file: str) -> None:
    monkeypatch.chdir(lifecycle.home.anchor)
    monkeypatch.setattr(_container, "container_prerequisites", list)
    monkeypatch.setattr(_container, "apply_prerequisites", lambda _steps: None)
    args = ["add", "codex", "--id", "codex1", "--worker", "container", "--yes"]
    folder = lifecycle.account("codex")
    target_file = lifecycle.settings if failed_file == "settings" else folder / "config.toml"
    replace = Path.replace

    def fail_replace(file: Path, target: Path) -> Path:
        if target == target_file:
            raise OSError("fixture replacement failed")
        return replace(file, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_replace)
        failure = lifecycle.invoke(*args, code=1)
    assert failure.output.splitlines()[-1].endswith("add codex --id codex1 --worker container")
    assert not target_file.exists()
    assert lifecycle.settings.exists() == (failed_file == "config")
    assert folder.exists() == (failed_file == "config")

    retry = lifecycle.invoke(*args)
    assert retry.output.splitlines()[-1].endswith("worker signin container --account codex1")
    assert (folder / "config.toml").is_file()
    assert [row["id"] for row in read_json(lifecycle.settings)["agents"]] == ["codex1"]


def test_container_signin_routes_to_container_service(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    def signin(home: Path, account_id: str) -> int:
        assert home == lifecycle.home
        assert account_id == "codex-box"
        return 4

    monkeypatch.setattr(_container, "container_signin", signin)
    lifecycle.invoke("worker", "signin", "container", "--account", "codex-box", code=4)


@pytest.mark.integration
def test_add_reports_plugin_failure_and_exits_one(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    monkeypatch.setenv("FAKE_CLI_FAIL", "plugin install")
    result = lifecycle.invoke("add", "claude", "--source", str(lifecycle.source), "--yes", code=1)
    folder = lifecycle.account("claude")
    ordered(result.output, "fake claude: plugin install failed", "Results:", "claude1", str(folder), "failed: claude exited 1", "Add failed.")
    assert read_json(lifecycle.settings)["agents"][0]["id"] == "claude1"
    assert not (plugin_root("claude", folder) / "plugin.json").exists()
    assert not lifecycle.uv.exists()


@pytest.mark.integration
def test_setup_with_nothing_to_do(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    lifecycle.invoke("setup", "--yes")
    folder = lifecycle.account("claude")
    files = [lifecycle.settings, folder / "fake-cli.json", lifecycle.uv]
    before = [path.read_bytes() for path in files]
    result = lifecycle.invoke("setup")
    assert result.output.splitlines() == [f"skip: attribution in {folder} (already done)", "Nothing to do."]
    assert [path.read_bytes() for path in files] == before
    lifecycle.assert_plugin("claude", folder, lifecycle.version)


@pytest.mark.parametrize("existing", [None, {"commit": "Custom attribution"}], ids=["new", "owner-value"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_fills_missing_claude_attribution(lifecycle: Lifecycle, existing: dict[str, str] | None) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    folder = lifecycle.account("claude")
    settings_file = folder / "settings.json"
    expected = {"commit": "", "pr": ""}
    if existing is not None:
        settings = read_json(settings_file)
        settings["attribution"] = existing
        settings["permissions"]["allow"].append("Read")
        settings_file.write_text(json.dumps(settings), encoding="utf-8")
        expected.update(existing)
        lifecycle.invoke("setup", "--yes")
        assert "Read" in read_json(settings_file)["permissions"]["allow"]
    assert read_json(settings_file)["attribution"] == expected
    before = settings_file.read_bytes()
    written = settings_file.stat().st_mtime_ns
    result = lifecycle.invoke("setup", "--yes")
    assert f"skip: attribution in {folder} (already done)" in result.output
    assert settings_file.read_bytes() == before
    assert settings_file.stat().st_mtime_ns == written


@pytest.mark.integration
def test_plain_install_uses_the_newest_copy_once(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    claude = lifecycle.outlander("claude")
    lifecycle.install()
    lifecycle.enable("codex")
    codex = lifecycle.outlander("codex")
    codex.mkdir()
    (codex / "fake-cli.json").write_text(json.dumps({"marketplaces": {"ps-legion-marketplace": str(lifecycle.source)}, "plugins": []}), encoding="utf-8")
    lifecycle.publish_update()
    lifecycle.uv.unlink()
    log = lifecycle.uv.with_suffix(".log")
    count = len(calls(log))
    lifecycle.invoke("install", "--yes")
    lifecycle.assert_plugin("claude", claude, lifecycle.version)
    lifecycle.assert_plugin("codex", lifecycle.outlander("codex"), UPDATED)
    assert read_json(lifecycle.uv)["version"] == UPDATED
    assert [args[:2] for args in calls(log)[count:]].count(["tool", "install"]) == 1


@pytest.mark.usefixtures("recorded_tool_commands")
def test_first_run_finishes_safe_steps_once(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    notes = lifecycle.settings.with_name("notes.md")
    notes.unlink()
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")
    folder = lifecycle.account("claude")
    (plugin_root("claude", folder) / "plugin.json").unlink()
    result = lifecycle.invoke("status")
    ordered(result.output, "Finish plan", "Create notes", "Results:", "need approval. Run legion setup.", "accounts")
    assert QUESTION not in result.output
    assert notes.is_file()
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version
    assert not (plugin_root("claude", folder) / "plugin.json").exists()
    assert "Finish plan" not in lifecycle.invoke("status").output


@pytest.mark.parametrize("args", [("validate",), ("status", "--json")])
def test_first_run_preserves_machine_output(lifecycle: Lifecycle, args: tuple[str, ...]) -> None:
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text('{"schemaVersion":1,"agents":[],"channels":[]}', encoding="utf-8")
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")
    result = lifecycle.invoke(*args)
    if args[0] == "validate":
        assert result.output == ""
    else:
        assert json.loads(result.output)["accounts"] == []
    assert stamp.read_text(encoding="utf-8").strip() == "0.0.1"
    assert not lifecycle.settings.with_name("notes.md").exists()


@pytest.mark.usefixtures("recorded_tool_commands")
def test_setup_decline_leaves_knowledge_and_settings_untouched(lifecycle: Lifecycle) -> None:
    result = lifecycle.invoke("setup", "--knowledge", answer="")
    ordered(result.output, "Setup plan:", "Turn knowledge on", QUESTION, "\nNothing changed. Run again with --yes to apply.\n")
    assert list(lifecycle.home.iterdir()) == []


@pytest.mark.integration
def test_explicit_setup_runs_the_home_version_check(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    stamp = lifecycle.home / ".legion/version"
    stamp.write_bytes(b"0.0.1\n")

    result = lifecycle.invoke("setup", answer="n\n")
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version
    assert "Create Guardian" not in result.output


@pytest.mark.integration
def test_setup_leaves_an_existing_guardian_alone(lifecycle: Lifecycle) -> None:
    profile = create_guardian(lifecycle.home, "from-launch", "# From launch\n")
    lifecycle.invoke("setup", "--yes")
    assert list(profile.parents[1].iterdir()) == [profile.parent]
    assert profile.read_bytes() == b"# From launch\n"


@pytest.mark.integration
def test_setup_add_and_first_run_leave_guardian_creation_to_launch(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    notes = lifecycle.settings.with_name("notes.md")
    notes.parent.mkdir(parents=True)
    original = b"## Communication\nSpeak plainly.\n"
    notes.write_bytes(original)

    for result in (lifecycle.add("claude"), lifecycle.invoke("setup", "--yes")):
        assert "Create Guardian" not in result.output
    (lifecycle.home / ".legion/version").write_text("0.0.1\n", encoding="utf-8")
    result = lifecycle.invoke("status")
    assert "Create Guardian" not in result.output
    assert QUESTION not in result.output
    assert not (lifecycle.home / ".legion/guardians").exists()
    assert notes.read_bytes() == original


@pytest.mark.integration
def test_setup_preserves_unrelated_settings_validation(lifecycle: Lifecycle) -> None:
    lifecycle.settings.parent.mkdir(parents=True)
    original = b'{"schemaVersion":1,"agents":[],"channels":[],"unexpected":true}'
    lifecycle.settings.write_bytes(original)
    result = lifecycle.invoke("setup", "--yes", code=1)
    assert "Fix invalid settings" in result.stderr
    assert not (lifecycle.home / ".legion/guardians").exists()
    assert lifecycle.settings.read_bytes() == original


@pytest.mark.integration
def test_first_run_failure_retries_and_runs_the_verb(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    notes = lifecycle.settings.with_name("notes.md")
    notes.unlink()
    notes.mkdir()
    stamp = lifecycle.home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")
    result = lifecycle.invoke("status")
    assert "First-run check:" in result.stderr
    assert "accounts" in result.stdout
    assert stamp.read_text(encoding="utf-8").strip() == "0.0.1"
    notes.rmdir()
    assert "Finish plan" in lifecycle.invoke("status").output
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version


@pytest.fixture
def old_channel_rows(lifecycle: Lifecycle) -> dict[Path, bytes]:
    path = lifecycle.settings
    path.parent.mkdir(parents=True, exist_ok=True)
    data = read_json(path) if path.exists() else {"schemaVersion": 1, "agents": []}
    data["channels"] = [{"id": "main", "kind": "telegram", "target": "1", "accounts": ["claude1"]}]
    path.write_text(json.dumps(data), encoding="utf-8")
    return {path: path.read_bytes()}


def assert_owner_data_unchanged(files: dict[Path, bytes]) -> None:
    assert {file: file.read_bytes() for file in files} == files


def assert_only_old_rows_error(result: Result) -> None:
    assert result.stdout == ""
    assert result.stderr == OLD_CHANNEL_ROWS + "\n"


@pytest.mark.integration
def test_first_launch_on_old_rows_prints_only_the_line_and_writes_no_stamp(lifecycle: Lifecycle, launch_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    data = read_json(lifecycle.settings)
    data["channels"] = [
        {"id": "main", "kind": "telegram", "target": "1", "accounts": ["claude1"]},
        {"id": "other", "kind": "telegram", "target": "2", "guardian": "elsewhere"},
    ]
    lifecycle.settings.write_text(json.dumps(data), encoding="utf-8")
    stamp = lifecycle.home / ".legion/version"
    stamp.write_bytes(b"0.0.1\n")
    (lifecycle.home / ".legion/run").mkdir(exist_ok=True)
    history = lifecycle.home / ".legion/state/overseer-launches.json"
    history.parent.mkdir(exist_ok=True)
    history.write_bytes(b"{}\n")
    assignment = launch_repo / ".legion/guardian"
    profile = lifecycle.home / ".legion/guardians/fixture/profile.md"
    files = {path: path.read_bytes() for path in (lifecycle.settings, stamp, history, assignment, profile)}
    monkeypatch.chdir(launch_repo)

    assert_only_old_rows_error(lifecycle.invoke(code=1))
    assert_owner_data_unchanged(files)

    row = data["channels"][0]
    del row["accounts"]
    row["guardian"] = "fixture"
    lifecycle.settings.write_text(json.dumps(data), encoding="utf-8")
    folder = lifecycle.home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    fake = lifecycle.bin_dir / "launch.py"
    fake.write_text(
        f"import runpy, sys\nif sys.argv[2] == 'plugin':\n    runpy.run_path({fake_cli.__file__!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    write_shim(lifecycle.bin_dir, "claude", fake)
    assert "launched claude1 (claude)" in lifecycle.invoke().stdout
    assert stamp.read_text(encoding="utf-8").strip() == lifecycle.version


def test_setup_on_old_rows_prints_only_the_line_and_exits_nonzero(lifecycle: Lifecycle, old_channel_rows: dict[Path, bytes]) -> None:
    stamp = lifecycle.home / ".legion/version"
    stamp.write_bytes(b"0.0.1\n")
    old_channel_rows[stamp] = stamp.read_bytes()
    assert_only_old_rows_error(lifecycle.invoke("setup", "--yes", code=1))
    assert_owner_data_unchanged(old_channel_rows)
    assert not lifecycle.settings.with_name("notes.md").exists()


def test_update_by_the_new_binary_on_old_rows_prints_the_line_and_changes_nothing(lifecycle: Lifecycle, old_channel_rows: dict[Path, bytes]) -> None:
    stamp = lifecycle.home / ".legion/version"
    stamp.write_bytes(b"0.0.1\n")
    old_channel_rows[stamp] = stamp.read_bytes()
    result = lifecycle.invoke("update", "--yes", code=1)
    assert result.stdout == "Checking the update source...\n"
    assert result.stderr == f"Update failed. {OLD_CHANNEL_ROWS}\n"
    assert_owner_data_unchanged(old_channel_rows)
    assert not lifecycle.uv.exists()


@pytest.mark.parametrize("old_rows", [False, True])
@pytest.mark.integration
def test_update_on_malformed_settings_keeps_the_framed_error_and_uninstall_keeps_the_skip_notice(lifecycle: Lifecycle, old_channel_rows: dict[Path, bytes], old_rows: bool) -> None:
    if old_rows:
        reason = OLD_CHANNEL_ROWS
    else:
        old_channel_rows[lifecycle.settings] = b"{broken"
        lifecycle.settings.write_bytes(b"{broken")
        result = lifecycle.invoke("update", "--yes", code=1)
        assert result.stderr.startswith(f"Update failed. Fix invalid settings in {lifecycle.settings}: $: ")
        reason = "$: "
    result = lifecycle.invoke("uninstall", "--dry-run")
    assert f"skip: account folders (settings invalid: {reason}" in result.stdout
    assert_owner_data_unchanged(old_channel_rows)


@pytest.mark.parametrize("guardians", [0, 1, 2])
@pytest.mark.integration
def test_old_rows_from_legion_and_pick_print_one_line_for_zero_one_and_several_guardians(
    lifecycle: Lifecycle, old_channel_rows: dict[Path, bytes], configured_repo: Path, monkeypatch: pytest.MonkeyPatch, guardians: int
) -> None:
    stamp = lifecycle.home / ".legion/version"
    stamp.write_bytes(b"0.0.1\n")
    old_channel_rows[stamp] = stamp.read_bytes()
    for index in range(guardians):
        profile = create_guardian(lifecycle.home, f"fixture-{index}", "# Fixture\n")
        old_channel_rows[profile] = profile.read_bytes()
    monkeypatch.chdir(configured_repo)
    for args in ((), ("pick",)):
        assert_only_old_rows_error(lifecycle.invoke(*args, code=1))
    status = lifecycle.invoke("status")
    assert status.stderr == ""
    assert status.stdout.splitlines().count(OLD_CHANNEL_ROWS) == 1
    assert json.loads(lifecycle.invoke("status", "--json").stdout)["settings"]["state"] == "outdated"
    assert_owner_data_unchanged(old_channel_rows)
    assert not (configured_repo / ".legion/guardian").exists()
    assert not (lifecycle.home / ".legion/state/overseer-launches.json").exists()


@pytest.fixture
def installed_accounts(lifecycle: Lifecycle) -> Lifecycle:
    lifecycle.enable("claude", "codex")
    lifecycle.install()
    lifecycle.add("claude")
    lifecycle.add("codex")
    return lifecycle


@pytest.mark.integration
def test_update_across_accounts_and_outlanders(installed_accounts: Lifecycle) -> None:
    env = installed_accounts
    env.publish_update()
    assert reserve(env.home, "working")
    count = len(calls(env.uv.with_suffix(".log")))
    result = env.invoke("update", answer="y\n")
    targets = [(tool, folder) for tool in ("claude", "codex") for folder in (env.outlander(tool), env.account(tool))]
    ordered(
        result.output,
        "Warning: dispatch working (claude-a, started pending)",
        "Settle any outstanding result with legion collect working before reusing its worktree.",
        "Planned changes",
        *(f"Update the {tool.capitalize()} plugin for " for tool, _ in targets),
        QUESTION + "\n",
        WAITING,
        f"Installing Legion {UPDATED}...",
        "Legion updated.",
    )
    assert "Results:" not in result.output
    assert result.output.count(QUESTION) == 1
    for tool, folder in targets:
        env.assert_plugin(tool, folder, UPDATED)
    assert read_json(env.uv)["version"] == UPDATED
    assert [args[:2] for args in calls(env.uv.with_suffix(".log"))[count:]].count(["tool", "install"]) == 1
    assert {agent["id"] for agent in read_json(env.settings)["agents"]} == {"claude1", "codex1"}


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.integration
def test_update_reports_tool_progress(lifecycle: Lifecycle, dry_run: bool) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    lifecycle.publish_update()
    result = lifecycle.invoke("update", "--source", str(lifecycle.source), "--dry-run" if dry_run else "--yes")
    ordered(result.output, "Checking the update source...", "Checking Codex marketplaces", "Checking Codex plugins", "Planned changes")
    if not dry_run:
        ordered(result.output, "Planned changes", "Updating the Codex plugin", f"Installing Legion {UPDATED}...")
    for noise in ("Results:", "checked:", "CODEX_HOME=", "uv tool install"):
        assert noise not in result.output
    assert result.output.splitlines()[-1] == ("Preview complete. Nothing changed." if dry_run else "Legion updated.")


@pytest.mark.parametrize(
    ("flag", "stall", "command"),
    [("--dry-run", "marketplace list", "plugin marketplace list"), ("--yes", "marketplace remove", "plugin marketplace remove")],
)
@pytest.mark.integration
def test_update_stops_on_a_tool_timeout(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, flag: str, stall: str, command: str) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    lifecycle.publish_update()
    monkeypatch.setattr(_lifecycle, "COMMAND_SECONDS", 3)
    monkeypatch.delenv("LEGION_HOME", raising=False)
    monkeypatch.setenv("FAKE_CLI_STALL", stall)
    folder = lifecycle.outlander("codex")
    log = folder / "fake-cli.log"
    count = len(calls(log))
    output = lifecycle.invoke("update", "--source", str(lifecycle.source), flag, code=1).output
    ordered(output, "Checking the update source...", "Checking Codex marketplaces", "timed out")
    assert command in [" ".join(args[: len(command.split())]) for args in calls(log)[count:]]
    assert read_json(lifecycle.uv)["version"] == lifecycle.version
    if flag == "--dry-run":
        assert output.splitlines()[-1] == f"Update failed while checking Codex marketplaces for {folder} (timed out)."
        lifecycle.assert_plugin("codex", folder, lifecycle.version)
    else:
        ordered(output, f"Updating the Codex plugin for {folder}...", f"Codex for {folder} failed: the tool timed out.")
        assert output.splitlines()[-1] == "Update incomplete. Earlier steps may have succeeded. Run legion update again."
        assert not plugin_root("codex", folder).exists()
        monkeypatch.delenv("FAKE_CLI_STALL")
        lifecycle.invoke("update", "--source", str(lifecycle.source), "--yes")
        lifecycle.assert_plugin("codex", folder, UPDATED)


@pytest.mark.usefixtures("recorded_tool_commands")
@pytest.mark.parametrize("scheduled", [False, pytest.param(True, marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows handover"))])
def test_update_with_a_failed_target(installed_accounts: Lifecycle, monkeypatch: pytest.MonkeyPatch, scheduled: bool) -> None:
    env = installed_accounts
    env.publish_update()
    monkeypatch.setenv("FAKE_CLI_FAIL", "plugin update")
    monkeypatch.setenv("FAKE_CLI_FAIL_FOLDER", str(env.account("claude")))
    handovers: list[str] = []
    if scheduled:
        monkeypatch.setattr(_uv_tool, "running_from_tool", lambda _uv: True)

        def start(_command: list[str], _cleanup: list[Path], *, update_version: str, **_options: object) -> None:
            handovers.append(update_version)

        monkeypatch.setattr(_uv_tool._handover, "start", start)
    result = env.invoke("update", answer="y\n", code=1)
    ordered(
        result.output,
        QUESTION + "\n",
        "Updating the Claude plugin for claude1",
        "failed: the tool exited with code 1",
        "Updating the Codex plugin",
        WAITING,
    )
    assert "FAKE_CLI_FAIL" not in result.output
    assert "fake claude: plugin update failed" not in result.output
    if scheduled:
        assert handovers == [UPDATED]
        assert result.output.splitlines()[-1] == f"Legion command replacement scheduled. Check {env.home / _uv_tool.HANDOVER_LOG} before restarting."
    else:
        assert result.output.splitlines()[-1] == "Update incomplete. Earlier steps may have succeeded. Run legion update again."
    env.assert_plugin("claude", env.outlander("claude"), UPDATED)
    env.assert_plugin("claude", env.account("claude"), env.version)
    for folder in (env.outlander("codex"), env.account("codex")):
        env.assert_plugin("codex", folder, UPDATED)
<<<<<<< HEAD
    assert read_json(env.uv) == {"version": UPDATED, "source": str(plugin_root("claude", env.outlander("claude"))), "extras": ["mcp"]}
=======
    assert read_json(env.uv)["version"] == (env.version if scheduled else UPDATED)
>>>>>>> main


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows refuses updates from a registered session")
@pytest.mark.integration
def test_windows_update_refuses_a_registered_ancestor(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    run = lifecycle.home / ".legion/run"
    registration = run / f"{os.getpid()}.pid"
    registration.write_text(str(os.getpid()), encoding="ascii")
    before = lifecycle.uv.read_bytes()
    output = lifecycle.invoke_in_child("update", answer="y\n", code=1)
    assert output.splitlines() == [
        "Checking the update source...",
        "Update failed. Close this Legion session, run `legion update` from a terminal, then reopen Legion.",
    ]
    assert registration.is_file()
    assert lifecycle.uv.read_bytes() == before
    assert not (run / "stop").exists()


@pytest.mark.integration
def test_uninstall_and_repeat_keep_accounts_and_settings(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    lifecycle.add("codex")
    account, outlander = lifecycle.account("codex"), lifecycle.outlander("codex")
    login = account / "login.json"
    login.write_text('{"fixture":true}', encoding="utf-8")
    settings = lifecycle.settings.read_bytes()
    result = lifecycle.invoke_in_child("uninstall", answer="y\n")
    ordered(result, "Uninstall plan:", QUESTION, WAITING, f"codex plugin remove {PLUGIN}", "Results:", REMOVAL)
    assert result.count(QUESTION) == 1
    lifecycle.await_removal()
    for folder in (account, outlander):
        assert not (plugin_root("codex", folder) / "plugin.json").exists()
        assert read_json(folder / "fake-cli.json") == {"marketplaces": {}, "plugins": []}
        ordered("\n".join(" ".join(args) for args in calls(folder / "fake-cli.log")), f"plugin remove {PLUGIN}", "plugin marketplace remove ps-legion-marketplace")
    assert lifecycle.settings.read_bytes() == settings
    assert login.read_text(encoding="utf-8") == '{"fixture":true}'
    repeat = lifecycle.invoke_in_child("uninstall", answer="")
    assert "skip: uninstall (already done)" in repeat
    assert QUESTION not in repeat
    assert calls(lifecycle.uv.with_suffix(".log")).count(["tool", "uninstall", "legion"]) == 1
    assert lifecycle.settings.read_bytes() == settings
    assert login.is_file()


@pytest.mark.integration
def test_purge_with_separate_hub_approval_removes_the_hub(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.add("claude")
    legion = lifecycle.home / ".legion"
    hub = legion / "knowledge"
    hub.mkdir()
    (hub / "keep.md").write_text("hub fixture", encoding="utf-8")
    pointer = lifecycle.home / ".config/llm-wiki/config.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"hub_path":"~/.legion/knowledge"}', encoding="utf-8")
    result = lifecycle.invoke_in_child("uninstall", "--purge", answer="y\ny\n")
    ordered(
        result,
        f"Remove folder: {legion}",
        "Asked separately: the knowledge hub",
        QUESTION,
        WAITING,
        f"claude plugin uninstall {PLUGIN}",
        "Also delete the knowledge hub in ~/.legion/knowledge? [y/N] ",
        "Results:",
        PURGE,
    )
    lifecycle.await_removal(legion)
    assert not pointer.exists()
    outlander = lifecycle.outlander("claude")
    assert outlander.is_dir()
    assert read_json(outlander / "fake-cli.json") == {"marketplaces": {}, "plugins": []}


@pytest.mark.parametrize("answer", ["n\n", ""], ids=["no", "eof"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_purge_keeps_the_hub_without_separate_approval(lifecycle: Lifecycle, answer: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home = lifecycle.home
    hub = home / ".legion/knowledge"
    hub.mkdir(parents=True)
    note = hub / "keep.md"
    note.write_text("keep this", encoding="utf-8")
    pointer = home / ".config/llm-wiki/config.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text('{"hub_path":"~/.legion/knowledge"}', encoding="utf-8")
    other = home / ".legion/configuration"
    other.mkdir()
    monkeypatch.setattr(sys, "stdin", io.StringIO(answer))
    start = Mock()
    monkeypatch.setattr(subprocess, "Popen", start)

    assert _lifecycle.uninstall(home, purge=True, dry_run=False, yes=True) == 0

    assert "Also delete the knowledge hub" in capsys.readouterr().out
    assert note.read_text(encoding="utf-8") == "keep this"
    assert read_json(pointer) == {"hub_path": "~/.legion/knowledge"}
    if sys.platform == "win32":
        purge = json.loads(start.call_args.args[0][-1])[3]
        assert str(other) in purge
        assert str(hub) not in purge
        assert str(hub.parent) not in purge
    else:
        assert list(hub.parent.iterdir()) == [hub]


@pytest.mark.parametrize("answer", ["n\n", ""], ids=["no", "eof"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_uninstall_decline_keeps_installations(installed_accounts: Lifecycle, answer: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    env = installed_accounts
    monkeypatch.setattr(sys, "stdin", io.StringIO(answer))
    assert _lifecycle.uninstall(env.home, purge=False, dry_run=False, yes=False) == 0
    output = capsys.readouterr().out
    ordered(output, "Uninstall plan:", QUESTION, "Nothing changed. Run again with --yes to apply.")
    assert f"\n{WAITING}\n" not in output
    assert env.uv.exists()
    env.assert_plugin("codex", env.account("codex"), env.version)


@pytest.mark.integration
def test_uninstall_continues_after_a_failed_target(installed_accounts: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    env = installed_accounts
    monkeypatch.setenv("FAKE_CLI_FAIL", "plugin uninstall")
    monkeypatch.setenv("FAKE_CLI_FAIL_FOLDER", str(env.account("claude")))
    output = env.invoke_in_child("uninstall", answer="y\n", code=1)
    ordered(output, WAITING, "fake claude: plugin uninstall failed", f"codex plugin remove {PLUGIN}", "Results:", "failed: claude exited 1", "Uninstall failed.")
    env.await_removal()
    env.assert_plugin("claude", env.account("claude"), env.version)
    for folder in (env.outlander("codex"), env.account("codex")):
        assert read_json(folder / "fake-cli.json") == {"marketplaces": {}, "plugins": []}


@pytest.mark.integration
def test_uninstall_dry_run_previews_without_removal(lifecycle: Lifecycle) -> None:
    lifecycle.enable("copilot")
    lifecycle.install()
    output = lifecycle.invoke("uninstall", "--purge", "--dry-run", answer="y\ny\n").output
    ordered(output, "Purge plan:", "Remove folder:", f"copilot plugin uninstall {PLUGIN}", "plugin marketplace remove")
    assert QUESTION not in output
    assert lifecycle.uv.is_file()
    assert not (lifecycle.home / ".legion/run/stop").exists()
    lifecycle.assert_plugin("copilot", lifecycle.outlander("copilot"), lifecycle.version)


@pytest.mark.integration
def test_uninstall_stops_a_registered_session_before_removing_plugins(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    folder = lifecycle.outlander("codex")
    cli_log = folder / "fake-cli.log"
    run = lifecycle.home / ".legion/run"
    observed = run / "session-stopped"
    code = """
import os, sys, time
from pathlib import Path
run, cli_log, observed = map(Path, sys.argv[1:])
registration = run / f"{os.getpid()}.pid"
registration.write_text(str(os.getpid()), encoding="ascii")
while not (run / "stop").exists():
    time.sleep(0.02)
removed = any('["plugin", "remove"' in line for line in cli_log.read_text(encoding="utf-8").splitlines())
observed.write_text(str(removed), encoding="ascii")
registration.unlink()
"""
    with subprocess.Popen([sys.executable, "-c", code, str(run), str(cli_log), str(observed)]) as child:
        try:
            deadline = time.monotonic() + 10
            while not any(registration.stat().st_size for registration in run.glob("*.pid")):
                assert child.poll() is None, "Session exited before registering"
                assert time.monotonic() < deadline, "Session did not register"
                time.sleep(0.02)
            output = lifecycle.invoke_in_child("uninstall", "--yes", answer="")
            ordered(output, f"\n{WAITING}\n", f"codex plugin remove {PLUGIN}", "Results:", REMOVAL)
            assert child.wait(timeout=5) == 0
            assert observed.read_text(encoding="ascii") == "False"
            lifecycle.await_removal()
        finally:
            if child.poll() is None:
                child.kill()


@pytest.mark.integration
def test_uninstall_stops_when_it_cannot_raise_the_stop_event(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    stop = lifecycle.home / ".legion/run/stop"
    stop.mkdir()
    result = lifecycle.invoke("uninstall", "--yes", code=1)
    ordered(result.output, f"\n{WAITING}\n", "Results:", "sessions", "failed:", "Uninstall failed.")
    assert "plugin remove" not in result.output
    lifecycle.assert_plugin("codex", lifecycle.outlander("codex"), lifecycle.version)
    assert lifecycle.uv.is_file()


@pytest.mark.integration
def test_uninstall_removes_managed_wiki_and_keeps_the_hub(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.add("codex")
    folder = lifecycle.account("codex")
    state_file = folder / "fake-cli.json"
    state = read_json(state_file)
    wiki = "wiki@llm-wiki"
    state["marketplaces"]["llm-wiki"] = str(lifecycle.source)
    state["plugins"].append(wiki)
    state_file.write_text(json.dumps(state), encoding="utf-8")
    root = plugin_root("codex", folder, wiki)
    root.mkdir(parents=True)
    (root / "plugin.json").write_text('{"name":"wiki","version":"1.0.0"}', encoding="utf-8")
    settings = read_json(lifecycle.settings)
    settings["knowledgeEnabled"] = True
    lifecycle.settings.write_text(json.dumps(settings), encoding="utf-8")
    hub = lifecycle.home / ".legion/knowledge"
    hub.mkdir()
    output = lifecycle.invoke_in_child("uninstall", "--yes", answer="")
    ordered(output, f"plugin remove {PLUGIN}", "marketplace remove ps-legion-marketplace", f"plugin remove {wiki}", "marketplace remove llm-wiki", "Results:")
    lifecycle.await_removal()
    assert read_json(state_file) == {"marketplaces": {}, "plugins": []}
    assert hub.is_dir()


@pytest.mark.integration
def test_uninstall_with_invalid_settings_uses_outlanders(lifecycle: Lifecycle) -> None:
    lifecycle.enable("codex")
    lifecycle.install()
    lifecycle.settings.parent.mkdir(parents=True, exist_ok=True)
    lifecycle.settings.write_text("{broken", encoding="utf-8")
    output = lifecycle.invoke_in_child("uninstall", "--yes", answer="")
    ordered(output, "skip: account folders (settings invalid:", "Uninstall plan:", f"plugin remove {PLUGIN}", "Results:")
    lifecycle.await_removal()
    assert lifecycle.settings.read_text(encoding="utf-8") == "{broken"


@pytest.mark.integration
def test_purge_keeps_legion_files_after_uv_failure(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.add("claude")
    monkeypatch.setenv("FAKE_UV_FAIL", "uninstall")
    windows = sys.platform == "win32"
    output = lifecycle.invoke_in_child("uninstall", "--purge", answer="y\n", code=0 if windows else 1)
    ordered(output, "Purge plan:", QUESTION, WAITING, f"claude plugin uninstall {PLUGIN}", "Results:", PURGE if windows else "Purge failed.")
    if windows:
        log = lifecycle.home / ".legion/temp/uv-tool.log"
        stop = lifecycle.home / ".legion/run/stop"
        deadline = time.monotonic() + 15
        while not log.is_file() or "uv tool command exited 1" not in log.read_text(encoding="utf-8") or stop.exists():
            assert time.monotonic() < deadline, "Failed handover did not finish"
            time.sleep(0.05)
    assert lifecycle.uv.is_file()
    assert lifecycle.settings.is_file()
    monkeypatch.delenv("FAKE_UV_FAIL")
    lifecycle.invoke_in_child("uninstall", "--purge", "--yes", answer="")
    lifecycle.await_removal(lifecycle.home / ".legion")


@pytest.mark.parametrize("verb", ["install", "update"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_same_version_checkout_is_applied(lifecycle: Lifecycle, verb: str) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    checkout = lifecycle.source.with_name("second checkout")
    shutil.copytree(lifecycle.source, checkout)
    (checkout / "plugins/legion/helpers.json").write_text("new code", encoding="utf-8")
    output = lifecycle.invoke(verb, "--source", str(checkout), answer="y\n").output
    if verb == "update":
        ordered(output, str(checkout), QUESTION + "\n", "Installing Legion", "Legion updated.")
    else:
        ordered(output, str(checkout), QUESTION + "\n", "Results:", "installed")
    folder = lifecycle.outlander("claude")
    assert read_json(folder / "fake-cli.json")["marketplaces"]["ps-legion-marketplace"] == str(checkout)
    assert Path(read_json(lifecycle.uv)["source"]) == checkout / "plugins/legion"


@pytest.mark.integration
def test_mixed_install_reports_already_done(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.enable("codex")
    output = lifecycle.install().output.split("Results:", 1)[1]
    assert next(line for line in output.splitlines() if line.startswith("claude ")).endswith("already done")
    assert "installed legion" in next(line for line in output.splitlines() if line.startswith("codex "))


@pytest.mark.parametrize("verb", ["install", "update"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_repeat_needs_no_approval(lifecycle: Lifecycle, verb: str) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    result = lifecycle.invoke(verb, "--source", str(lifecycle.source), answer="")
    assert QUESTION not in result.output
    expected = "Legion is already up to date." if verb == "update" else "Nothing to do. Legion is already installed for the available targets."
    assert result.output.splitlines()[-1] == expected
    assert "Results:" not in result.output


@pytest.mark.parametrize("reachable", [True, False])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_install_reports_whether_legion_is_on_path(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, reachable: bool) -> None:
    monkeypatch.setenv("FAKE_UV_FAIL", "update-shell")
    if reachable:
        write_shim(lifecycle.bin_dir, "legion", Path(__file__))
    else:
        monkeypatch.setenv("UV_TOOL_BIN_DIR", str(lifecycle.home / "tool bin"))
    result = lifecycle.install()
    assert "update-shell exited" not in result.output
    last = result.output.splitlines()[-1]
    if reachable:
        assert last.endswith("installed")
    else:
        ordered(last, "not on PATH in this terminal.", "Open a new terminal.", f"If legion is still unavailable, add {lifecycle.home / 'tool bin'} to your PATH.")


@pytest.mark.integration
def test_purge_reports_the_platform_result(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    output = lifecycle.invoke_in_child("uninstall", "--purge", answer="y\n")
    if sys.platform == "win32":
        assert "scheduled" in output
    else:
        assert "scheduled" not in output
        assert "legion command removed" in output
    assert "uv-tool.log" not in output
    lifecycle.await_removal(lifecycle.home / ".legion")


@pytest.mark.integration
def test_uninstall_previews_steps_and_asks_before_stopping(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    output = lifecycle.invoke("uninstall", "--dry-run").output
    ordered(output, "Uninstall plan:", "plugin uninstall", "Nothing changed (dry run).\n")
    applied = lifecycle.invoke_in_child("uninstall", answer="y\n")
    ordered(applied, QUESTION + "\n", WAITING + "\n")
    lifecycle.await_removal()


@pytest.mark.parametrize("answer", ["", "n\n"])
@pytest.mark.usefixtures("recorded_tool_commands")
def test_add_declines_without_editing(lifecycle: Lifecycle, answer: str) -> None:
    lifecycle.enable("claude")
    output = lifecycle.invoke("add", "claude", "--source", str(lifecycle.source), answer=answer).output
    ordered(output, str(lifecycle.source), "Add plan:", QUESTION + "\n", "Nothing changed.")
    assert output.count(QUESTION) == 1
    assert not lifecycle.settings.exists()


@pytest.mark.integration
def test_status_after_install_names_add(lifecycle: Lifecycle) -> None:
    lifecycle.install()
    ordered(lifecycle.invoke("status").output, "No legion settings yet", "legion add <tool>")


@pytest.mark.usefixtures("recorded_tool_commands")
def test_catalog_accepts_legacy_installer(lifecycle: Lifecycle) -> None:
    # The 0.23.1 installer rejects unknown plugin fields in a checkout catalog.
    catalog = read_json(lifecycle.source / "plugins/legion/tools.json")
    for tool in catalog["tools"]:
        assert "adoptRewrite" not in tool["plugin"]
    lifecycle.install()


@pytest.fixture
def configured_repo(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> Path:
    git = TEST_GIT
    assert git
    monkeypatch.setenv("PATH", os.pathsep.join((str(lifecycle.bin_dir), str(Path(git).parent))))
    repo = lifecycle.source.parent / "work repo"
    repo.mkdir()
    subprocess.run([git, "init", "-q", str(repo)], check=True)
    project = repo / ".legion/configuration/project.json"
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    return repo


@pytest.fixture
def launch_repo(lifecycle: Lifecycle, configured_repo: Path) -> Path:
    repo = configured_repo
    handoff = repo / ".legion/state/handoff.md"
    handoff.parent.mkdir(parents=True)
    handoff.write_text("Continue the fake task.\n", encoding="utf-8")
    create_guardian(lifecycle.home, "fixture", "# Fixture\n")
    write_guardian(repo, "fixture")
    return repo


<<<<<<< HEAD
@pytest.mark.parametrize("guardian", ["fixture", None])
def test_self_update_relaunch_refuses_changed_or_previous_release_guardian(lifecycle: Lifecycle, guardian: str | None) -> None:
    home = lifecycle.home
    repo = lifecycle.source.parent / "project"
    project = repo / _repository.PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    lifecycle.settings.parent.mkdir(parents=True)
    lifecycle.settings.write_text('{"schemaVersion":1,"agents":[],"channels":[]}', encoding="utf-8")
    for id in ("fixture", "another"):
        create_guardian(home, id, "# Fixture\n")
    assignment = repo / _repository.GUARDIAN_FILE
    assignment.write_text("another\n", encoding="utf-8")
    saved = _overseer.LastLaunch(account="codex1", launch_id="a" * 32, session=FAKE_SESSION, guardian=guardian or "")
    _overseer.save_last(repo, home, saved)
    history = home / ".legion/state/overseer-launches.json"
    before = history.read_bytes()

    expected = (
        f"no Guardian is assigned to {repo}; run legion in a terminal or pass --guardian <id>" if guardian is None else "this repository belongs to another; delete .legion/guardian to choose again"
    )
    with pytest.raises(_overseer.OverseerError) as error:
        _overseer.resume_saved(repo, home)
    assert str(error.value) == expected
    assert assignment.read_text(encoding="utf-8") == "another\n"
    assert history.read_bytes() == before
    assert not list((home / ".legion/run").glob("*"))


def test_self_update_prepares_and_replays_the_copilot_session(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    home = lifecycle.home
    repo = lifecycle.source.parent / "project"
    project = repo / _repository.PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    create_guardian(home, "fixture", "# Fixture\n")
    (repo / _repository.GUARDIAN_FILE).write_text("fixture\n", encoding="utf-8")
    account = agent("copilot1", lifecycle.account("copilot"), "copilot", sys.executable)
    lifecycle.settings.parent.mkdir(parents=True, exist_ok=True)
    lifecycle.settings.write_text(json.dumps({"schemaVersion": 1, "agents": [account.model_dump(by_alias=True, exclude_none=True)], "channels": []}), encoding="utf-8")
    saved = _overseer.LastLaunch(account=account.id, guardian="fixture", launch_id="a" * 32, arguments=["--model", "fake model"])
    _overseer.save_last(repo, home, saved)
    lease = Lease("copilot", account.id, saved.launch_id)
    prepared = _overseer.prepare_resume(repo, home, lease, FAKE_SESSION)
    assert prepared.session == FAKE_SESSION
    assert prepared.launch_id != lease.launch_id
    _overseer.save_last(repo, home, prepared)
    result = repo / _overseer.RESULT
    result.parent.mkdir()
    result.write_text("Legion update applied.\n", encoding="utf-8")
    monkeypatch.setattr(_repository, "run_command", Mock(return_value=RunResult(exit_code=0, output="", error="", timed_out=False)))
    process = Mock(pid=2**30, stdout=io.BytesIO(), stderr=io.BytesIO())
    process.wait.return_value = 0
    start = Mock(return_value=process)
    monkeypatch.setattr(subprocess, "Popen", start)

    assert _overseer.resume_saved(repo, home) == 0

    arguments = start.call_args.args[0][1:]
    assert arguments[:-1] == [f"--resume={FAKE_SESSION}", "--model", "fake model", "-i"]
    assert "Run `legion lease take`" in arguments[-1]
    assert "handoff" in arguments[-1]
    assert _overseer.load_last(repo, home) == prepared


def test_self_update_requires_an_overseer_lease(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = lifecycle.source.parent
    monkeypatch.chdir(repo)
    monkeypatch.setattr(_repository, "run_command", Mock(return_value=RunResult(exit_code=0, output=str(repo), error="", timed_out=False)))

    with pytest.raises(_lease.LeaseError, match="lease"):
        _self_update.request(lifecycle.home, str(lifecycle.source), "release", None, source_explicit=True)

    assert not _stop_event.stop_path(lifecycle.home).exists()


def fake_update_http(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch) -> None:
    injection = lifecycle.home / "transport"
    injection.mkdir()
    fence = (REPO / "tests/python/socket_fence/sitecustomize.py").read_text(encoding="utf-8")
    (injection / "sitecustomize.py").write_text(
        fence
        + """
import sys
if "legion.cli" in sys.orig_argv and set(sys.orig_argv).intersection(("update", "telegram")):
    from fake_update_transport import install
    install()
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join((str(injection), str(Path(__file__).parent), os.environ["PYTHONPATH"])))


def assert_stall_recovered(lifecycle: Lifecycle, result: Path, failure: str) -> None:
    assert "timed out" in result.read_text(encoding="utf-8")
    stage = "claude" if failure == "cli-stall" else "legion command"
    assert stage in result.read_text(encoding="utf-8")
    pid, started = json.loads((lifecycle.home / f"{failure}-pid").read_text(encoding="ascii"))
    with suppress(psutil.NoSuchProcess):
        child = psutil.Process(pid)
        if child.create_time() == started and child.status() != psutil.STATUS_ZOMBIE:
            child.wait(timeout=10)


def await_update_result(path: Path, expected: str, deadline: float, *, worker_error: Path | None = None) -> str:
    text = ""
    while time.monotonic() < deadline:
        with suppress(FileNotFoundError, PermissionError):
            text = path.read_text(encoding="utf-8")
            if expected in text:
                return text
            if worker_error is not None and "Legion self-update failed before stopping the overseer." in text:
                break
        time.sleep(0.1)
    message = f"Expected {expected!r} in the self-update result, got {text!r}"
    if worker_error is not None:
        with suppress(FileNotFoundError, PermissionError):
            message += f"\n{worker_error.read_text(encoding='utf-8')}"
    pytest.fail(message)


def fake_update_teams(lifecycle: Lifecycle, repo: Path, fail: bool, *, blocker: int | None = None) -> Path:
    message = repo / "teams.json"
    injection = lifecycle.home / "transport/sitecustomize.py"
    with injection.open("a", encoding="utf-8") as stream:
        stream.write(
            f"""
if "legion.cli" in sys.orig_argv or "legion.services.lifecycle._self_update" in sys.orig_argv:
    import asyncio
    import json
    from pathlib import Path
    from types import SimpleNamespace
    from legion.core import _stop_event
    from legion.services.channels import _teams

    class FakeTeamsApp:
        socket_mode = SimpleNamespace(status="starting", events=SimpleNamespace(on=lambda *_: None))

        def on_message(self, _callback):
            pass

        async def start(self, *, port):
            await asyncio.Event().wait()

        async def stop(self):
            pass

        async def initialize(self):
            pass

        async def send(self, conversation, text):
            assert not list(_stop_event.registrations(Path({str(lifecycle.home)!r})))
            Path({str(message)!r}).write_text(json.dumps({{"conversation": conversation, "text": text}}), encoding="utf-8")
            return SimpleNamespace(id={"" if fail else "fixture-activity"!r})

    _teams.read_secret = lambda *_: "inert fixture credential"
    _teams.new_app = lambda *_: FakeTeamsApp()
"""
        )
        if blocker is not None:
            # Register another live session after the request preflight, when the worker starts.
            registration = lifecycle.home / f".legion/run/{blocker}.pid"
            stream.write(f"\nif 'legion.services.lifecycle._self_update' in sys.orig_argv:\n    Path({str(registration)!r}).write_text({str(blocker)!r}, encoding='ascii')\n")
    return message


@pytest.mark.parametrize("scenario", ["timeout", "telegram-fails", "missing-command", "invalid-settings", "teams", "teams-fails", "teams-running"])
@pytest.mark.integration
def test_self_update_reports_relaunch_failure(lifecycle: Lifecycle, self_update_repo: Path, monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    is_teams = scenario.startswith("teams")
    tool = "codex" if is_teams else "claude"
    lifecycle.enable(tool)
    lifecycle.install()
    lifecycle.add(tool)
    settings = read_json(lifecycle.settings)
    row = Channel(id="main", kind="teams" if is_teams else "telegram", target="fixture-key" if is_teams else "1", guardian="fixture")
    settings["channels"] = [row.model_dump(exclude_none=True)]
    lifecycle.settings.write_text(json.dumps(settings), encoding="utf-8")
    fake_update_http(lifecycle, monkeypatch)
    teams_running = scenario == "teams-running"
    if is_teams:
        write_teams_binding(lifecycle.home, row)
        message = fake_update_teams(lifecycle, self_update_repo, scenario == "teams-fails", blocker=os.getpid() if teams_running else None)
    else:
        bot = lifecycle.home / ".legion/channels/telegram/main/.env"
        bot.parent.mkdir(parents=True)
        bot.write_text("TELEGRAM_BOT_TOKEN=0:fixture\n", encoding="utf-8")  # Inert input. The transport opens no sockets.
        message = self_update_repo / "telegram.json"
        monkeypatch.setenv("FAKE_TELEGRAM_LOG", str(message))
    if scenario == "telegram-fails":
        monkeypatch.setenv("FAKE_TELEGRAM_FAIL", "1")
    missing_command = is_teams or scenario in {"missing-command", "invalid-settings"}
    if missing_command:
        monkeypatch.setenv("FAKE_UV_MISSING_ENTRY", "1")
    if scenario == "invalid-settings":
        # The worker has saved the launch when the installer returns.
        injection = lifecycle.home / "transport/sitecustomize.py"
        with injection.open("a", encoding="utf-8") as stream:
            stream.write(
                f"""
import atexit
from pathlib import Path
if Path(sys.argv[0]).name == "fake_uv.py" and sys.argv[1:4] == ["uv", "tool", "install"]:
    atexit.register(Path({str(lifecycle.settings)!r}).write_text, '{{"schemaVersion": 99}}', encoding="utf-8")
"""
            )
    monkeypatch.setenv("FAKE_OVERSEER_REQUEST", str(lifecycle.source))
    monkeypatch.setenv("FAKE_RELAUNCH_PROMPT", "1")
    monkeypatch.setenv("LEGION_SELF_UPDATE_TIMEOUT", "10")
    lifecycle.publish_update()
    result = self_update_repo / ".legion/temp/self-update.log"
    launch_id = ""
    with subprocess.Popen([sys.executable, "-m", "legion.cli", "--home", str(lifecycle.home)], cwd=self_update_repo, stdin=subprocess.DEVNULL) as launcher:
        try:
            if is_teams:
                # Codex shells issue commands outside the launcher process tree.
                launch_id = await_update_result(self_update_repo / "codex-ready", "", time.monotonic() + 30)
                request = subprocess.run(
                    [sys.executable, "-m", "legion.cli", "--home", str(lifecycle.home), "update", "--self", "--yes", "--source", str(lifecycle.source)],
                    cwd=self_update_repo,
                    env=os.environ | {"CODEX_THREAD_ID": FAKE_SESSION, "LEGION_LAUNCH_ID": launch_id},
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                assert request.returncode == 0, request.stderr
            if teams_running:
                line = await_update_result(result, "Teams fallback skipped because the overseer may still be running.", time.monotonic() + 45)
                assert "other Legion sessions are running" in line
                assert launcher.poll() is None
                assert not message.exists()
                return
            assert launcher.wait(timeout=45) == 0
        finally:
            if launcher.poll() is None:
                if teams_running and launch_id:
                    _stop_event.stop_marker(lifecycle.home, launch_id).touch()
                    try:
                        launcher.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        launcher.terminate()
                else:
                    launcher.terminate()
    deadline = time.monotonic() + 55
    outcome = {
        "teams": "Teams fallback sent",
        "teams-fails": "Teams fallback failed",
        "invalid-settings": "Channel fallback failed",
        "telegram-fails": "Telegram fallback failed",
    }.get(scenario, "Telegram fallback sent")
    line = await_update_result(result, outcome, deadline)
    prompt = self_update_repo / "prompt-pid"
    reason = "could not find the updated Legion command" if missing_command else "timed out waiting for the replacement lease"
    assert reason in line
    if scenario == "invalid-settings":
        assert not message.exists()
    elif is_teams:
        notice = read_json(message)
        assert notice["conversation"] == "fixture-conversation"
        assert reason in notice["text"]
    else:
        assert reason in read_json(message)["text"][0]
    assert prompt.is_file() is (not missing_command)


@pytest.mark.parametrize("change", ["unchanged", "retargeted", "console-only", "added", "removed", "reassigned", "different-kind"])
@pytest.mark.parametrize("kind", ["telegram", "teams"])
def test_self_update_failure_notice_selects_current_rows_for_the_saved_guardian(change: str, kind: str) -> None:
    main = Channel(id="main", kind=kind, target="1", guardian="fixture")
    other = Channel(id="other", kind="telegram", target="2", guardian="other")
    saved = [] if change in {"console-only", "added"} else [main.id]
    rows = {
        "retargeted": [main.model_copy(update={"target": "3"}), other],
        "removed": [other],
        "reassigned": [main.model_copy(update={"guardian": "other"}), other.model_copy(update={"guardian": "fixture"})],
        "different-kind": [main.model_copy(update={"kind": "another"}), other],
    }.get(change, [main, other])
    expected = {"unchanged": [main], "retargeted": [rows[0]]}.get(change, [])

    assert _self_update.failure_recipients(rows, saved, "fixture") == expected


@pytest.mark.integration
def test_self_update_check_shows_progress_before_queueing(lifecycle: Lifecycle, self_update_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.add("claude")
    fake_update_http(lifecycle, monkeypatch)
    monkeypatch.setenv("FAKE_OVERSEER_REQUEST", str(lifecycle.source))
    monkeypatch.setenv("FAKE_RELAUNCH_PROMPT", "1")
    monkeypatch.setenv("LEGION_SELF_UPDATE_TIMEOUT", "10")
    lifecycle.publish_update()
    request = self_update_repo / "self-update-request.txt"
    with subprocess.Popen([sys.executable, "-m", "legion.cli", "--home", str(lifecycle.home)], cwd=self_update_repo, stdin=subprocess.DEVNULL) as launcher:
        assert launcher.wait(timeout=45) == 0
    output = request.read_text(encoding="utf-8")
    assert "queued" in output
    assert re.search(r"^checked: \w+ plugin list( \S+)*$", output, re.MULTILINE)
    assert str(lifecycle.home) not in output
    assert output.index("Checking installed tools for changes...") < output.index("checked: ") < output.index("queued")
    await_update_result(self_update_repo / ".legion/temp/self-update.log", "timed out waiting for the replacement lease", time.monotonic() + 55)


def test_self_update_check_progress_handles_quotes_in_executable_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    command = str(tmp_path / "tools' bin" / "claude")
    process = Mock(spec=subprocess.Popen, returncode=0)
    process.communicate.return_value = (b"private listing", b"")
    monkeypatch.setattr(_run, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=process))

    with _lifecycle.checked_commands():
        _run.run_command(command, ["plugin", "list"])

    assert capsys.readouterr().out == "checked: claude plugin list\n"


@pytest.mark.integration
def test_self_update_check_stops_early_when_listings_are_slow(lifecycle: Lifecycle, self_update_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for tool in ("claude", "codex", "copilot"):
        lifecycle.enable(tool)
    lifecycle.install()
    lifecycle.add("claude")
    fake_update_http(lifecycle, monkeypatch)
    monkeypatch.setenv("FAKE_OVERSEER_REQUEST", str(lifecycle.source))
    monkeypatch.setenv("FAKE_OVERSEER_ALLOW_UPDATE_FAILURE", "1")
    lifecycle.publish_update()
    # Each listing takes 2 seconds, far under its own bound of 6; only the total deadline of 6 can stop the check.
    listings = self_update_repo.parent / "listings"
    listings.mkdir()
    monkeypatch.setenv("LEGION_SELF_UPDATE_TIMEOUT", "6")
    monkeypatch.setenv("FAKE_CLI_LIST_DELAY", "2")
    monkeypatch.setenv("FAKE_CLI_LIST_RECORD", str(listings))
    request = self_update_repo / "self-update-request.txt"
    with subprocess.Popen([sys.executable, "-m", "legion.cli", "--home", str(lifecycle.home)], cwd=self_update_repo, stdin=subprocess.DEVNULL) as launcher:
        try:
            output = await_update_result(request, "timed out while checking for changes. The overseer is still running.", time.monotonic() + 45)
            assert output.index("Checking installed tools for changes...") < output.index("timed out")
            assert output.count("checked: ") >= 2
            assert "queued" not in output
            started = [json.loads(row.read_text(encoding="ascii")) for row in listings.iterdir()]
            # The deadline can expire while starting the next tool, before it publishes a PID.
            assert len(started) >= output.count("checked: ")
            for pid, created in started:
                with suppress(psutil.NoSuchProcess):
                    assert psutil.Process(pid).create_time() != created, f"listing {pid} is still running"
            assert launcher.poll() is None
            assert not (lifecycle.home / ".legion/run/stop").exists()
            with FileLock(lifecycle.home / ".legion/run/self-update.lock", timeout=0):  # POSIX leaves the file behind; only a held lock matters.
                pass
            assert not list((lifecycle.home / ".legion").glob("**/su-*"))
        finally:
            with suppress(psutil.NoSuchProcess):
                for child in reversed(psutil.Process(launcher.pid).children(recursive=True)):
                    with suppress(psutil.NoSuchProcess):
                        child.kill()
                launcher.kill()


def configure_failure(repo: Path, monkeypatch: pytest.MonkeyPatch, failure: str | None) -> Path:
    if failure == "terminal-semicolon":
        repo = repo.rename(repo.with_name("work; repo"))
    if failure == "uv":
        monkeypatch.setenv("FAKE_UV_FAIL", "install")
    if failure in {"target", "worker-exits"}:
        monkeypatch.setenv("FAKE_CLI_FAIL", "plugin uninstall")
    if failure == "target":
        monkeypatch.setenv("FAKE_CLI_FAILURE_TAIL", "1")
    if failure == "listing":
        monkeypatch.setenv("FAKE_CLI_FAIL", "marketplace list")
    if failure == "worker-exits":
        monkeypatch.setenv("FAKE_FAILED_WORKER_PROBE", str(repo / "worker-pid"))
    stall_settings = {"cli-stall": ("FAKE_CLI_STALL", "plugin uninstall"), "uv-stall": ("FAKE_UV_STALL", "install")}
    if failure in stall_settings:
        monkeypatch.setenv(*stall_settings[failure])
        monkeypatch.setenv("FAKE_STALL_MARKER", f"{failure}-pid")
        # Keep the real command budgets through preflight and relaunch. Force
        # expiry at the subprocess boundary once the fake has started its child.
        injection = repo / "injection"
        injection.mkdir()
        socket_fence = (REPO / "tests/python/socket_fence/sitecustomize.py").read_text(encoding="utf-8")
        (injection / "sitecustomize.py").write_text(
            socket_fence
            + """

import subprocess
import sys
import time

if "legion.services.lifecycle._self_update" in sys.orig_argv:
    marker = Path(os.environ["LEGION_HOME"], os.environ["FAKE_STALL_MARKER"])
    communicate = subprocess.Popen.communicate
    expired = False

    def expire_at_stall(process, input=None, timeout=None):
        global expired
        if timeout is None or expired:
            return communicate(process, input=input, timeout=timeout)
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if marker.is_file():
                expired = True
                return communicate(process, input=input, timeout=0)
            if remaining <= 0:
                return communicate(process, input=input, timeout=0)
            try:
                return communicate(process, input=input, timeout=min(0.1, remaining))
            except subprocess.TimeoutExpired:
                input = None

    subprocess.Popen.communicate = expire_at_stall
""",
            encoding="utf-8",
        )
        monkeypatch.setenv("PYTHONPATH", os.pathsep.join((str(injection), os.environ["PYTHONPATH"])))
    if failure in {"window", "terminal", "terminal-exit", "terminal-error", "terminal-semicolon", "terminal-late"}:
        # Record the worker launch at the process-start boundary. Only the update request sees fake wt.
        injection = repo.parent / "injection"
        injection.mkdir()
        if failure != "window":
            (injection / "wt.exe").touch()
            monkeypatch.setenv("FAKE_TERMINAL_VALUE", 'spaces "quotes"; %PATH%')
            monkeypatch.setenv("FAKE_TERMINAL_SCENARIO", failure)
        socket_fence = (REPO / "tests/python/socket_fence/sitecustomize.py").read_text(encoding="utf-8")
        (injection / "sitecustomize.py").write_text(
            socket_fence
            + """

import json
import subprocess
import sys
import time

fake_terminal = Path(__file__).with_name("wt.exe")
if "--self" in sys.argv and fake_terminal.is_file():
    os.environ["PATH"] = str(fake_terminal.parent) + os.pathsep + os.environ["PATH"]

if "legion.services.lifecycle._self_update" in sys.orig_argv and fake_terminal.is_file():
    Path("terminal-env.json").write_text(json.dumps([os.environ["LEGION_HOME"], os.environ["FAKE_TERMINAL_VALUE"]]), encoding="utf-8")
    if os.environ["FAKE_TERMINAL_SCENARIO"] == "terminal-error":
        touch = Path.touch

        def hold_ready_open(path, *args, **kwargs):
            if path.name == "ready":
                with path.open("ab"):
                    time.sleep(0.5)
            else:
                touch(path, *args, **kwargs)

        Path.touch = hold_ready_open

start = subprocess.Popen.__init__

def record(self, command, *args, **options):
    window = options.get("startupinfo")
    flags = options.get("creationflags", 0)
    if not isinstance(command, str) and Path(command[0]) == fake_terminal:
        Path(options["cwd"], "terminal-tab.json").write_text(json.dumps(command[1:6]), encoding="utf-8")
        # Simulate a WT process that hands off to another instance and exits before the tab starts.
        handoff = "import subprocess, sys; subprocess.Popen(sys.argv[1:])"
        scenario = os.environ["FAKE_TERMINAL_SCENARIO"]
        if scenario == "terminal-error":
            raise OSError("fake wt could not start")
        if scenario == "terminal-exit":
            handoff = "raise SystemExit(3)"
        if scenario == "terminal-late":
            Path(options["cwd"], "late-tab.json").write_text(json.dumps(command[6:]), encoding="utf-8")
            handoff = "raise SystemExit(0)"
        options["cwd"] = command[5]
        command = [sys.executable, "-I", "-c", handoff, *command[6:]]
        options["env"] = {"SYSTEMROOT": os.environ["SYSTEMROOT"]}
        # Give the fake tab its own handles so it can print after the old session exits.
        with Path(options["cwd"], "terminal-output.log").open("wb") as log:
            start(self, command, *args, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options)
        return
    if "LEGION_HOME" in os.environ and flags & subprocess.CREATE_NEW_CONSOLE:
        Path(options["cwd"], "console-window.json").write_text(json.dumps([window.dwFlags, window.wShowWindow, flags]), encoding="utf-8")
    start(self, command, *args, **options)

subprocess.Popen.__init__ = record
""",
            encoding="utf-8",
        )
        monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, (str(injection), os.environ.get("PYTHONPATH")))))
    if failure == "unexpected":
        # Inject a process-start failure after the stop event through Python's public audit boundary.
        injection = repo / "injection"
        injection.mkdir()
        socket_fence = (REPO / "tests/python/socket_fence/sitecustomize.py").read_text(encoding="utf-8")
        (injection / "sitecustomize.py").write_text(
            socket_fence
            + """

import sys

def fail_after_stop(event, args):
    if event == "subprocess.Popen" and Path(os.environ["LEGION_HOME"], ".legion/run/stop").is_file():
        raise KeyError("injected process-start failure")

if "LEGION_HOME" in os.environ:
    sys.addaudithook(fail_after_stop)
""",
            encoding="utf-8",
        )
        monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, (str(injection), os.environ.get("PYTHONPATH")))))
    return repo


def request_codex_self_update(lifecycle: Lifecycle, repo: Path, displaced: subprocess.Popen[bytes]) -> None:
    assert displaced.poll() is None
    launch_id = await_update_result(repo / "codex-ready", "", time.monotonic() + 30)
    (repo / "fail-displaced").touch()
    assert displaced.wait(timeout=30) == 5
    history = read_json(lifecycle.home / ".legion/state/overseer-launches.json")
    [saved] = history.values()
    assert saved["launch_id"] == read_json(repo / ".legion/temp/overseer.lock")["launchId"] == launch_id

    def request(identity: str, conversation: str = FAKE_SESSION) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "legion.cli", "--home", str(lifecycle.home), "update", "--self", "--yes", "--source", str(lifecycle.source)],
            cwd=repo,
            env=os.environ | {"CODEX_THREAD_ID": conversation, "LEGION_LAUNCH_ID": identity},
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    for refusal in (request("0" * 32), request(launch_id, "another-thread")):
        assert refusal.returncode == 1
        assert "holding the overseer lease" in refusal.stderr
    history = lifecycle.home / ".legion/state/overseer-launches.json"
    saved = history.read_text(encoding="utf-8")
    history.write_text(saved.replace(launch_id, "0" * 32), encoding="utf-8")
    try:
        refusal = request(launch_id)
        assert refusal.returncode == 1
        assert "saved launch" in refusal.stderr
    finally:
        history.write_text(saved, encoding="utf-8")
    [stop_target] = (lifecycle.home / ".legion/run").glob("*.pid")
    paused = stop_target.with_suffix(".paused")
    stop_target.rename(paused)
    try:
        refusal = request(launch_id)
        assert refusal.returncode == 1
        assert "under its Legion launcher" in refusal.stderr
    finally:
        paused.rename(stop_target)
    assert not (repo / ".legion/temp/self-update.log").exists()
    accepted = request(launch_id)
    assert accepted.returncode == 0, accepted.stderr


@pytest.mark.parametrize(
    ("tool_id", "failure"),
    [
        ("claude", None),
        ("claude", "uv"),
        ("claude", "target"),
        ("claude", "listing"),
        ("claude", "unexpected"),
        ("claude", "cli-stall"),
        ("claude", "uv-stall"),
        ("codex", None),
        pytest.param("claude", "window", marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows opens a console window")),
        pytest.param("claude", "terminal", marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows Terminal opens a tab")),
        pytest.param("claude", "terminal-error", marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows Terminal opens a tab")),
        pytest.param("claude", "terminal-exit", marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows Terminal opens a tab")),
        pytest.param("claude", "terminal-semicolon", marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows Terminal treats semicolons as separators")),
    ],
)
@pytest.mark.integration
def test_self_update_stops_and_resumes_the_saved_launch(lifecycle: Lifecycle, self_update_repo: Path, monkeypatch: pytest.MonkeyPatch, tool_id: str, failure: str | None) -> None:
    lifecycle.enable(tool_id)
    lifecycle.install()
    lifecycle.invoke("setup", "--teams", "--yes")
    lifecycle.add(tool_id)
    scenario = failure
    repo = configure_failure(self_update_repo, monkeypatch, scenario)
    settings = read_json(lifecycle.settings)
    if tool_id == "claude":
        settings["channels"] = [{"id": "main", "kind": "telegram", "target": "1", "guardian": "fixture"}]
        folder = lifecycle.home / ".legion/channels/telegram/main"
        folder.mkdir(parents=True)
        (folder / ".env").touch()
    lifecycle.settings.write_text(json.dumps(settings), encoding="utf-8")
    monkeypatch.setenv("FAKE_OVERSEER_REQUEST", str(lifecycle.source))
    tool = Path(os.environ["UV_TOOL_DIR"]) / "legion"
    uv_receipt = tool / "uv-receipt.toml"
    old_requirements = uv_receipt.read_bytes()
    original = tool / "installed"
    original.write_text("old installed environment", encoding="utf-8")
    entry = lifecycle.bin_dir / ("legion.cmd" if sys.platform == "win32" else "legion")
    old_entry = entry.read_bytes()
    failure = None if scenario in {"window", "terminal", "terminal-error", "terminal-exit", "terminal-semicolon"} else failure
    lifecycle.publish_update()
    output = repo / "launcher.log"
    command = [sys.executable, "-m", "legion.cli", "--home", str(lifecycle.home)]
    displaced = launcher = None
    try:
        if tool_id == "codex":
            # The earlier session has a lease receipt but no live Legion overseer registration.
            displaced_id = register_launch(lifecycle.home, tool="codex", account="codex1", repo=repo)
            displaced_env = os.environ | {
                CONFIG["codex"]: str(lifecycle.account("codex")),
                "FAKE_OVERSEER_DISPLACED": "1",
                "LEGION_HOME": str(lifecycle.home),
                "LEGION_LAUNCH_ID": displaced_id,
            }
            displaced = subprocess.Popen([sys.executable, fake_cli.__file__, "codex", "displaced"], cwd=repo, stdin=subprocess.DEVNULL, env=displaced_env)
            await_update_result(repo / "codex-displaced-ready", "lease taken", time.monotonic() + 30)
            assert read_json(repo / ".legion/temp/overseer.lock")["launchId"] == displaced_id
        with output.open("wb") as stream:
            launcher = subprocess.Popen([*command, "--argument=--model", "--argument=fake model"], cwd=repo, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream)
        if displaced is not None:
            request_codex_self_update(lifecycle, repo, displaced)
        # The launcher, lease command and update preflight all start fresh
        # interpreters. Under Windows parallel load this can take over 40 s.
        assert launcher.wait(timeout=120) == 0, output.read_text(encoding="utf-8")
        launched_output = output.read_text(encoding="utf-8")
        assert "stopped for an update" in launched_output
        assert "the launch failed" not in launched_output
        starts = repo / "overseer.jsonl"
        result = repo / ".legion/temp/self-update.log"
        # The worker also starts a series of plugin and uv commands before it
        # can launch the replacement, which exceeded 40 s in the stress run.
        deadline = time.monotonic() + 120
        line = await_update_result(result, "replacement lease observed", deadline)
        resumed_config = repo / "resumed-config.json"
        while not resumed_config.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert starts.exists(), output.read_text(encoding="utf-8")
        assert len(calls(starts)) == 2, output.read_text(encoding="utf-8")
        first, resumed = calls(starts)
        [saved] = read_json(lifecycle.home / ".legion/state/overseer-launches.json").values()
        assert saved["guardian"] == "fixture"
        extra = ["--model", "fake model"]
        channel = None
        if tool_id == "claude":
            assert first[0] == "--session-id"
            extra.extend(["--channels", "plugin:telegram@claude-plugins-official", "--"])
            assert resumed[:-1] == ["--resume", first[1], *extra]
            channel = str(lifecycle.home / ".legion/channels/telegram/main")
        elif tool_id == "codex":
            assert resumed[:-1] == ["resume", FAKE_SESSION, *extra]
            channel = str(lifecycle.home / ".legion/channels/telegram/.none")
            replacement = read_json(repo / ".legion/temp/overseer.lock")
            assert replacement["launchId"] != (repo / "codex-ready").read_text(encoding="ascii")
            assert replacement["session"] == FAKE_SESSION
        else:
            assert resumed[:-1] == [f"--resume={FAKE_SESSION}", *extra, "-i"]
        assert "Run `legion lease take`" in resumed[-1]
        assert "handoff" in resumed[-1]
        assert_windows_worker_launch(repo, lifecycle.home, scenario)
        assert json.loads(resumed_config.read_text(encoding="utf-8")) == [str(lifecycle.account(tool_id)), channel]
        assert line.startswith("Legion self-update failed" if failure else "Legion self-update completed")
        if failure == "unexpected":
            assert "KeyError" in (lifecycle.home / ".legion/temp/self-update.err").read_text(encoding="utf-8")
        assert read_json(lifecycle.uv)["version"] == (lifecycle.version if failure else UPDATED)
        if failure:
            assert entry.read_bytes() == old_entry
            assert original.read_text(encoding="utf-8") == "old installed environment"
            assert uv_receipt.read_bytes() == old_requirements
        install_commands = [command for command in calls(lifecycle.uv.with_suffix(".log")) if command[:2] == ["tool", "install"]]
        assert install_commands[-1][2].endswith("[mcp,teams]")
        if failure == "target":
            assert len(install_commands) == 2
            assert f"plugin uninstall {PLUGIN}" in resumed[-1]
            assert f"plugin uninstall {PLUGIN}" in line
            assert "exit code 1" in line
            assert "failure detail 9\nfake claude: plugin uninstall failed" in line
            assert "failure detail 0" not in line
        if failure == "listing":
            assert "plugin marketplace list --json" in resumed[-1]
            assert "exit code 1" in line
            assert "\nfake claude: marketplace list failed" in line
        if failure == "uv":
            assert "tool install" in resumed[-1]
            assert "exit code 1" in line
            assert "fake uv: install failed" in line
            assert json.loads(lifecycle.uv.with_suffix(".recovery").read_text(encoding="utf-8")) == [str(lifecycle.home / ".legion/temp")]
            assert not list((lifecycle.home / ".legion/temp").glob("legion-recovery-*"))
        if failure in ("cli-stall", "uv-stall"):
            assert_stall_recovered(lifecycle, result, failure)
        assert (repo / ".legion/state/handoff.md").read_text(encoding="utf-8") == "Continue the fake task.\n"
        assert not (lifecycle.home / ".legion/run/stop").exists()
    finally:
        if displaced is not None and displaced.poll() is None:
            (repo / "fail-displaced").touch()
            displaced.wait(timeout=30)
        if launcher is not None and launcher.poll() is None:
            launcher.kill()
            launcher.wait()


def assert_windows_worker_launch(repo: Path, home: Path, scenario: str | None) -> None:
    if scenario in {"window", "terminal-error", "terminal-exit", "terminal-semicolon"}:
        # STARTF_USESHOWWINDOW, SW_SHOWMINNOACTIVE, and CREATE_NEW_CONSOLE | CREATE_BREAKAWAY_FROM_JOB.
        assert json.loads((repo / "console-window.json").read_text(encoding="utf-8")) == [1, 7, 0x01000010]
        assert (repo / "terminal-tab.json").exists() == (scenario in {"terminal-error", "terminal-exit"})
    if scenario == "terminal":
        assert not (repo / "console-window.json").exists()
        assert json.loads((repo / "terminal-tab.json").read_text(encoding="utf-8")) == ["-w", "0", "new-tab", "-d", str(repo)]
        assert json.loads((repo / "terminal-env.json").read_text(encoding="utf-8")) == [str(home), 'spaces "quotes"; %PATH%']


@pytest.mark.integration
def test_self_update_late_terminal_tab(lifecycle: Lifecycle, self_update_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform != "win32":
        pytest.skip("Windows Terminal uses named mappings")
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.add("claude")
    lifecycle.publish_update()
    repo = self_update_repo
    configure_failure(repo, monkeypatch, "terminal-late")
    monkeypatch.setenv("FAKE_OVERSEER_REQUEST", str(lifecycle.source))
    monkeypatch.setenv("FAKE_OVERSEER_ALLOW_UPDATE_FAILURE", "1")
    with subprocess.Popen([sys.executable, "-m", "legion.cli", "--home", str(lifecycle.home)], cwd=repo, stdin=subprocess.DEVNULL) as launcher:
        try:
            await_update_result(repo / "self-update-request.txt", "failed before stopping the overseer", time.monotonic() + 80)
            assert launcher.poll() is None
            assert not (repo / "console-window.json").exists()
            tab = json.loads((repo / "late-tab.json").read_text(encoding="utf-8"))
            late = subprocess.run(tab, cwd=repo, capture_output=True, timeout=15, check=False)
            assert late.returncode == 1
            assert late.stdout == late.stderr == b""
            scratch = lifecycle.home / ".legion/temp"
            error_log = scratch / "self-update.err"
            message = "Could not read the self-update terminal payload."
            assert error_log.read_text(encoding="utf-8").splitlines() == [message]
            assert not list(scratch.glob("su-*"))
            # Valid JSON with the wrong structure must also fail without a traceback.
            tag, size = tab[-2:]
            with mmap.mmap(-1, int(size), tagname=tag) as transfer:
                transfer.write(b"{}".ljust(int(size)))
                invalid = subprocess.run(tab, cwd=repo, capture_output=True, timeout=15, check=False)
            assert invalid.returncode == 1
            assert invalid.stdout == invalid.stderr == b""
            assert error_log.read_text(encoding="utf-8").splitlines() == [message, message]
            assert launcher.poll() is None
            assert read_json(lifecycle.uv)["version"] == lifecycle.version
        finally:
            if launcher.poll() is None:
                _process.end_tree(psutil.Process(launcher.pid))


@pytest.mark.integration
def test_failed_self_update_worker_exits_while_the_replacement_holds_the_lease(lifecycle: Lifecycle, self_update_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.add("claude")
    repo = self_update_repo
    configure_failure(repo, monkeypatch, "worker-exits")
    monkeypatch.setenv("FAKE_OVERSEER_REQUEST", str(lifecycle.source))
    lifecycle.publish_update()
    replacement_pid = repo / "replacement-pid"
    with subprocess.Popen([sys.executable, "-m", "legion.cli", "--home", str(lifecycle.home)], cwd=repo, stdin=subprocess.DEVNULL) as launcher:
        try:
            assert launcher.wait(timeout=120) == 0
            deadline = time.monotonic() + 120
            await_update_result(repo / ".legion/temp/self-update.log", "replacement lease observed", deadline)
            worker_pid = int((repo / "worker-pid").read_text(encoding="ascii"))
            replacement = psutil.Process(int(await_update_result(replacement_pid, "\n", deadline)))
            with suppress(psutil.NoSuchProcess):
                psutil.Process(worker_pid).wait(timeout=5)
            assert replacement.is_running()
        finally:
            if replacement_pid.exists():
                with suppress(psutil.NoSuchProcess):
                    psutil.Process(int(replacement_pid.read_text(encoding="ascii"))).terminate()
            if launcher.poll() is None:
                launcher.kill()


@pytest.mark.parametrize("worker_import_fails", [False, True])
@pytest.mark.integration
def test_bare_installed_self_update_uses_its_own_runtime(lifecycle: Lifecycle, self_update_repo: Path, monkeypatch: pytest.MonkeyPatch, worker_import_fails: bool) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.add("claude")
    lifecycle.publish_update()
    tool = Path(os.environ["UV_TOOL_DIR"]) / "legion"
    shutil.copytree(sys.prefix, tool, symlinks=sys.platform != "win32", dirs_exist_ok=True)
    python = tool / Path(sys.executable).relative_to(sys.prefix)
    monkeypatch.setenv("FAKE_OVERSEER_REQUEST", str(lifecycle.source))
    monkeypatch.setenv("FAKE_OVERSEER_BARE_PYTHON", str(python))
    if worker_import_fails:
        injection = self_update_repo / "injection"
        injection.mkdir()
        (injection / "sitecustomize.py").write_text(
            (REPO / "tests/python/socket_fence/sitecustomize.py").read_text(encoding="utf-8")
            + "\nimport sys\n"
            + "if 'legion.services.lifecycle._self_update' in sys.orig_argv:\n"
            + "    sys.modules['legion.services.lifecycle._self_update'] = None\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, (str(injection), os.environ.get("PYTHONPATH")))))
    repo = self_update_repo
    output = repo / "launcher.log"
    with output.open("wb") as stream:
        launcher = subprocess.Popen(
            [sys.executable, "-m", "legion.cli", "--home", str(lifecycle.home)],
            cwd=repo,
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=stream,
        )
    try:
        result = repo / ".legion/temp/self-update.log"
        worker_error = lifecycle.home / ".legion/temp/self-update.err"
        last_line = "Legion self-update failed before stopping the overseer." if worker_import_fails else "Legion self-update completed."
        # This launch also copies and starts a separate interpreter before the worker can resume.
        deadline = time.monotonic() + 120
        await_update_result(result, last_line, deadline, worker_error=worker_error)
        assert launcher.poll() in (None, 0), output.read_text(encoding="utf-8")
        assert not any(args[:2] == ["tool", "run"] for args in calls(lifecycle.uv.with_suffix(".log")))
        if worker_import_fails:
            assert "ImportError: No module named legion.services.lifecycle._self_update" in worker_error.read_text(encoding="utf-8")
            assert launcher.poll() is None
            assert len(calls(repo / "overseer.jsonl")) == 1
            assert not (lifecycle.home / ".legion/run/stop").exists()
            assert read_json(lifecycle.uv)["version"] == lifecycle.version
        else:
            assert launcher.wait(timeout=10) == 0
            resumed = repo / "resumed-config.json"
            while not resumed.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert resumed.exists()
            assert read_json(lifecycle.uv)["version"] == UPDATED
            assert (repo / "installed-launch-version").read_text(encoding="ascii") == UPDATED
            assert calls(repo / "installed-launch.jsonl") == [["_resume-overseer"]]
            replacement = read_json(repo / ".legion/temp/overseer.lock")
            history = read_json(lifecycle.home / ".legion/state/overseer-launches.json")
            (saved,) = history.values()
            assert replacement["launchId"] == saved["launch_id"]
            assert not python.exists()
            assert (tool / "uv-receipt.toml").is_file()
            first, second = calls(repo / "overseer.jsonl")
            assert second[:2] == ["--resume", saved["session"]] == ["--resume", first[1]]
            assert second[-1].startswith("Legion update applied. Continue as the overseer.")
    finally:
        if launcher.poll() is None:
            children = psutil.Process(launcher.pid).children(recursive=True)
            for child in reversed(children):
                with suppress(psutil.NoSuchProcess):
                    child.kill()
            psutil.wait_procs(children, timeout=5)
            launcher.kill()
            launcher.wait()


@pytest.mark.usefixtures("recorded_tool_commands")
def test_self_update_request_skips_an_unchanged_checkout(lifecycle: Lifecycle, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.add("claude")
    home = lifecycle.home
    repo = lifecycle.source.parent / "project"
    handoff = repo / _overseer.HANDOFF
    handoff.parent.mkdir(parents=True)
    handoff.write_text("Continue the task.\n", encoding="utf-8")
    transcript = lifecycle.account("claude") / "projects" / "fixture" / f"{FAKE_SESSION}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.touch()
    launch = _overseer.LastLaunch(account="claude1", guardian="fixture", launch_id="a" * 32, session=FAKE_SESSION)
    _overseer.save_last(repo, home, launch)
    lease = lease_path(repo)
    lease.parent.mkdir(parents=True)
    lease.write_text(Lease("claude", launch.account, launch.launch_id).to_json(), encoding="utf-8")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch.launch_id)
    monkeypatch.setattr(_repository, "run_command", Mock(return_value=RunResult(exit_code=0, output=str(repo), error="", timed_out=False)))
    start = Mock(side_effect=AssertionError("An unchanged checkout must not start a worker"))
    monkeypatch.setattr(subprocess, "Popen", start)

    with _stop_event.registered(home, account=("claude", launch.account), launch_id=launch.launch_id, guardian=launch.guardian, repo=_overseer.repo_key(repo)):
        assert _self_update.request(home, str(lifecycle.source), "release", None, source_explicit=True) == 0
        assert _stop_event.launch_process(home, launch.launch_id) == psutil.Process()

    assert "skip: self-update (already current)" in capsys.readouterr().out
    assert _overseer.load_last(repo, home) == launch
    assert not _stop_event.stop_path(home).exists()
    assert not (repo / _overseer.RESULT).exists()
    start.assert_not_called()


@pytest.mark.parametrize("scenario", ["other-session", "stable-with-knowledge"])
@pytest.mark.integration
def test_self_update_keeps_live_sessions_when_no_restart_is_safe(lifecycle: Lifecycle, self_update_repo: Path, monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    other_session = scenario == "other-session"
    lifecycle.enable("claude")
    lifecycle.install()
    lifecycle.add("claude")
    monkeypatch.setenv("FAKE_OVERSEER_REQUEST", str(lifecycle.source))
    if scenario == "stable-with-knowledge":
        fake_update_http(lifecycle, monkeypatch)
        monkeypatch.setenv("FAKE_STABLE_VERSION", lifecycle.version)
        monkeypatch.setenv("FAKE_OVERSEER_DEFAULT_SOURCE", "1")
        settings = read_json(lifecycle.settings)
        settings["knowledgeEnabled"] = True
        lifecycle.settings.write_text(json.dumps(settings), encoding="utf-8")
        for folder in (lifecycle.account("claude"), lifecycle.outlander("claude")):
            state_file = folder / "fake-cli.json"
            state = read_json(state_file)
            state["marketplaces"]["ps-legion-marketplace"] = {"repo": "BlackGad/ps-legion-marketplace", "ref": "stable", "root": str(lifecycle.source)}
            if folder == lifecycle.account("claude"):
                wiki = "wiki@llm-wiki"
                state["marketplaces"]["llm-wiki"] = {"repo": "nvk/llm-wiki", "ref": "v1.0.0"}
                state["plugins"].append(wiki)
                root = plugin_root("claude", folder, wiki)
                root.mkdir(parents=True)
                (root / "plugin.json").write_text('{"name":"wiki","version":"1.0.0"}', encoding="utf-8")
            state_file.write_text(json.dumps(state), encoding="utf-8")
    run = lifecycle.home / ".legion/run"
    run.mkdir(exist_ok=True)
    if other_session:
        lifecycle.publish_update()
    child_code = "import time; time.sleep(60)"
    with subprocess.Popen([sys.executable, "-c", child_code]) as member:
        registration = run / f"{member.pid}.pid"
        if other_session:
            registration.write_text(str(member.pid), encoding="ascii")
        with subprocess.Popen([sys.executable, "-m", "legion.cli", "--home", str(lifecycle.home)], cwd=self_update_repo, stdin=subprocess.DEVNULL) as launcher:
            try:
                expected = f"other Legion sessions are running (process {member.pid})" if other_session else "skip: self-update (already current)"
                output = await_update_result(self_update_repo / "self-update-request.txt", expected, time.monotonic() + 45)
                assert output.count(expected) == (2 if scenario == "stable-with-knowledge" else 1)
                assert member.poll() is None
                if not other_session:
                    assert launcher.poll() is None
                assert not (self_update_repo / ".legion/temp/self-update.log").exists()
                assert not (run / "stop").exists()
                assert len(calls(self_update_repo / "overseer.jsonl")) == 1
            finally:
                registration.unlink(missing_ok=True)
                member.kill()
                # Let Legion and the fake session leave normally in the no-op case.
                if launcher.poll() is None:
                    with suppress(psutil.NoSuchProcess):
                        children = psutil.Process(launcher.pid).children(recursive=True)
                        for child in reversed(children):
                            with suppress(psutil.NoSuchProcess):
                                child.kill()
                        psutil.wait_procs(children, timeout=5)
                        launcher.kill()


=======
>>>>>>> main
if __name__ == "__main__":
    result = CliRunner().invoke(main, json.loads(sys.argv[1]), input=sys.argv[2])
    print(json.dumps([result.exit_code, result.output]))
