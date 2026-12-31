from base64 import b64encode
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from math import ceil
from types import ModuleType
from typing import Literal
from xml.etree import ElementTree

from pydantic import BaseModel
from rich.cells import cell_len

from legion.reports._name_cells import account_cell, account_tools
from legion.console import (
    Cell,
    CellRole,
    Lines,
    ListPiece,
    Section,
    Table,
    View,
)
from legion.console._box import Box
from legion.console._box_grid import BoxGrid
from legion.console._box_row import BoxRow
from legion.console._style import SEPARATOR
from legion.core._plugin import PackagedToolsError, tool_file
from legion.core._skill_limits import load_limits
from legion.core._settings_models import ToolDescriptor
from legion.services.limits import AccountKind, AccountLimits
from legion.services.limits._models import LimitRow, LimitSnapshot

_HEADERS = ["Subscription", "5 hours", "Week", "Month", "Paid"]
_LOW = 25
_NOT_STARTED = "not started"
RESET_COUNTDOWN = "in {count} {unit}"


@dataclass(frozen=True)
class ResetUnit:
    seconds: int
    one: str
    many: str


RESET_UNITS = (ResetUnit(86400, "day", "days"), ResetUnit(3600, "hr", "hrs"), ResetUnit(60, "min", "min"))


class BlockedReset(BaseModel):
    reset_at: datetime
    out: str = "out"
    role: CellRole = "empty"
    until: str


def _reset_clock(at: datetime, now: datetime, *, clock_only: bool) -> str:
    local = at.astimezone()
    when = f"{local:%H:%M}"
    if not clock_only:
        when = f"{local:%a} {local.day} {local:%b}" if at - now > timedelta(days=7) else f"{local:%a} {when}"
    return when


def _blocked_reset(at: datetime, now: datetime) -> BlockedReset:
    when = _reset_clock(at, now, clock_only=False)
    return BlockedReset(reset_at=at, until=f" until {when}{SEPARATOR.rstrip()}")


def _reset(at: datetime, now: datetime, *, clock_only: bool = False, blocked: bool = False, dashboard: bool = False) -> Cell:
    seconds = max(0, (at - now).total_seconds())
    unit = next((unit for unit in RESET_UNITS if seconds >= unit.seconds), RESET_UNITS[-1])
    count = ceil(seconds / unit.seconds)
    word = unit.one if count == 1 else unit.many
    countdown = Cell(RESET_COUNTDOWN.format(count=f"{count:>2}", unit=f"{word:<4}"))
    if blocked:
        reset = _blocked_reset(at, now)
        return Cell(
            parts=[Cell(reset.out, role=reset.role), Cell(reset.until, role="muted", hide_when_tight=True), Cell(" "), countdown],
            group_message=True,
        )
    when = _reset_clock(at, now, clock_only=clock_only)
    if dashboard:
        return Cell(RESET_COUNTDOWN.format(count=count, unit=word) + SEPARATOR + when, role="muted")
    return Cell(parts=[countdown, Cell(f" {when}", role="muted", hide_when_tight=True)])


def _percent_role(value: int) -> Literal["empty", "low", "done"]:
    return "empty" if value == 0 else "low" if value < _LOW else "done"


def _percentage(left: str, *, bar: bool = False, below: list[Cell] | None = None) -> Cell:
    value = int(left[:-1])
    role = _percent_role(value)
    parts = []
    if bar:
        filled = (value + 5) // 10
        parts.extend(
            [
                Cell(mark="filled", repeat=filled, role=role, hide_without_bar=True),
                Cell(mark="unfilled", repeat=10 - filled, role="line", hide_without_bar=True),
                Cell(" ", hide_without_bar=True),
            ]
        )
    parts.append(Cell(f"{left:>4}" if bar else left, role=role))
    if role != "done":
        parts.append(Cell(" "))
        parts.append(Cell(mark="low", role=role))
    return Cell(parts=parts, below=below or [])


def _window(row: LimitRow | None, now: datetime, *, clock_only: bool) -> Cell:
    if row is None:
        return Cell(mark="missing", role="muted")
    resets = [_reset(row.reset_at, now, clock_only=clock_only)] if row.reset_at is not None else []
    if row.left.endswith("%"):
        return _percentage(row.left, bar=True, below=resets or [Cell(_NOT_STARTED, role="muted")])
    label = _window_label(row)
    return Cell(label, below=resets if label == "unknown" else [])


def _window_label(row: LimitRow) -> str:
    return row.status if row.status == "unlimited" else row.left


