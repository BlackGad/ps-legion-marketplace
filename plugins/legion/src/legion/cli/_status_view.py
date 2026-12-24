from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from legion.console import (
    Cell,
    Facts,
    Lines,
    ListPiece,
    Piece,
    Problem,
    Section,
    View,
)
from legion.core._home import resolve_directory
from legion.core._output import NO_ACCOUNTS
from legion.cli._name_cells import account_cell, account_tools, activity_cell
from legion.core._settings_models import ToolDescriptor
from legion.core._validate import DESCRIPTOR_PROBLEM
from legion.services.installation._tool_install import load_tools
from legion.services.lifecycle._lifecycle import account_setup_guidance
from legion.services.status import (
    AccountStatus,
    ChannelStatus,
    GuardianStatus,
    KnowledgeStatus,
    StatusReport,
)
from legion.services.strategy import StrategySummary


def _display_path(value: str, home: Path) -> str:
    path = Path(value)
    if path.is_absolute():
        with suppress(OSError, RuntimeError, ValueError):
            relative = resolve_directory(path).relative_to(home)
            return f"~/{relative.as_posix()}" if relative.parts else "~"
    return value


def account_list_piece(accounts: list[AccountStatus], *, home: Path | None = None, tools: dict[str, ToolDescriptor | None] | None = None) -> ListPiece:
    if tools is None:
        tools = account_tools(agent.tool for agent in accounts)
    headers = ["Account", "Tool", "Placement", "Details"]
    if home is not None:
        headers.append("Folder")
    rows = []
    for agent in accounts:
        if agent.placement == "ssh":
            detail = f"worker {agent.worker}"
        elif agent.placement == "container":
            detail = {True: "login file present", False: "sign-in needed", None: "login checked at run"}[agent.login_file_present]
        else:
            detail = f"legion {agent.legion_version or 'missing'}"
            if home is not None and agent.local_login_file_present is False:
                detail += ", sign-in needed"
        running = [Cell(f" {agent.running} running", mark="running", role="running")] if home is not None and agent.running else []
        row = [
            account_cell(agent.id, agent.tool, tools.get(agent.tool), tool_in_columns=True),
            Cell(agent.tool, role="muted"),
            Cell(agent.placement),
            Cell(detail, below=running),
        ]
        if home is not None:
            folder = _display_path(agent.config_dir, home) if agent.config_dir else "unknown"
            row.append(Cell(folder if agent.placement == "local" else "", role="id"))
        rows.append(row)
    return ListPiece(headers, rows, NO_ACCOUNTS)


def channel_list_piece(channels: list[ChannelStatus]) -> ListPiece:
    rows = [[Cell(channel.id, role="channel"), Cell(channel.kind), Cell(channel.guardian, role="guardian"), Cell(", ".join(channel.tools) or "none")] for channel in channels]
    empty = "No channels yet. Add one (the Guardian must exist first): legion channel add --id <id> --kind <kind> --target <chat> --guardian <guardian>"
    return ListPiece(["Channel", "Kind", "Guardian", "Supports"], rows, empty)


def problem_count(report: StatusReport) -> str:
    count = len(report.problems)
    return f"{count} {'problem' if count == 1 else 'problems'} found."


def _guardian_rows(guardians: list[GuardianStatus], home: Path, *, more_sessions: int) -> list[list[Cell]]:
    now = datetime.now(UTC)
    sessions = sorted(
        ((guardian.id, session) for guardian in guardians for session in guardian.sessions),
        key=lambda row: (row[1].last_activity, row[1].id),
        reverse=True,
    )
    rows = [
        [Cell(guardian, role="guardian"), Cell(session.id, role="id"), Cell(_display_path(session.repository, home), role="id"), activity_cell(session.last_activity, now)]
        for guardian, session in sessions
    ]
    rows.extend([Cell(guardian.id, role="guardian"), Cell(), Cell(), Cell("" if more_sessions else "none", role="muted")] for guardian in guardians if not guardian.sessions)
    return rows


def _knowledge_facts(knowledge: KnowledgeStatus) -> dict[str, str]:
    facts = {}
    if knowledge.state != "not asked":
        facts["Knowledge"] = knowledge.state
    if knowledge.hub in ("missing", "invalid"):
        facts["Knowledge hub"] = f"{knowledge.hub}: ~/.legion/knowledge"
    if knowledge.hub == "ready" and knowledge.hub_repository is False:
        facts["Knowledge hub"] = "not a git repository: ~/.legion/knowledge"
    if knowledge.missing_accounts:
        facts["Wiki plugin missing in"] = ", ".join(knowledge.missing_accounts)
    return facts


def _strategy_facts(strategy: StrategySummary) -> dict[str, str]:
    position = [name for name in [strategy.goal, strategy.milestone] if name]
    if strategy.tasks:
        position.append(f"task{'s' if len(strategy.tasks) > 1 else ''} {', '.join(strategy.tasks)}")
    facts = {"Strategy": " / ".join(position) or "no current work"}
    if strategy.waiting:
        facts["Waiting"] = "; ".join(strategy.waiting)
    facts["Backlog"] = str(strategy.backlog)
    return facts


