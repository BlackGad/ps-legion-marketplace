from dataclasses import dataclass, field, replace
from pathlib import Path

from legion.reports._name_cells import account_cell, account_tools
from legion.reports._proofs import proof_line
from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Piece,
    Section,
    View,
)
from legion.core._home import resolve_directory, same_path
from legion.services.installation._tool_install import load_tools
from legion.services.lifecycle._account_guidance import account_setup_guidance
from legion.services.sessions._session import activity_text
from legion.services.status._models import Issue, IssueCode, StatusReport


@dataclass(frozen=True)
class StatusRow:
    id: str
    cells: list[Cell]
    issue: Issue | None = None


@dataclass(frozen=True)
class StatusGroup:
    title: str
    rows: list[StatusRow]
    columns: list[str] = field(default_factory=list)
    empty: str = ""


def status_title(report: StatusReport) -> str:
    count = len(report.issues)
    return f"Status / {count} {'problem' if count == 1 else 'problems'}" if count else "Status"


def issue_action(issue: Issue) -> str:
    if issue.code == IssueCode.CHANNEL_CONNECTION:
        return "Open channel"
    if issue.code == IssueCode.GUARDIAN_NEEDS_DUTY:
        return "Add duty"
    if issue.fix is None:
        return "Check again"
    if issue.fix.command is None:
        return "Show details"
    return {
        IssueCode.ACCOUNT_SIGNED_OUT: "Sign in",
        IssueCode.WORKER_NEEDS_DEPLOY: "Update",
        IssueCode.SERVICE_STOPPED: "Start",
        IssueCode.SERVICE_OUTDATED: "Restart",
    }[issue.code]


def _problem_row(row: StatusRow) -> bool:
    return row.issue is None


def _row_issue(issues: list[Issue], item: str, code: IssueCode, failed: str) -> Issue | None:
    return next((issue for issue in issues if (issue.item == item and issue.code == code) or (issue.item == failed and issue.code == IssueCode.CHECK_FAILED)), None)


def _problem_state(issue: Issue) -> Cell:
    if issue.code in (IssueCode.SETTINGS_RETIRED, IssueCode.COMMAND_NOT_ON_PATH, IssueCode.SERVICE_PORT_UNAVAILABLE):
        return Cell(issue.message, role="danger" if issue.code == IssueCode.SERVICE_PORT_UNAVAILABLE else "low")
    state = {
        IssueCode.SETTINGS_INVALID: "Needs attention",
        IssueCode.DESCRIPTORS_INVALID: "Damaged",
        IssueCode.GUARDIAN_INVALID: "Damaged",
        IssueCode.GUARDIAN_NEEDS_DUTY: "Needs a duty",
        IssueCode.HANDOVER_FAILED: "Update failed",
        IssueCode.REMOVAL_FAILED: "Uninstall failed",
        IssueCode.SERVICE_STOPPED: "Not running",
        IssueCode.SERVICE_OUTDATED: "Older version",
        IssueCode.POST_UNAVAILABLE: "Unavailable",
        IssueCode.KNOWLEDGE_UNAVAILABLE: "Unavailable",
        IssueCode.CHECK_FAILED: "Check failed",
    }[issue.code]
    detail = (
        [Cell(issue.message, role="hint")]
        if issue.code in (IssueCode.HANDOVER_FAILED, IssueCode.REMOVAL_FAILED, IssueCode.SERVICE_OUTDATED, IssueCode.SETTINGS_INVALID, IssueCode.DESCRIPTORS_INVALID, IssueCode.KNOWLEDGE_UNAVAILABLE)
        else []
    )
    return Cell(state, role="danger", below=detail)