def _paid_amount(row: LimitRow) -> str | None:
    return f"{row.left_amount} {row.unit or ''}".rstrip() if row.left_amount is not None else None


def _paid_row(report: AccountLimits) -> LimitRow | None:
    return next((row for row in report.rows if row.window == "paid"), None)


def _paid(row: LimitRow | None) -> Cell:
    if row is None:
        return Cell(mark="missing", role="muted")
    if row.left.endswith("%"):
        return _percentage(row.left)
    if (amount := _paid_amount(row)) is not None:
        return Cell(amount)
    label = {"paid usage off": "off", "-": row.left}.get(row.status, row.status)
    return Cell(label, role="muted" if label in ("off", "no credits") else None)


def _table_groups(report: AccountLimits) -> dict[str, AccountLimits]:
    groups: dict[str, list[LimitRow]] = {}
    display = load_limits(report.tool) if report.tool and any(row.limit_id for row in report.rows) else None
    if display and getattr(display, "GROUP_BY_LIMIT_ID", False):
        for row in report.rows:
            if row.limit_id and row.limit_id in display.WINDOW_SCOPES:
                groups.setdefault(row.limit_id, []).append(row)
    if len(groups) < 2:
        return {"": report}
    return {name: report.model_copy(update={"rows": rows}) for name, rows in groups.items()}


def _table_windows(report: AccountLimits, display: ModuleType) -> list[LimitRow | None]:
    windows: dict[str, LimitRow] = {}
    scopes = display.WINDOW_SCOPES
    for row in report.rows:
        if row.limit_id is None or (row.limit_id in scopes and (scopes[row.limit_id] is None or row.window in scopes[row.limit_id])):
            windows.setdefault(row.window, row)
    return [next((windows[name] for name in names if name in windows), None) for names in display.TABLE_WINDOWS]


def remaining_capacity_cell(report: AccountLimits) -> Cell:
    if report.state == "current":
        display = load_limits(report.tool, "TABLE_WINDOWS", "WINDOW_SCOPES")
        *shorter, monthly = _table_windows(report, display)
        rows = [monthly] if monthly is not None else shorter
        if getattr(display, "GROUP_BY_LIMIT_ID", False):
            rows = [row for row in report.rows if row.limit_id in display.WINDOW_SCOPES]
            if any(row.left == "unknown" for row in rows):
                return Cell("not known", role="muted")
        left = [int(row.left.removesuffix("%")) for row in rows if row is not None and row.left.endswith("%")]
        if left:
            return Cell(parts=[_percentage(f"{min(left)}%"), Cell(" left", role="muted")])
    return Cell("not known", role="muted")


def _subscription_status(report: AccountLimits) -> str | None:
    if report.state == "unknown":
        return "unknown"
    return report.rows[0].status if report.state == "unlimited" else None


def _mates(report: AccountLimits) -> list[str]:
    return [mate for mate in report.pool or [] if mate != report.account]


class LimitAccount(BaseModel):
    name: str
    kind: AccountKind


_KINDS = {"local": ("⌂", "#C9D4E2", "white"), "container": ("▣", "#D9B26A", "yellow"), "remote": ("↗", "#B79CF2", "magenta")}


def _subscription_accounts(report: AccountLimits) -> list[LimitAccount]:
    accounts = [LimitAccount(name=name, kind=report.kinds.get(name, "local")) for name in dict.fromkeys([report.account, *_mates(report)])]
    return sorted(accounts, key=lambda item: (tuple(_KINDS).index(item.kind), item.name.casefold(), item.name))


def _subscription_title(report: AccountLimits, descriptor: ToolDescriptor | None) -> str:
    name = descriptor.title if descriptor else report.tool
    with suppress(PackagedToolsError):
        display = load_limits(report.tool, "LABEL")
        name = display.LABEL
        level = (report.plan or "").strip().casefold()
        plan = getattr(display, "PLAN_LABELS", {}).get(level)
        if plan is None:
            plan = " ".join(level.replace("_", " ").split()).capitalize()
        if plan:
            return f"{name} {plan}"
    return name


def _tool_heading(title: str, descriptor: ToolDescriptor | None) -> Cell:
    sign = descriptor.icon_text if descriptor else None
    if not sign or not sign.strip() or not sign.isprintable() or cell_len(sign) != 1:
        sign = title[0].upper()
    return Cell(f"{sign} {title}", role="tool", tool_color=descriptor.account_color if descriptor else None, tool_color_16=descriptor.account_color_16 if descriptor else None)


