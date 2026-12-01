# Local, stateful stand-ins for the three plugin CLIs.

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from threading import Event

import psutil

CONFIG = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME", "copilot": "COPILOT_HOME"}
MARKETPLACE = "ps-legion-marketplace"
PLUGIN = f"legion@{MARKETPLACE}"
FAKE_SESSION = "2df8daf6-4f6d-4dd8-8601-cc8a83fe07ff"


def write_shim(bin_dir: Path, name: str, script: Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        (bin_dir / f"{name}.cmd").write_text(f'@echo off\n"{sys.executable}" "{script}" "%~n0" %*\n', encoding="utf-8")
    else:
        shim = bin_dir / name
        command = shlex.join([sys.executable, str(script)])
        shim.write_text(f'#!/bin/sh\nexec {command} "${{0##*/}}" "$@"\n', encoding="utf-8")
        shim.chmod(0o755)


def log_call(path: Path, args: list[str]) -> None:
    with path.open("a", encoding="utf-8") as stream:
        print(json.dumps(args), file=stream)


def stall(path: Path) -> None:
    with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.buffer.read(1)"], stdin=subprocess.PIPE) as child:
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps([child.pid, psutil.Process(child.pid).create_time()]), encoding="ascii")
        pending.replace(path)
        try:
            child.wait(timeout=180)
        except subprocess.TimeoutExpired:
            child.kill()
            raise


def plugin_root(tool: str, folder: Path, plugin: str = PLUGIN) -> Path:
    name, market = plugin.split("@")
    if tool == "copilot":
        return folder / "installed-plugins" / market / name
    return folder / "plugins/cache" / market / name


def list_plugins(tool: str, folder: Path, installed: list[str], disabled: list[str]) -> None:
    rows = []
    for plugin in installed:
        root = plugin_root(tool, folder, plugin)
        version = json.loads((root / "plugin.json").read_text(encoding="utf-8"))["version"]
        enabled = plugin not in disabled
        if tool == "claude":
            rows.append({"id": plugin, "version": version, "installPath": str(root), "enabled": enabled})
        elif tool == "codex":
            print(f"{plugin} {version} {root}" + (" (disabled)" if not enabled else ""))
        else:
            print(f"  * {plugin} (v{version}) ({'enabled' if enabled else 'disabled'})")
    if tool == "claude":
        print(json.dumps(rows))


def request_update(command: list[str], output_path: Path, *, repeat_if_current: bool = False, allow_failure: bool = False) -> None:
    request = subprocess.run(command, check=False, capture_output=True, text=True)
    output = request.stdout + request.stderr
    if repeat_if_current and "skip: self-update (already current)" in output:
        repeated = subprocess.run(command, check=True, capture_output=True, text=True)
        output += repeated.stdout + repeated.stderr
    output_path.write_text(output, encoding="utf-8")
    if not allow_failure:
        request.check_returncode()


def codex_shell(tool: str, args: list[str]) -> tuple[list[str], dict[str, str]]:
    if tool == "codex" and len(args) >= 4 and args[0] == "-c" and args[1].startswith("shell_environment_policy.set.LEGION_CODEX_LAUNCH="):
        policy = tomllib.loads("\n".join(args[1:4:2]))["shell_environment_policy"]["set"]
        return args[4:], policy | {"CODEX_THREAD_ID": FAKE_SESSION}
    return args, {}


