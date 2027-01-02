# An account's program, found from settings and the tool descriptor.

import os
import shutil
import sys
from pathlib import Path
from typing import Optional

from legion.core import _settings_io
from legion.core._generated import owner_shell_literal
from legion.core._home import full_path, hint_needs_home, home_path
from legion.core._settings_models import (
    Agent,
    ResolvedWorker,
    ToolDescriptor,
    resolve_worker,
)
from legion.services.installation import _user_path


class LauncherError(Exception):
    def __init__(self, message: str, *, program_missing: bool = False) -> None:
        super().__init__(message)
        self.program_missing = program_missing


def nonlocal_refusal(agent: Agent, alias: str | None) -> str:
    destination = f"on worker {alias}" if alias is not None else "in a local container"
    return f"account {agent.id} runs {destination}; only accounts on this machine lead or run directly."


class StockProgramMissingError(LauncherError):
    def __init__(self, tool: str, recovery: str) -> None:
        self.tool = tool
        super().__init__(f"{tool} is not installed; run {recovery}", program_missing=True)


class NewTerminalError(LauncherError):
    def __init__(self, tool: ToolDescriptor) -> None:
        super().__init__(f"{tool.title} is installed, but this terminal cannot see it yet.", program_missing=True)

    def retry(self, command: str | None) -> str:
        if command is None:
            return f"{self}\nOpen a new terminal and run the same command there."
        return f"{self}\nOpen a new terminal and run this there:\n\n  {command}"


def _owner_command(home: Path) -> str:
    return f"legion --home {owner_shell_literal(str(home))}" if hint_needs_home(home) else "legion"


# shutil.which spells the extension as PATHEXT does (codex.CMD); the folder entry has the file's own spelling.
def _on_disk(path: Path) -> Path:
    for entry in path.parent.iterdir():
        if os.path.normcase(entry.name) == os.path.normcase(path.name):
            return entry
    return path


# A command on PATH.
def find_command(name: str) -> Optional[Path]:
    found = shutil.which(name)
    return _on_disk(Path(found).absolute()) if found else None


def local_bin_command(name: str) -> Optional[Path]:
    if sys.platform == "win32":
        return None
    found = shutil.which(name, path=str(Path.home() / ".local/bin"))
    return Path(found) if found else None


def stock_command(tool: ToolDescriptor) -> Optional[Path]:
    return find_command(tool.command) or local_bin_command(tool.command)


def registered_command(path: str, home: Path) -> Optional[Path]:
    command = full_path(home_path(path, home))
    return command if command.is_file() else None


def command_prefix(program: Path) -> tuple[Path, list[str]]:
    if program.suffix.lower() == ".ps1":
        return Path("pwsh"), ["-NoProfile", "-File", str(program)]
    return program, []


# The caller knows whether a registered local account uses the stock CLI: `legion install` offers it then, `account add` otherwise.
def target(agent: Agent, tool: ToolDescriptor, home: Path, *, worker: ResolvedWorker | None = None, registered: bool = True) -> Path:
    if worker is None:
        worker = resolve_worker(_settings_io.load_or_empty(home, references=False), agent.worker)
    if worker.kind != "local":
        raise LauncherError(nonlocal_refusal(agent, worker.alias))
    if agent.command is not None:
        command = registered_command(agent.command, home)
        if command is not None:
            return command
        raise LauncherError(f"account {agent.id}: its registered command does not exist; restore it or correct `command` in personalisation.json", program_missing=True)
    stock = stock_command(tool)
    if stock is None:
        if sys.platform == "win32" and _user_path.find_persistent_command(tool.command):
            raise NewTerminalError(tool)
        if not tool.plugin:
            raise LauncherError(f"{tool.id} is not installed. {tool.install.hint}", program_missing=True)
        raise StockProgramMissingError(tool.id, f"{_owner_command(home)} " + ("install" if registered else f"account add {tool.id}"))
    return stock