def _account_sign(kind: AccountKind, text: str = "") -> Cell:
    sign, color, color_16 = _KINDS[kind]
    return Cell(text or sign, tool_color=color, tool_color_16=color_16)


def _block(report: AccountLimits, group: str, now: datetime, session: str, tools: dict[str, ToolDescriptor | None]) -> list[list[Cell]]:
    empty = Cell()
    if (status := _subscription_status(report)) is not None:
        paid = Cell(mark="missing", role="muted") if report.state == "unlimited" else empty
        cells = [Cell(status, group_message=True), empty, empty, paid]
    else:
        display = load_limits(report.tool, "TABLE_WINDOWS", "WINDOW_SCOPES")
        cells = [_window(row, now, clock_only=index == 0) for index, row in enumerate(_table_windows(report, display))]
        cells.append(_paid(_paid_row(report)))
    descriptor = tools.get(report.tool)
    title = _subscription_title(report, descriptor)
    heading = _tool_heading(f"{title} · {group}" if group else title, descriptor)
    accounts = []
    for account in _subscription_accounts(report):
        parts = [Cell("  "), Cell(" ", mark="pool_member", role="muted"), _account_sign(account.kind), Cell(f" {account.name} "), _account_sign(account.kind, account.kind)]
        if account.name == session:
            parts.extend([Cell(" "), Cell(mark="current", role="hint")])
        accounts.append(Cell(parts=parts))
    rows = [[replace(heading, below=accounts), *cells]]
    if report.reset_at is not None:
        rows.append([empty, _reset(report.reset_at, now, blocked=True), empty, empty, empty])
    return rows


def limit_subscriptions(reports: list[AccountLimits]) -> list[AccountLimits]:
    pools: dict[tuple[str, bool, str], dict[str, AccountLimits]] = {}
    for report in reports:
        pool = (report.tool, bool(report.pool), min(report.pool) if report.pool else report.account)
        pools.setdefault(pool, {}).setdefault(report.account, report)
    subscriptions = []
    for pool in pools.values():
        reading = next((item for item in pool.values() if item.state == "current"), next(iter(pool.values())))
        plan = reading.plan or next((item.plan for item in pool.values() if item.plan), None)
        subscriptions.append(reading.model_copy(update={"plan": plan}) if plan != reading.plan else reading)
    return subscriptions


def limits_view(reports: list[AccountLimits], *, session: str = "", now: datetime | None = None) -> View:
    if now is None:
        now = datetime.now(UTC)
    tools = account_tools(report.tool for report in reports)
    blocks = [_block(part, group, now, session, tools) for report in limit_subscriptions(reports) for group, part in _table_groups(report).items()]
    legend = [Cell(f"Read at {now.astimezone():%H:%M}{SEPARATOR}left, and when it resets", role="muted")]
    if session and any(session in (report.pool or [report.account]) for report in reports):
        legend.extend([Cell(SEPARATOR), Cell(" this session", mark="current", role="muted")])
    legend.extend([Cell(SEPARATOR), Cell(mark="low", role="danger"), Cell(f" below {_LOW}%", role="muted")])
    pieces: list[Table | Lines] = [Table(_HEADERS, blocks)]
    if any(cell.text == "unknown" for block in blocks for row in block for cell in row[1:]):
        pieces.append(Lines(["See legion limits --details for why."]))
    return View(pieces, note=Cell(parts=legend))


class BrowserLimitLine(BaseModel):
    label: str
    text: str
    percent: int | None = None
    role: CellRole = "muted"
    reset_at: datetime | None = None
    reset: str | None = None
    reset_note: str | None = None


class BrowserSubscription(BaseModel):
    name: str
    tool: str
    heading: str
    icon: str | None
    key: str
    accounts: list[LimitAccount]
    color: str | None
    mates: list[str]
    status: str | None
    reason: str | None
    windows: list[BrowserLimitLine]
    paid: BrowserLimitLine | None
    blocked: BlockedReset | None


class DashboardLimits(BaseModel):
    read_at: datetime | None = None
    subscriptions: list[BrowserSubscription] | None = None
    failed: bool = False


def _browser_reason(report: AccountLimits) -> str | None:
    if report.state != "unknown":
        return None
    if report.reason in (None, "sign-in verification failed") and report.rows and report.rows[0].status not in ("", "-"):
        return report.rows[0].status
    return report.reason or "no limit readout"