def overseer(tool: str, args: list[str], folder: Path, source: str) -> int:
    repo = Path.cwd()
    args, shell_env = codex_shell(tool, args)
    log_call(repo / "overseer.jsonl", args)
    mode = os.environ.get("FAKE_OVERSEER_UVX")
    legion = ["legion"] if mode else [sys.executable, "-m", "legion.cli"]
    resumed = args[0] in ("--resume", "resume") or args[0].startswith("--resume=")
    if resumed and os.environ.get("FAKE_RELAUNCH_PROMPT"):
        (repo / "prompt-pid").write_text(str(os.getpid()), encoding="ascii")
        time.sleep(60)
        return 0
    if tool == "claude" and not resumed:
        project = folder / "projects/fake"
        project.mkdir(parents=True, exist_ok=True)
        (project / f"{args[1]}.jsonl").touch()
    home = Path(os.environ["LEGION_HOME"])
    lease_command = [*legion, "--home", str(home), "lease", "take"]
    lease_env = dict(os.environ)
    if shell_env:
        # The shell may run in a server with a different home. Use the launcher's thread shell configuration.
        lease_env.pop("LEGION_HOME", None)
        lease_env.pop("LEGION_CODEX_LAUNCH", None)
        lease_env.update(shell_env)
        lease_command = [*legion, "lease", "take"]
    identity = ["--tool", tool, "--account", f"{tool}1"]
    if resumed:
        instructions = args[-1]
        if takeover := os.environ.get("FAKE_LEGACY_TAKEOVER"):
            lease_command.extend(["--process-id", str(os.getpid())])
            parents = [parent.pid for parent in psutil.Process().parents()]
            registrations = [(home / ".legion/run" / f"{pid}.pid", str(pid)) for pid in parents]
            assert any(path.is_file() and path.read_text(encoding="utf-8").splitlines() == [pid] for path, pid in registrations)
            assert "Take the lease," in instructions
            bare = subprocess.run(lease_command, capture_output=True, text=True, check=False)
            assert bare.returncode != 0
            assert "Pass --tool and --account" in bare.stderr
            instructions = Path(takeover).read_text(encoding="utf-8").split("The lease is ", 1)[1]
        command = re.search(r"`(legion lease take[^`]*)`", instructions)
        if takeover:
            assert command
        if command:
            identity = shlex.split(command[1].replace("<tool>", tool).replace("<id>", f"{tool}1"))[3:]
    subprocess.run(
        [*lease_command, *identity],
        check=True,
        env=lease_env,
    )
    request_again = repo / "request-again"
    output_path = repo / "self-update-request.txt"
    if resumed and (mode or not request_again.exists()):
        assert "Continue the fake task." in (repo / ".legion/state/handoff.md").read_text(encoding="utf-8")
        (repo / "resumed-config.json").write_text(json.dumps([str(folder), os.environ.get("TELEGRAM_STATE_DIR")]), encoding="utf-8")
        if mode:
            # The playground owner signals the live lease holder to run the installed command.
            deadline = time.monotonic() + 15 * 60
            while time.monotonic() < deadline:
                if request_again.exists():
                    request_again.unlink()
                    request_update([*legion, "update", "--self", "--yes", "--source", source], output_path)
                time.sleep(0.25)
        else:
            if os.environ.get("FAKE_FAILED_WORKER_PROBE"):
                (repo / "replacement-pid").write_text(f"{os.getpid()}\n", encoding="ascii")
                Event().wait(60)
            else:
                time.sleep(1)
        return 0
    if tool == "codex":
        # The test requests from outside this process tree, as an app-server command does.
        pending = repo / "codex-ready.tmp"
        pending.write_text(json.dumps(shell_env), encoding="utf-8")
        pending.replace(repo / "codex-ready")
        time.sleep(60)
        return 0
    request_again.unlink(missing_ok=True)
    if mode == "1":
        legion = ["uvx", "--isolated", "--from", f"{Path(source) / 'plugins/legion'}[mcp]", "legion"]
    copilot = ["--session-id", FAKE_SESSION] if tool == "copilot" else []
    bare_python = os.environ.get("FAKE_OVERSEER_BARE_PYTHON")
    source_args = [] if os.environ.get("FAKE_OVERSEER_DEFAULT_SOURCE") else ["--source", source]
    command = [bare_python, "-m", "legion.cli", "update", "--self", "--yes"] if bare_python else [*legion, "update", "--self", "--yes", *source_args, *copilot]
    request_update(command, output_path, repeat_if_current=not source_args, allow_failure=bool(bare_python))
    time.sleep(60)
    return 0


