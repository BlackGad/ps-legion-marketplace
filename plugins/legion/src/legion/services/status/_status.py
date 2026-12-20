from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from legion.core._output import NO_ACCOUNTS, list_lines
from legion.core._validate import DESCRIPTOR_PROBLEM, load_tool_descriptor, problem_line
from legion.services.installation._tool_install import load_tools
from legion.services.lifecycle._lifecycle import account_guidance

if TYPE_CHECKING:
    from legion.services.status import (
        AccountStatus,
        ChannelStatus,
        KnowledgeStatus,
        RepositoryStatus,
        StatusReport,
    )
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


def account_list(report: StatusReport, *, show_folder: bool = False) -> tuple[list[AccountStatus], list[str]]:
    if not report.accounts:
        return [], [NO_ACCOUNTS]
    rows = []
    for agent in report.accounts:
        if agent.placement == "ssh":
            detail = f"worker {agent.worker}"
        elif agent.placement == "container":
            detail = {True: "login file present", False: "sign-in needed", None: "login checked at run"}[agent.login_file_present]
        else:
            detail = f"legion {agent.legion_version or 'missing'}"
            if show_folder and agent.local_login_file_present is False:
                detail += ", sign-in needed"
        folder = (agent.config_dir or "unknown") if show_folder and agent.placement == "local" else ""
        tool = load_tool_descriptor(agent.tool)
        label = agent.tool
        if tool and tool.fixed_profile:
            label = tool.title
            detail += ", sign-in unknown"
        rows.append([agent.id, label, agent.placement, detail, folder])
    return report.accounts, list_lines("accounts", rows)


def channel_list(report: StatusReport) -> tuple[list[ChannelStatus], list[str]]:
    if not report.channels:
        return [], ["No channels yet. Add one (the Guardian must exist first): legion channel add --id <id> --kind <kind> --target <chat> --guardian <guardian>"]
    rows = [[channel.id, channel.kind, channel.guardian, f"supports: {', '.join(channel.tools) or 'none'}"] for channel in report.channels]
    return report.channels, list_lines("channels", rows)


def problem_note(report: StatusReport) -> str | None:
    count = len(report.problems)
    return f"{count} {'problem' if count == 1 else 'problems'} found. Run legion status to see them." if count else None


def _next_step(report: StatusReport, legion: str, home: Path | None) -> list[str]:
    if report.guardians or report.settings.state not in ("ok", "missing") or DESCRIPTOR_PROBLEM in report.problems:
        return []
    eligible = [agent for agent in report.accounts if agent.can_lead]
    if not eligible:
        tools = [tool for tool in load_tools() if tool.can_lead("local")]
        return account_guidance(tools, home=home, legion=legion, adding_local=bool(report.accounts))
    lines = ["Next: set up your Guardian"]
    if not any(agent.local_login_file_present for agent in eligible):
        lines.extend(["  If you haven't signed in yet, run:", "", f"  {legion} account signin {eligible[0].id}"])
        if len(eligible) > 1:
            lines.append("  Or sign in to another of your accounts.")
        lines.append("")
    return [
        *lines,
        "  Open a terminal in your project folder and run:",
        "",
        f"  {legion}",
        "",
        "  Legion asks the questions it needs to help you create a Guardian, the lasting identity that leads the work for you.",
    ]


def _knowledge_lines(knowledge: KnowledgeStatus) -> list[str]:
    lines = []
    if knowledge.state != "not asked":
        lines.append(f"knowledge: {knowledge.state}")
    if knowledge.hub in ("missing", "invalid"):
        lines.append(f"  knowledge hub {knowledge.hub}: ~/.legion/knowledge")
    if knowledge.hub == "ready" and knowledge.hub_repository is False:
        lines.append("  knowledge hub is not a git repository: ~/.legion/knowledge")
    if knowledge.missing_accounts:
        lines.append(f"  wiki plugin missing in: {', '.join(knowledge.missing_accounts)}")
    return lines


def status_lines(report: StatusReport, *, home: Path | None = None, legion: str = "legion") -> list[str]:
    if report.accounts:
        _, lines = account_list(report, show_folder=True)
    elif report.settings.state in ("ok", "missing"):
        lines = ["No accounts yet."]
    else:
        lines = [f"settings: {report.settings.path}"]
    if report.outlanders:
        lines.extend(
            list_lines(
                "also on this computer, outside Legion",
                [(row.tool, row.config_dir, f"Legion {row.legion_version}" if row.legion_version else "Legion not installed") for row in report.outlanders],
            )
        )
    if report.channels:
        lines.extend(channel_list(report)[1])
    if report.guardians:
        rows = []
        for guardian in report.guardians:
            state = f"awake in {guardian.awake_in}" if guardian.awake_in else "asleep"
            if guardian.waiting_in:
                state = f"waiting for a session to claim the launch in {guardian.waiting_in}"
            if guardian.channel is not None:
                state += f"  channel {guardian.channel}" if guardian.channel else "  console only"
            rows.append((guardian.id, state))
        lines.extend(list_lines("guardians", rows))
    else:
        lines.append("guardians: none")
    lines.extend(_knowledge_lines(report.knowledge))
    if report.repository.mode != "none":
        lines.append(repository_line(report.repository))
        lines.append(f"assigned Guardian: {report.repository.guardian or 'none'}")
    if report.strategy is not None:
        lines.append(strategy_line(report.strategy))
    if report.dispatches:
        rows = [(row.id, row.task or "untitled", row.account, row.mode, row.state, f"started {row.started or 'pending'}  report {row.report}") for row in report.dispatches]
        lines.extend(list_lines("dispatches", rows))
    if report.problems:
        lines.extend(["problems", *(f"  {problem_line(problem)}" for problem in report.problems)])
        count = len(report.problems)
        lines.append(f"{count} {'problem' if count == 1 else 'problems'} found.")
    if next_step := _next_step(report, legion, home):
        lines.extend(["", *next_step])
    return lines