def _browser_line(label: str, row: LimitRow, now: datetime, *, clock_only: bool = False, paid: bool = False) -> BrowserLimitLine:
    percent = int(row.left[:-1]) if row.left.endswith("%") else None
    line = BrowserLimitLine(label=label, text=(_paid_amount(row) or row.left) if paid else _window_label(row), percent=percent)
    if percent is not None:
        line.role = _percent_role(percent)
    if not paid and row.reset_at is not None:
        line.reset_at = row.reset_at
        line.reset = _reset_clock(row.reset_at, now, clock_only=clock_only)
    elif not paid and percent is not None:
        line.reset_note = _NOT_STARTED
    return line


def _icon(descriptor: ToolDescriptor | None) -> str | None:
    if descriptor and descriptor.icon:
        with suppress(OSError, ValueError, ElementTree.ParseError):
            with tool_file(descriptor.id, descriptor.icon).open("rb") as file:
                data = file.read(16385)
            svg = data.decode("utf-8")
            if len(data) > 16384 or "\x00" in svg or "<!DOCTYPE" in svg:
                return None
            if ElementTree.fromstring(svg).tag == "{http://www.w3.org/2000/svg}svg":
                return "data:image/svg+xml;base64," + b64encode(data).decode("ascii")
    return None


def browser_limits(reports: list[AccountLimits], now: datetime, *, grouped: bool = False) -> list[BrowserSubscription]:
    tools = account_tools(report.tool for report in reports)
    subscriptions = []
    accounts: dict[tuple[str, str], AccountLimits] = {}
    for report in reports:
        accounts.setdefault((report.tool, report.account), report)
    readings = limit_subscriptions(reports) if grouped else list(accounts.values())
    for report in readings:
        descriptor = tools.get(report.tool)
        status = _subscription_status(report)
        windows = []
        if status is None:
            display = load_limits(report.tool, "TABLE_WINDOWS", "WINDOW_SCOPES")
            for group, part in _table_groups(report).items():
                for index, row in enumerate(_table_windows(part, display)):
                    if row is not None:
                        window = _HEADERS[index + 1]
                        windows.append(_browser_line(f"{window} · {group}" if group else window, row, now, clock_only=index == 0))
        paid = _paid_row(report)
        members = _subscription_accounts(report)
        subscriptions.append(
            BrowserSubscription(
                name=members[0].name if grouped else report.account,
                tool=report.tool,
                heading=_subscription_title(report, descriptor),
                icon=_icon(descriptor) if grouped else None,
                key=f"{report.tool}:pool:{min(report.pool)}" if report.pool else f"{report.tool}:{report.account}",
                accounts=members,
                color=descriptor.account_color if descriptor else None,
                mates=_mates(report),
                status=status,
                reason=_browser_reason(report),
                windows=windows,
                paid=_browser_line(_HEADERS[-1], paid, now, paid=True) if paid and (paid.left.endswith("%") or _paid_amount(paid) is not None) else None,
                blocked=_blocked_reset(report.reset_at, now) if report.reset_at is not None else None,
            )
        )
    return sorted(subscriptions, key=lambda item: (item.tool, item.name.casefold(), item.name))