def main(tool: str, args: list[str]) -> int:
    folder = Path(os.environ[CONFIG[tool]])
    folder.mkdir(parents=True, exist_ok=True)
    log_call(folder / "fake-cli.log", args)
    if args[:1] != ["plugin"] and (source := os.environ.get("FAKE_OVERSEER_REQUEST")):
        return overseer(tool, args, folder, source)
    group, verb, *operands = args
    if group != "plugin":
        raise ValueError(f"unexpected {tool} arguments: {args}")
    marketplace = verb == "marketplace"
    if marketplace:
        verb, *operands = operands
    qualified = f"marketplace {verb}" if marketplace else f"plugin {verb}"
    if os.environ.get("FAKE_CLI_STALL") == qualified:
        stall(Path(os.environ["LEGION_HOME"]) / "cli-stall-pid")
    fail_folder = os.environ.get("FAKE_CLI_FAIL_FOLDER")
    if os.environ.get("FAKE_CLI_FAIL") in (verb, qualified) and (fail_folder is None or Path(fail_folder) == folder):
        return fail_command(tool, qualified)

    state_file = folder / "fake-cli.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {"marketplaces": {}, "plugins": []}
    markets: dict[str, str | dict[str, str]] = state["marketplaces"]
    installed: list[str] = state["plugins"]
    if verb == "list":
        assert operands == (["--json"] if marketplace or tool == "claude" else []), args
        if marketplace:
            rows = [{"name": name, **(root if isinstance(root, dict) else {"root": root})} for name, root in markets.items()]
            print(json.dumps({"marketplaces": rows} if tool == "codex" else rows))
        else:
            list_plugins(tool, folder, installed, state.get("disabled", []))
        return 0

    if marketplace and verb == "add":
        [location] = operands
        checkout = os.environ.get("FAKE_CLI_MARKETPLACE_CHECKOUT")
        source = Path(checkout if checkout and location == "BlackGad/ps-legion-marketplace#stable" else location).resolve()
        manifest = json.loads((source / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        markets[manifest["name"]] = str(source)
    elif marketplace and verb == "remove":
        name, *flags = operands
        assert flags == (["--force"] if tool == "copilot" else []), args
        del markets[name]
    elif marketplace and verb == ("upgrade" if tool == "codex" else "update"):
        # Local sources are already current. Plugin update reads the latest files there.
        # Codex refuses to upgrade a local marketplace by name; a bare upgrade skips it.
        assert (tool == "codex" and not operands) or (tool != "codex" and len(operands) == 1 and operands[0] in markets), args
    elif not marketplace and verb in (("add",) if tool == "codex" else ("install", "update")):
        [plugin] = operands
        name, market = plugin.split("@")
        location = markets[market]
        assert isinstance(location, str), "fake installs require a local marketplace"
        source = Path(location)
        manifest = json.loads((source / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        relative = next(row["source"] for row in manifest["plugins"] if row["name"] == name)
        root = plugin_root(tool, folder, plugin)
        root.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source / relative, root, dirs_exist_ok=True)
        if plugin not in installed:
            installed.append(plugin)
        if plugin in state.get("disabled", []):
            state["disabled"].remove(plugin)
    elif not marketplace and verb == ("remove" if tool == "codex" else "uninstall"):
        [plugin] = operands
        installed.remove(plugin)
        shutil.rmtree(plugin_root(tool, folder, plugin))
    else:
        raise ValueError(f"unexpected {tool} arguments: {args}")
    state_file.write_text(json.dumps(state), encoding="utf-8")
    return 0


def fail_command(tool: str, qualified: str) -> int:
    if marker := os.environ.get("FAKE_FAILED_WORKER_PROBE"):
        worker = next(parent for parent in psutil.Process().parents() if "legion.services.lifecycle._self_update" in parent.cmdline())
        Path(marker).write_text(str(worker.pid), encoding="ascii")
    if os.environ.get("FAKE_CLI_FAILURE_TAIL"):
        for index in range(10):
            print(f"failure detail {index}", flush=True)
    print(f"fake {tool}: {qualified} failed", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2:]))
