from collections.abc import Callable
from datetime import UTC, datetime
from textwrap import wrap

from legion.core._settings_io import load_or_empty
from legion.reports._inbox import InboxReport
from legion.reports._inbox_view import (
    address,
    count_text,
    guardian_names,
    reason,
    subject,
)
from legion.reports._limits import LimitsReport
from legion.reports._limits_view import browser_limits
from legion.reports._status import StatusReport
from legion.reports._status_view import status_groups
from legion.services.post.channels import ReportAction
from legion.services.post.letters import InboxListing
from legion.services.stores import Stores

PHONE_WIDTH = 34


def heading(text: str) -> str:
    return "\n".join(f"**{line}**" for line in wrap(text, width=PHONE_WIDTH - 4))


def point(text: str) -> str:
    text = text.replace("](", "] (")  # A link must show its address.
    if "://" in text:
        return f"- {text}"
    return "\n".join(wrap(text, width=PHONE_WIDTH, initial_indent="- ", subsequent_indent="  "))


class MenuAnswers:
    # Short Markdown reports for a channel.

    def __init__(self, stores: Stores, letters: Callable[[], InboxListing]) -> None:
        self.stores = stores
        self.letters = letters

    def text(self, action: ReportAction) -> str:
        if action == "status":
            return self.status()
        if action == "limits":
            return self.limits()
        if action == "dashboard":
            address = load_or_empty(self.stores.home, references=False).dashboard_address
            if address:
                return f"Open the dashboard:\n{address}/dashboard"
            return "Set the address first: Legion, Options, Service, Address for other devices."
        return self.inbox()

    def status(self) -> str:
        report = StatusReport(self.stores).read().data
        state = {"running": "is running", "stopped": "is stopped"}.get(report.legion.service.state, "status")
        lines = [f"**Legion {state}**"]
        groups = status_groups(report)
        problems = [point(f"{row.cells[0].text or row.id} · {row.cells[-1].text}") for group in groups for row in group.rows if row.issue]
        if problems:
            lines.extend(["", "**Problems**", *problems])
        for group in groups:
            rows = [
                point(f"{row.cells[0].text or row.id} · {row.cells[-1].text}")
                for row in group.rows
                if row.issue is None and row.id not in {"Service", "Folder"} and row.cells[-1].text.lower() not in {"", "unknown", "off", "disabled", "not asked"}
            ]
            if rows:
                lines.extend(["", f"**{group.title}**", *rows])
        return "\n".join(lines)

    def limits(self) -> str:
        data = LimitsReport(self.stores.home).read().data
        if not data:
            return "**No accounts yet**"
        accounts = browser_limits(data, datetime.now(UTC))
        lines = ["**Account limits**"]
        for account in sorted(accounts, key=lambda row: not (row.blocked or row.reason or any(window.role in {"empty", "low"} for window in row.windows))):
            lines.extend(["", heading(account.name)])
            if account.blocked:
                lines.append(point(account.blocked.out + account.blocked.until.rstrip(" ·")))
            if detail := account.reason or account.status:
                lines.append(point(detail.partition(";")[0]))  # A command to type can follow.
            if account.mates:
                lines.append(point(f"Shared with {', '.join(account.mates)}"))
            for window in [*account.windows, *([account.paid] if account.paid else [])]:
                if window.text.strip().lower() in {"", "-", "unknown"}:
                    continue
                reset = f" · {window.reset}" if window.reset else ""
                lines.append(point(f"{window.label} · {window.text}{reset}"))
        return "\n".join(lines)

    def inbox(self) -> str:
        data = InboxReport(self.letters, self.stores.guardians).read().data
        headline = count_text(data.total) if data.total else "No letters need you"
        lines = [f"**{headline}**"]
        names = guardian_names(self.stores.guardians)
        if data.letters:
            lines.extend(["", "**Needs you**"])
        for row in data.letters:
            target = address(row.destination, names)
            destination = " · ".join(cell.text for cell in target.parts if cell.text != " · ") or target.text
            lines.append(point(f"{subject(row)} → {destination}"))
            if detail := reason(row, names):
                lines.append(point(detail))
        if left := data.total - len(data.letters):
            lines.append(point(f"{left} more need you"))
        if data.other_count:
            lines.append(point(f"{data.other_count} waiting or in work"))
        return "\n".join(lines)
