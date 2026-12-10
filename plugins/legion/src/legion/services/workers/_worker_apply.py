import re
import shutil
import stat
from collections.abc import Sequence
from pathlib import Path

import click

from legion.core import _home, _lifetime, _settings_io
from legion.core._apply import apply
from legion.core._atomic_write import atomic_write_bytes
from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import bound_commands
from legion.services.accounts import _accounts
from legion.services.dispatch import DispatchError
from legion.services.installation import _tool_install, _uv_tool
from legion.services.installation._update import compare_versions
from legion.services.lifecycle import _lifecycle, _targets

_VERSION = re.compile(r"(?<!\S)v?(\d+\.\d+\.\d+(?:[.+-][\w.+-]+)?)(?=\s|$)", re.ASCII)


def _track_file(home: Path) -> Path:
    path = _home.run_folder(home) / "remote" / "track"
    if not _home.owner_path_safe(path, home):
        raise ValueError("worker track path contains a link")
    return path


def installed_track(home: Path) -> str:
    path = _track_file(home)
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("worker track is not a regular file")
        with path.open(encoding="ascii") as stream:
            track = stream.read(9)
    except FileNotFoundError:
        return "release"
    if track not in ("release\n", "main\n"):
        raise ValueError("worker track is invalid")
    return track.removesuffix("\n")


def _step(name: str, result: str, version: str | None = None) -> None:
    safe_version = _VERSION.search(version or "")
    suffix = f" {safe_version[1]}" if safe_version else ""
    click.echo(f"legion-step {name} {result}{suffix}")


def _version_step(name: str, before: str | None, after: str) -> None:
    _step(name, "skip" if before == after else "installed" if before is None else "updated", after)


def _vendor(installer: _tool_install.ToolInstaller, name: str, before: str | None) -> None:
    code = installer.install(name, "zip" if name == "git" else None, reinstall=name != "git")
    # Windows installers register new folders on the saved PATH.
    with _lifecycle.saved_path():
        after = _tool_install.installed_version(_tool_install.find_recipe(name))
    if code or not after or after == "persisted PATH":
        raise _tool_install.ToolInstallError(f"{name} not available after installation")
    _version_step(name, before, after)


def _plugin_versions(home: Path) -> dict[str, str | None]:
    settings = _settings_io.load_or_empty(home)
    versions: dict[str, str | None] = {}
    for agent in settings.agents:
        if not _targets.is_host_account(settings, agent):
            continue
        folder = _targets.account_folder(home, agent)
        if not _home.owner_path_safe(folder, home):
            raise ValueError("worker account path contains a link")
        versions[agent.id] = _targets.installed_version(folder, _accounts.get_tool(agent.tool))
    return versions


def _plugins(home: Path, ref: str, updating: bool) -> None:
    before = _plugin_versions(home)
    with _lifecycle.saved_path(), bound_commands(_lifecycle.COMMAND_SECONDS):
        plan = _lifecycle.plan(home, "update" if updating else "install", ref=ref, source_explicit=True, worker=True)
        if apply(plan, yes=True, say=lambda _line: None, errors=_lifecycle.ERRORS).exit_code:
            raise _lifecycle.LifecycleError("worker plugin lifecycle failed")
    after = _plugin_versions(home)
    changes = [version for account, version in after.items() if version is not None and version != before.get(account)]
    if not all(after.values()):
        raise _lifecycle.LifecycleError("worker plugin is missing after apply")
    if changes:
        newest = changes[0]
        for version in changes[1:]:
            if compare_versions(version, newest) > 0:
                newest = version
        updated = any(before.get(account) and before[account] != version for account, version in after.items())
        _step("plugin", "updated" if updated else "installed", newest)
    else:
        _step("plugin", "skip")


def apply_worker(home: Path, tools: Sequence[str], ref: str) -> int:
    step = "legion"
    try:
        if _lifetime.administrator() or not _home.owner_path_safe(home / ".legion", home):
            raise ValueError("worker apply requires a dedicated login")
        track_file = _track_file(home)
        previous_track = installed_track(home)
        platform = _tool_install.current_platform()
        installer = _tool_install.ToolInstaller(home, platform, True, lambda _line: None, unattended=True)
        bin_folder = home / ".local" / "bin"
        with _lifecycle.saved_path(bin_folder):
            step = "git"
            git = _tool_install.installed_version(_tool_install.find_recipe("git"))
            if not git and platform != "windows":
                raise _tool_install.ToolInstallError("Git must be installed before worker apply")
            if git:
                _step(step, "skip", git)
            else:
                _vendor(installer, step, git)

            step = "legion"
            uv = _uv_tool.find_uv()
            if uv is None:
                raise _uv_tool.UvToolError(_uv_tool.UV_MISSING)
            before = _uv_tool.installed_version(uv, updating=True)
            # The bootstrap pins uv to this folder, even if another Legion is on PATH.
            target = _uv_tool.bin_directory(uv)
            if target is None or not _home.same_path(_home.resolve_directory(target), _home.resolve_directory(bin_folder)):
                raise _uv_tool.UvToolError("worker uv tool folder is not pinned")
            needs_repair = previous_track != ref or not shutil.which("legion", path=str(bin_folder))
            result = _uv_tool.install(PLUGIN_ROOT, home, updating=before is not None, progress=lambda _line: None, force=needs_repair)
            after = _uv_tool.installed_version(uv, updating=True)
            if result.state == "scheduled" or after != _uv_tool.plugin_version(PLUGIN_ROOT) or not shutil.which("legion", path=str(bin_folder)):
                raise _uv_tool.UvToolError("worker Legion command was not installed")
            assert after is not None
            _version_step(step, before, after)

            # Recover a missing program needed by an existing account before refreshing its plugin.
            settings = _settings_io.load_or_empty(home)
            managed = {agent.tool for agent in settings.agents if _targets.is_host_account(settings, agent)}
            pending = dict.fromkeys(tools)
            for name in list(pending):
                step = name
                version = _tool_install.installed_version(_tool_install.find_recipe(name))
                if version is None and name in managed:
                    _vendor(installer, name, version)
                    del pending[name]
            step = "plugin"
            _plugins(home, ref, before is not None)
            for name in pending:
                step = name
                with _lifecycle.saved_path():
                    version = _tool_install.installed_version(_tool_install.find_recipe(name))
                    _vendor(installer, name, version)
            step = "legion"
            if previous_track != ref or not track_file.is_file():
                atomic_write_bytes(track_file, f"{ref}\n".encode("ascii"))
    except (*_lifecycle.ERRORS, DispatchError, ValueError):
        _step(step, "failed")
        return 1
    return 0