def _next_step(report: StatusReport, legion: str) -> list[Piece]:
    if report.guardians or report.settings.state not in ("ok", "missing") or DESCRIPTOR_PROBLEM in report.problems:
        return []
    eligible = [agent for agent in report.accounts if agent.can_lead]
    if not eligible:
        tools = [tool for tool in load_tools() if tool.can_lead("local")]
        guidance = account_setup_guidance(tools, legion=legion, adding_local=bool(report.accounts))
        pieces: list[Piece] = [Section(guidance.heading), Lines([guidance.intro])]
        if guidance.tools:
            pieces.extend([Section("Tools you can use"), ListPiece(["Tool", "Name", "Availability"], [[Cell(value) for value in row] for row in guidance.tools])])
        return [*pieces, Lines(guidance.instructions)]
    lines = []
    if not any(agent.local_login_file_present for agent in eligible):
        lines.extend(["If you haven't signed in yet, run:", "", f"  {legion} account signin {eligible[0].id}"])
        if len(eligible) > 1:
            lines.append("Or sign in to another of your accounts.")
        lines.append("")
    return [
        Section("Next: set up your Guardian"),
        Lines(
            [
                *lines,
                "Open a terminal in your project folder and run:",
                "",
                f"  {legion}",
                "",
                "Legion asks the questions it needs to help you create a Guardian, the lasting identity that leads the work for you.",
            ]
        ),
    ]


def status_view(report: StatusReport, *, home: Path, legion: str = "legion") -> View:
    home = resolve_directory(home)
    next_step = _next_step(report, legion)
    descriptors = account_tools(account.tool for account in report.accounts)
    pieces: list[Piece] = []
    if report.accounts:
        pieces.extend([Section("Accounts"), account_list_piece(report.accounts, home=home, tools=descriptors)])
    elif report.settings.state in ("ok", "missing"):
        pieces.append(Lines([], empty="No accounts yet." if next_step else NO_ACCOUNTS))
    else:
        pieces.append(Facts({"Settings": _display_path(report.settings.path, home)}))
    if report.outlanders:
        rows = [[Cell(row.tool), Cell(_display_path(row.config_dir, home)), Cell(f"Legion {row.legion_version}" if row.legion_version else "Legion not installed")] for row in report.outlanders]
        pieces.extend([Section("Also on this computer, outside Legion"), ListPiece(["Tool", "Folder", "Plugin"], rows)])
    if report.channels:
        pieces.extend([Section("Channels"), channel_list_piece(report.channels)])
    guardian_empty = "No Guardians yet."
    if report.problems:
        guardian_empty = "None available. See Problems."
    elif not next_step:
        guardian_empty += f" Run {legion} to set one up."
    guardian_rows = _guardian_rows(report.guardians, home, more_sessions=report.more_sessions)
    pieces.extend([Section("Guardians"), ListPiece(["Guardian", "Session", "Folder", "Last activity"], guardian_rows, guardian_empty)])
    if report.more_sessions:
        pieces.append(Lines([f"{report.more_sessions} more: {legion} session list"]))
    facts = _knowledge_facts(report.knowledge)
    repository = report.repository
    if repository.mode != "none":
        facts.update(
            {
                "Repository": repository.mode,
                "Newest tag": repository.newest_tag or "none",
                "Assigned Guardian": repository.guardian or "none",
            }
        )
    if repository.handoff is not None:
        facts["Handoff"] = "saved" if repository.handoff == "ok" else repository.handoff
    if report.strategy is not None:
        facts.update(_strategy_facts(report.strategy))
    if facts:
        pieces.append(Facts(facts))
    if report.dispatches:
        tools = {account.id: account.tool for account in report.accounts}
        rows = [
            [
                Cell(row.id, role="id"),
                Cell(row.task or "untitled"),
                account_cell(row.account, (tool := tools.get(row.account, "")), descriptors.get(tool)),
                Cell(row.mode),
                Cell(row.started or "pending"),
                Cell(_display_path(row.report, home), role="id"),
                Cell(f" {row.state}", mark="running", role="running") if row.state == "running" else Cell(row.state),
            ]
            for row in report.dispatches
        ]
        pieces.extend([Section("Dispatches"), ListPiece(["Dispatch", "Task", "Account", "Mode", "Started", "Report", "State"], rows, right_state=True)])
    if report.problems:
        pieces.append(Section("Problems"))
        for problem in report.problems:
            pieces.append(Problem(problem["problem"].rstrip(".") + ".", problem["fix"].rstrip(".") + "."))
        pieces.append(Lines([problem_count(report)]))
    pieces.extend(next_step)
    return View(pieces)