def status_groups(report: StatusReport) -> list[StatusGroup]:
    tools = account_tools(account.tool for account in report.accounts)
    accounts = []
    for account in report.accounts:
        issue = _row_issue(report.issues, account.id, IssueCode.ACCOUNT_SIGNED_OUT, f"Account {account.id}")
        state = {True: Cell("Ready", role="done"), False: Cell("Signed out", role="low"), None: Cell("Unknown")}[account.login_file_present]
        if issue and issue.code == IssueCode.CHECK_FAILED:
            state = _problem_state(issue)
        label = account_cell(account.id, account.tool, tools.get(account.tool))
        accounts.append(
            StatusRow(
                account.id,
                [
                    Cell(parts=[replace(label, parts=[], hide_when_tight=True), *label.parts], word_limit=True),
                    Cell({"local": "this computer", "container": "container", "ssh": account.worker or "SSH"}[account.placement]),
                    Cell(account.legion_version or "Unknown"),
                    state,
                ],
                issue,
            )
        )
    workers = []
    for worker in report.workers:
        issue = _row_issue(report.issues, worker.id, IssueCode.WORKER_NEEDS_DEPLOY, f"Worker {worker.id}")
        system = {"linux": "Linux", "macos": "macOS", "windows": "Windows"}.get(worker.system or "", "Unknown")
        if issue and issue.code == IssueCode.WORKER_NEEDS_DEPLOY:
            state = Cell("Older version" if worker.system else "Older setup", role="low")
        elif issue:
            state = _problem_state(issue)
        else:
            state = Cell("Ready", role="done") if worker.system and worker.legion_version else Cell("Unknown")
        workers.append(StatusRow(worker.id, [Cell(worker.id, word_limit=True), Cell(system), Cell(worker.legion_version or "Unknown"), state], issue))
    legion = report.legion
    service = Cell({"unavailable": "Not available here", "stopped": "Not running"}.get(legion.service.state, legion.service.state.title()))
    if legion.service.state == "running":
        version = legion.service.version
        label = f"Running ({version})" if version and version != legion.version else "Running"
        service = Cell(label, role="done")
    if legion.service.started_at is not None:
        service = replace(service, parts=[Cell(f"  since {activity_text(legion.service.started_at, clock=True)}", role="muted", hide_when_tight=True)])
    folder = Path(legion.folder)
    folder_label = "~/.legion" if same_path(folder.parent, resolve_directory(Path.home())) else legion.folder
    facts = {
        "Version": Cell(legion.version or "Unknown"),
        "Service": service,
        "Post": Cell(legion.post, role="done" if legion.post == "Ready" else None),
        "Knowledge": Cell(legion.knowledge.state),
        "Folder": Cell(folder_label),
    }
    channels = []
    for channel in report.channels:
        issue = _row_issue(report.issues, channel.id, IssueCode.CHANNEL_CONNECTION, "Channels")
        channels.append(StatusRow(channel.id, [Cell(channel.name, role="channel"), Cell(channel.kind), Cell(channel.state, role="danger" if issue else None)], issue))
    containers = []
    if report.containers:
        issue = next((issue for issue in report.issues if issue.code == IssueCode.CONTAINER_ENGINE_UNAVAILABLE), None)
        state = Cell(report.containers.state.capitalize(), role="danger" if issue else "done")
        containers.append(StatusRow("Engine", [Cell("Engine"), state], issue))
    attached = [row.issue for row in [*accounts, *channels, *containers, *workers] if row.issue]
    findings = [issue for issue in report.issues if issue not in attached]
    system_rows = [StatusRow(_system_row_id(issue), [Cell(issue.item), _problem_state(issue)], issue) for issue in findings]
    system_rows.extend(StatusRow(name, [Cell(name), value]) for name, value in facts.items() if not any(issue.item == name for issue in findings))
    blocked = any(issue.code == IssueCode.SETTINGS_INVALID or (issue.code == IssueCode.CHECK_FAILED and issue.item == "Settings") for issue in report.issues)
    hidden = "Not shown until the settings are fixed."
    return [
        StatusGroup("Legion", system_rows),
        StatusGroup("Accounts", sorted(accounts, key=_problem_row), ["Account", "Runs on", "Plugin", "State"], hidden if blocked else "No accounts yet."),
        *([StatusGroup("Channels", channels, ["Channel", "Kind", "State"])] if channels else []),
        *([StatusGroup("Containers", containers, ["Container", "State"])] if containers else []),
        StatusGroup("Workers", sorted(workers, key=_problem_row), ["Worker", "System", "Legion", "State"], hidden if blocked else "No workers yet."),
    ]


def _system_row_id(issue: Issue) -> str:
    # These checks can report several findings under the same name.
    if issue.code in (IssueCode.SETTINGS_INVALID, IssueCode.GUARDIAN_INVALID, IssueCode.KNOWLEDGE_UNAVAILABLE):
        return f"{issue.item}:{issue.message}"
    return issue.item


def _text_cells(row: StatusRow) -> list[Cell]:
    if row.issue is None:
        return [replace(cell, word_limit=False) for cell in row.cells]
    issue = row.issue
    label, *cells = row.cells
    if issue.code in (IssueCode.CHANNEL_CONNECTION, IssueCode.CONTAINER_ENGINE_UNAVAILABLE):
        return [replace(label, below=[Cell(issue.message, role="hint")]), *cells]
    if len(cells) == 1:
        cells = [Cell(issue.message, role="danger")]
    detail = issue.fix.command if issue.fix else issue.message if len(cells) > 1 else None
    return [replace(label, below=[Cell(detail, role="hint")]) if detail else label, *cells]


def status_view(report: StatusReport, *, legion: str) -> View:
    pieces: list[Piece] = [Section(status_title(report))]
    for group in status_groups(report):
        pieces.append(Section(group.title))
        rows = []
        details = []
        for row in group.rows:
            if row.issue and row.issue.code == IssueCode.SETTINGS_INVALID and "\n" in row.issue.message:
                details.append(Lines(row.issue.message.splitlines(), wrap=False))
            else:
                rows.append(_text_cells(row))
        if rows or not details:
            pieces.append(ListPiece(group.columns, rows, group.empty))
        pieces.extend(details)
    if report.proofs:
        pieces.extend([Section("Tests"), Lines([proof_line(proof) for proof in report.proofs])])
    if report.show_setup:
        pieces.extend(_setup(report, legion))
    return View(pieces)


def _setup(report: StatusReport, legion: str) -> list[Piece]:
    eligible = [account for account in report.accounts if account.can_lead]
    if not eligible:
        tools = [tool for tool in load_tools() if tool.can_lead("local")]
        guidance = account_setup_guidance(tools, legion=legion, adding_local=bool(report.accounts))
        pieces: list[Piece] = [Section(guidance.heading), Lines([guidance.intro])]
        if guidance.tools:
            pieces.extend([Section("Tools you can use"), ListPiece(["Tool", "Name", "Availability"], [[Cell(value) for value in row.cells()] for row in guidance.tools])])
        return [*pieces, Lines(guidance.instructions)]
    lines = []
    if not any(account.login_file_present for account in eligible):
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