def dashboard_limits_view(reading: DashboardLimits, now: datetime) -> list[Lines | BoxGrid]:
    subscriptions = reading.subscriptions or []
    if not subscriptions and not reading.failed:
        return []
    heading = "Limits"
    if reading.read_at:
        minutes = max(0, int((now - reading.read_at).total_seconds() // 60))
        heading += f" · read {minutes} min ago" if minutes else " · read just now"
    if reading.failed:
        heading += " · Limits read failed."
    tools = account_tools(item.tool for item in subscriptions)
    boxes = []
    details: list[Cell] = []
    for item in subscriptions:
        title = _tool_heading(item.heading, tools.get(item.tool))
        first, *others = item.accounts
        more = f" and {len(others)} more" if others else ""
        preview = Cell("  ", parts=[_account_sign(first.kind), Cell(f" {first.name}"), Cell(more, role="muted")])
        rows = [BoxRow(title), BoxRow(preview)]
        details.append(title)
        if item.blocked:
            rows.append(BoxRow(_reset(item.blocked.reset_at, now, blocked=True)))
        if item.status:
            notes = [Cell(item.reason, role="muted")] if item.reason else []
            rows.append(BoxRow(Cell(item.status, role="muted"), notes=notes))
        for fact in [*item.windows, *([item.paid] if item.paid else [])]:
            value = _percentage(f"{fact.percent}%", bar=True) if fact.percent is not None else Cell(fact.text)
            note = _reset(fact.reset_at, now, clock_only=fact.label == "5 hours", dashboard=True) if fact.reset_at else Cell(fact.reset_note or "", role="muted")
            notes = [note] if fact.reset_at or fact.reset_note else []
            rows.append(BoxRow(Cell(fact.label, role="muted"), value, notes))
        details.extend(Cell(f"↳ {account.name} · {account.kind}", role="muted") for account in item.accounts)
        for row in rows[2:]:
            details.extend([Cell(parts=[row.label, Cell(" "), row.value]), *row.notes])
        accounts = [BoxRow(Cell("  ", parts=[_account_sign(account.kind), Cell(f" {account.name}")]), _account_sign(account.kind, account.kind)) for account in item.accounts]
        boxes.append(Box(f"limit:{item.key}", Cell(), rows, popup_accounts=accounts))
    label = Cell(heading, role="muted")
    if not boxes:
        return [Lines([label])]
    limits = Box("limits", Cell(), [BoxRow(label)], detail=View([Lines(details)]), framed=False)
    return [BoxGrid([[limits]]), BoxGrid([boxes], box_width=36)]


_DETAIL_HEADERS = ["Account", "Tool", "Plan", "Window", "Left", "Resets at", "Status"]


def _table_reset(reset_at: datetime) -> str:
    utc = reset_at.astimezone(UTC)
    minute = utc.replace(second=0, microsecond=0)
    if utc.second >= 30:
        # The last representable minute cannot round up.
        with suppress(OverflowError):
            minute += timedelta(minutes=1)
    return minute.replace(tzinfo=None).isoformat(sep=" ", timespec="minutes") + " UTC"


def _row_display(reading: LimitSnapshot, row: LimitRow) -> list[str]:
    resets = _table_reset(row.reset_at) if row.reset_at is not None else row.resets
    if reading.worker_deploy_message:
        return [row.left, resets, reading.worker_deploy_message]
    status = row.status
    if reading.reset_at is not None and row.window != "paid":
        status = f"out until {_table_reset(reading.reset_at)}"
    if reading.reason:
        status = reading.reason if status == "-" else f"{status}{SEPARATOR}{reading.reason}"
    return [row.left, resets, status]


def _same_windows(first: AccountLimits, second: AccountLimits) -> bool:
    if len(first.rows) != len(second.rows):
        return False
    # Compare resets at table precision and preserve differences in the other quota fields.
    return all(
        row.model_copy(update={"reset_at": None}) == other.model_copy(update={"reset_at": None}) and _row_display(first, row) == _row_display(second, other)
        for row, other in zip(first.rows, second.rows, strict=True)
    )


def limits_details_view(reports: list[AccountLimits]) -> View:
    rows = []
    shown: dict[str, AccountLimits] = {}
    selected = {item.account for item in reports}
    plan_rows: dict[str, int] = {}
    for index, item in enumerate(reports):
        pool_id = item.pool[0] if item.pool else item.account
        first = plan_rows.setdefault(pool_id, index)
        if item.state == "current" and reports[first].state != "current":
            plan_rows[pool_id] = index
    show_plan = set(plan_rows.values())
    for index, item in enumerate(reports):
        prefix = [item.account, item.tool]
        pool = item.pool or []
        if item.state == "current" and item.reason is None:
            earlier = next((name for name, prior in shown.items() if name != item.account and name in pool and _same_windows(prior, item)), None)
            if earlier is not None:
                rows.append([*prefix, "-", "-", "-", "-", f"same pool as {earlier}"])
                continue
            shown[item.account] = item
        outside = [name for name in pool if name not in selected]
        first_row = len(rows)
        plan = (item.plan or "-") if index in show_plan else "-"
        for row in item.rows or [LimitRow()]:
            window = f"{row.limit_id}/{row.window}" if row.limit_id else row.window
            rows.append([*prefix, plan, window, *_row_display(item, row)])
            plan = "-"
        if outside and len(rows) > first_row:
            note = f"pool: {', '.join(outside)}"
            status = rows[-1][-1]
            rows[-1][-1] = note if status == "-" else f"{status}{SEPARATOR}{note}"
    tools = account_tools(item.tool for item in reports)
    cells = [[account_cell(row[0], row[1], tools.get(row[1]), tool_in_columns=True), *(Cell(value) for value in row[1:])] for row in rows]
    return View([Section("Limits"), ListPiece(_DETAIL_HEADERS, cells)])
