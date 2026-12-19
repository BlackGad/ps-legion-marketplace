from __future__ import annotations

from typing import TYPE_CHECKING

from legion.core._settings_io import missing_settings_message
from legion.core._validate import problem_line

if TYPE_CHECKING:
    from legion.services.status import AccountStatus, RepositoryStatus, StatusReport
    from legion.services.strategy import StrategySummary


def repository_line(repository: RepositoryStatus) -> str:
    if repository.mode == "none":
        return "repo none"
    return f"repo {repository.mode}   newest tag: {repository.newest_tag or 'none'}   handoff: {'yes' if repository.handoff else 'no'}"


def strategy_line(strategy: StrategySummary) -> str:
    position = " / ".join([*(name for name in (strategy.goal, strategy.milestone) if name), *([f"task{'s' if len(strategy.tasks) > 1 else ''} {', '.join(strategy.tasks)}"] if strategy.tasks else [])])
    parts = [position or "no current work"]
    if strategy.waiting:
        parts.append(f"waiting: {'; '.join(strategy.waiting)}")
    parts.append(f"backlog: {strategy.backlog}")
    return "strategy: " + " | ".join(parts)


def _account_lines(agent: AccountStatus) -> list[str]:
    if agent.placement == "ssh":
        return [f"  {agent.id}  {agent.tool}  SSH worker {agent.worker}"]
    if agent.placement == "container":
        login = {True: "login file present", False: "sign-in needed", None: "login checked at run"}[agent.login_file_present]
        return [f"  {agent.id}  {agent.tool}  container  {login}"]
    return [f"  {agent.id}  {agent.tool}  local  {agent.config_dir or 'unknown'}  legion {agent.legion_version or 'missing'}"]


def status_lines(report: StatusReport) -> list[str]:
    settings = report.settings
    lines = []
    if settings.state == "ok":
<<<<<<< HEAD
        lines.extend(["accounts", *(line for agent in report.accounts for line in _account_lines(agent))])
=======
        lines = ["accounts", *(line for agent in report.accounts for line in _account_lines(agent))]
        if not report.accounts:
            lines.append("  No accounts yet. Run legion account add <tool> to add an account.")
>>>>>>> feat/install-finishes-setup
    elif settings.state == "missing":
        lines = [missing_settings_message(settings.path)]
    else:
<<<<<<< HEAD
        lines.append(f"settings: {settings.path}")
=======
        problem = "cannot be read" if settings.state == "unreadable" else "are not valid"
        lines = [f"legion settings {problem}: {settings.path}; run legion install"]
>>>>>>> feat/install-finishes-setup
    if report.outlanders:
        lines.extend(["outlanders", *(f"  {row.tool}  {row.config_dir}  legion {row.legion_version or 'missing'}" for row in report.outlanders)])
    lines.extend(f"channels {channel.id} ({channel.kind}) -> {channel.guardian}  supports: {', '.join(channel.tools) or 'none'}" for channel in report.channels)
    lines.append("guardians" if report.guardians else "guardians: none")
    for guardian in report.guardians:
        state = f"awake in {guardian.awake_in}" if guardian.awake_in else "asleep"
        if guardian.channel is not None:
            state += f"  channel {guardian.channel}" if guardian.channel else "  console only"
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
    if report.dispatches:
        lines.append("dispatches")
        for row in report.dispatches:
            lines.append(f"  {row.id}  {row.task or 'untitled'}  {row.account}  {row.mode}  {row.state}  started {row.started or 'pending'}  report {row.report}")
    lines.extend(report.warnings)
    if report.problems:
        lines.extend(["problems", *(f"  {problem_line(problem)}" for problem in report.problems)])
        count = len(report.problems)
        lines.append(f"{count} {'problem' if count == 1 else 'problems'} found.")
    return lines
