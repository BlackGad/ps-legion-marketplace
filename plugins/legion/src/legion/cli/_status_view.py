from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path

from legion.cli._name_cells import account_cell, account_tools
from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Piece,
    Section,
    View,
)
from legion.services.installation._tool_install import load_tools
from legion.services.lifecycle._lifecycle import account_setup_guidance
from legion.services.status._models import Issue, IssueCode, StatusReport


@dataclass(frozen=True)
class StatusRow:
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
    if issue.fix is None:
        return "Check again"
    return {
        IssueCode.ACCOUNT_SIGNED_OUT: "Sign in",
        IssueCode.WORKER_NEEDS_DEPLOY: "Update",
        IssueCode.SERVICE_STOPPED: "Repair",
    }.get(issue.code, "Repair" if issue.fix.command else "Show details")


def _problem_row(row: StatusRow) -> bool:
    return row.issue is None


def _row_issue(issues: list[Issue], item: str, code: IssueCode, failed: str) -> Issue | None:
    return next((issue for issue in issues if (issue.item == item and issue.code == code) or (issue.item == failed and issue.code == IssueCode.CHECK_FAILED)), None)


def status_groups(report: StatusReport) -> list[StatusGroup]:
    tools = account_tools(account.tool for account in report.accounts)
    accounts = []
    for account in report.accounts:
        issue = _row_issue(report.issues, account.id, IssueCode.ACCOUNT_SIGNED_OUT, f"Account {account.id}")
        state = {True: "Ready", False: "Signed out", None: "Unknown"}[account.login_file_present]
        accounts.append(
            StatusRow(
                [
                    account_cell(account.id, account.tool, tools.get(account.tool)),
                    Cell({"local": "this computer", "container": "container", "ssh": account.worker or "SSH"}[account.placement]),
                    Cell(account.legion_version or "Unknown"),
                    Cell(state),
                ],
                issue,
            )
        )
    workers = []
    for worker in report.workers:
        issue = _row_issue(report.issues, worker.id, IssueCode.WORKER_NEEDS_DEPLOY, f"Worker {worker.id}")
        system = {"linux": "Linux", "macos": "macOS", "windows": "Windows"}.get(worker.system or "", "Unknown")
        state = "Older setup" if issue and issue.code == IssueCode.WORKER_NEEDS_DEPLOY else "Ready" if worker.system else "Unknown"
        workers.append(StatusRow([Cell(worker.id), Cell(system), Cell(worker.legion_version or "Unknown"), Cell(state)], issue))
    legion = report.legion
    service = legion.service.state.title()
    if legion.service.started_at is not None:
        service += f"  since {legion.service.started_at.astimezone():%Y-%m-%d %H:%M}"
    facts = {
        "Version": legion.version or "Unknown",
        "Service": service,
        "Post": legion.post,
        "Knowledge": legion.knowledge.state,
        "Folder": f"~/{Path(legion.folder).name}",
    }
    attached = [row.issue for row in [*accounts, *workers] if row.issue]
    findings = [issue for issue in report.issues if issue not in attached]
    system_rows = [StatusRow([Cell(issue.item), Cell(issue.message, role="danger")], issue) for issue in findings]
    system_rows.extend(StatusRow([Cell(name), Cell(value)]) for name, value in facts.items() if not any(issue.item == name for issue in findings))
    return [
        StatusGroup("Legion", system_rows),
        StatusGroup("Accounts", sorted(accounts, key=_problem_row), ["Account", "Runs on", "Plugin", "State"], "No accounts yet."),
        StatusGroup("Workers", sorted(workers, key=_problem_row), ["Worker", "System", "Legion", "State"], "No workers yet."),
    ]


def _text_cells(row: StatusRow, *, command: str) -> list[Cell]:
    if row.issue is None:
        return row.cells
    issue = row.issue
    detail = ""
    if issue.fix and issue.fix.command:
        detail = command + issue.fix.command.removeprefix("legion")
    elif issue.code == IssueCode.CHECK_FAILED and len(row.cells) > 2:
        detail = issue.message
    if not detail:
        return row.cells
    label, *cells = row.cells
    return [replace(label, below=[Cell(detail, role="hint")]), *cells]


def status_view(report: StatusReport, *, legion: str) -> View:
    pieces: list[Piece] = [Section(status_title(report))]
    for group in status_groups(report):
        columns = group.columns or ["Item", "State"]
        pieces.extend([Section(group.title), ListPiece(columns, list(map(partial(_text_cells, command=legion), group.rows)), group.empty)])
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
            pieces.extend([Section("Tools you can use"), ListPiece(["Tool", "Name", "Availability"], [[Cell(value) for value in row] for row in guidance.tools])])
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
