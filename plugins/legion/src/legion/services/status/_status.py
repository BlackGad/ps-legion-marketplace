from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import psutil

from legion.core import _process
from legion.core._home import home_path
from legion.core._run import is_member
from legion.core._settings_io import missing_settings_message
from legion.core._settings_models import (
    ChannelDescriptor,
    PersonalisationSettings,
    ToolDescriptor,
)
from legion.core._validate import load_descriptors
from legion.services.lifecycle import _targets

if TYPE_CHECKING:
    from legion.services.status import RepositoryStatus, StatusReport
    from legion.services.strategy import StrategySummary


def repository_line(repository: RepositoryStatus) -> str:
    if repository.mode == "none":
        return "repo none"
    return f"repo {repository.mode}   lease: {repository.lease}   handoff: {'yes' if repository.handoff else 'no'}"


def strategy_line(strategy: StrategySummary) -> str:
    position = " / ".join([*(name for name in (strategy.goal, strategy.milestone) if name), *([f"task{'s' if len(strategy.tasks) > 1 else ''} {', '.join(strategy.tasks)}"] if strategy.tasks else [])])
    parts = [position or "no current work"]
    if strategy.waiting:
        parts.append(f"waiting: {'; '.join(strategy.waiting)}")
    parts.append(f"backlog: {strategy.backlog}")
    return "strategy: " + " | ".join(parts)


def _read_command_line(pid: int) -> str:
    try:
        return " ".join(psutil.Process(pid).cmdline())
    except psutil.Error:
        return ""


def _session() -> Optional[tuple[str, str]]:
    if sys.platform != "win32":
        return None
    owner = _process.owner_process()
    return owner.name.removesuffix(".exe"), _read_command_line(owner.pid)


def channel_warnings(settings: PersonalisationSettings, home: Path, tools: list[ToolDescriptor]) -> list[str]:
    if is_member(os.environ):
        return []
    try:
        if not any(os.environ.get(tool.config_env) for tool in tools):
            return []
        session = _session()
        if not session or not session[1]:
            return []
        matches = [tool for tool in tools if tool.command == session[0] and os.environ.get(tool.config_env)]
        if len(matches) != 1:
            return []
        tool = matches[0]
        folder = _targets.folder_key(home_path(os.environ[tool.config_env], home))
        accounts = [agent for agent in settings.agents if agent.tool == tool.id and _targets.folder_key(_targets.account_folder(home, agent)) == folder]
        if len(accounts) != 1:
            return []
        descriptors = load_descriptors(ChannelDescriptor, "channel.json")
        warnings = []
        for channel in settings.channels:
            if accounts[0].id not in channel.accounts:
                continue
            kinds = [kind for kind in descriptors if kind.id == channel.kind]
            launch = kinds[0].launch.get(tool.id, []) if len(kinds) == 1 else []
            if not launch or not re.match(r"^--?[a-z]", launch[0]) or launch[0] in session[1]:
                continue
            warnings.append(f"legion: channel {channel.id} is bound to this account but not connected in this session; restart with legion to connect it.")
        return warnings
    except Exception:
        return []  # Uncertain sessions and descriptors must never interrupt status or warn.


def status_lines(report: StatusReport) -> list[str]:
    settings = report.settings
    if settings.state == "ok":
        lines = ["accounts", *(f"  {agent.id}  {agent.tool}  {agent.config_dir}  legion {agent.legion_version or 'missing'}" for agent in report.accounts)]
    elif settings.state == "missing":
        lines = [missing_settings_message(settings.path)]
    else:
        problem = "cannot be read" if settings.state == "unreadable" else "are not valid"
        lines = [f"legion settings {problem}: {settings.path}; run legion setup"]
    if report.outlanders:
        lines.extend(["outlanders", *(f"  {row.tool}  {row.config_dir}  legion {row.legion_version or 'missing'}" for row in report.outlanders)])
    lines.extend(f"channels {channel.id} ({channel.kind}) -> {', '.join(channel.accounts)}" for channel in report.channels)
    lines.append("guardians" if report.guardians else "guardians: none")
    for guardian in report.guardians:
        state = f"awake in {guardian.awake_in}" if guardian.awake_in else "asleep"
        lines.append(f"  {guardian.id}  {state}")
    knowledge = report.knowledge
    lines.append(f"knowledge: {'off (not asked)' if knowledge.state == 'off' else knowledge.state}")
    if knowledge.hub in ("missing", "invalid"):
        lines.append(f"  knowledge hub {knowledge.hub}: ~/.legion/knowledge")
    if knowledge.hub == "ready" and knowledge.hub_repository is False:
        lines.append("  knowledge hub is not a git repository: ~/.legion/knowledge")
    if knowledge.missing_accounts:
        lines.append(f"  wiki plugin missing in: {', '.join(knowledge.missing_accounts)}")
    lines.append(repository_line(report.repository))
    lines.append(f"assigned Guardian: {report.repository.guardian or 'none'}")
    if report.strategy is not None:
        lines.append(strategy_line(report.strategy))
    lines.extend(report.warnings)
    return lines
