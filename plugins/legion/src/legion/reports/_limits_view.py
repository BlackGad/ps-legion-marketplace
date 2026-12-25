from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from math import ceil
from types import ModuleType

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
from legion.console._style import SEPARATOR
from legion.core._skill_limits import load_limits
from legion.core._settings_models import ToolDescriptor
from legion.services.limits import AccountLimits
from legion.services.limits._models import LimitRow, LimitSnapshot

_HEADERS = ["Account", "5 hours", "Week", "Month", "Paid"]
_LOW = 25


def _reset(at: datetime, now: datetime, *, clock_only: bool = False, blocked: bool = False) -> Cell:
    seconds = max(0, (at - now).total_seconds())
    if seconds < 3600:
        count, unit = ceil(seconds / 60), "min"
    elif seconds < 86400:
        count = ceil(seconds / 3600)
        unit = "hr" if count == 1 else "hrs"
    else:
        count = ceil(seconds / 86400)
        unit = "day" if count == 1 else "days"
    local = at.astimezone()
    when = f"{local:%H:%M}"
    if not clock_only:
        when = f"{local:%a} {local.day} {local:%b}" if seconds > 7 * 86400 else f"{local:%a} {when}"
    countdown = Cell(f"in {count:>2} {unit:<4}")
    if blocked:
        return Cell(
            parts=[Cell("out", role="empty"), Cell(f" until {when}{SEPARATOR.rstrip()}", role="muted", hide_when_tight=True), Cell(" "), countdown],
            group_message=True,
        )
    return Cell(parts=[countdown, Cell(f" {when}", role="muted", hide_when_tight=True)])


def _percentage(left: str, *, bar: bool = False, below: list[Cell] | None = None) -> Cell:
    value = int(left[:-1])
    low = value < _LOW
    role: CellRole = "empty" if value == 0 else "low" if low else "done"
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
    if low:
        parts.append(Cell(" ", role="danger"))
        parts.append(Cell(mark="low", role="danger"))
    return Cell(parts=parts, below=below or [])


def _window(row: LimitRow | None, now: datetime, *, clock_only: bool) -> Cell:
    if row is None:
        return Cell(mark="missing", role="muted")
    resets = [_reset(row.reset_at, now, clock_only=clock_only)] if row.reset_at is not None else []
    if row.left.endswith("%"):
        return _percentage(row.left, bar=True, below=resets or [Cell("not started", role="muted")])
    label = row.status if row.status == "unlimited" else row.left
    return Cell(label, below=resets if label == "unknown" else [])


def _paid(row: LimitRow | None) -> Cell:
    if row is None:
        return Cell(mark="missing", role="muted")
    if row.left.endswith("%"):
        return _percentage(row.left)
    if row.left_amount is not None:
        return Cell(f"{row.left_amount} {row.unit or ''}".rstrip())
    label = {"paid usage off": "off", "-": row.left}.get(row.status, row.status)
    return Cell(label, role="muted" if label in ("off", "no credits") else None)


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
        left = [int(row.left.removesuffix("%")) for row in rows if row is not None and row.left.endswith("%")]
        if left:
            return Cell(parts=[_percentage(f"{min(left)}%"), Cell(" left", role="muted")])
    return Cell("not known", role="muted")


def _block(accounts: dict[str, AccountLimits], now: datetime, session: str, tools: dict[str, ToolDescriptor | None]) -> list[list[Cell]]:
    first = next(iter(accounts.values()))
    report = next((item for item in accounts.values() if item.state == "current"), first)
    empty = Cell()
    if report.state == "unknown":
        cells = [Cell("unknown", group_message=True), empty, empty, empty]
    elif report.state == "unlimited":
        cells = [Cell(report.rows[0].status, group_message=True), empty, empty, Cell(mark="missing", role="muted")]
    else:
        display = load_limits(report.tool, "TABLE_WINDOWS", "WINDOW_SCOPES")
        paid = _paid(next((row for row in report.rows if row.window == "paid"), None))
        cells = [_window(row, now, clock_only=index == 0) for index, row in enumerate(_table_windows(report, display))]
        cells.append(paid)
    descriptor = tools.get(report.tool)
    account = account_cell(report.account, report.tool, descriptor, current=report.account == session)
    mates = [account_cell(mate, report.tool, descriptor, current=mate == session, mate=True) for mate in report.pool or [] if mate != report.account]
    rows = [[replace(account, below=mates), *cells]]
    if report.reset_at is not None:
        rows.append([empty, _reset(report.reset_at, now, blocked=True), empty, empty, empty])
    return rows


def limits_view(reports: list[AccountLimits], *, session: str = "", now: datetime | None = None, chat: bool = False) -> View:
    if now is None:
        now = datetime.now(UTC)
    pools: dict[str, dict[str, AccountLimits]] = {}
    for report in reports:
        pool = report.pool[0] if report.pool else report.account
        pools.setdefault(pool, {}).setdefault(report.account, report)
    tools = account_tools(report.tool for report in reports)
    blocks = [_block(accounts, now, session, tools) for accounts in pools.values()]
    legend = [Cell(f"Read at {now.astimezone():%H:%M}{SEPARATOR}left, and when it resets", role="muted")]
    if session and any(session in (report.pool or [report.account]) for report in reports):
        legend.extend([Cell(SEPARATOR), Cell(" this session", mark="current", role="muted")])
    legend.extend([Cell(SEPARATOR), Cell(mark="low", role="danger"), Cell(f" below {_LOW}%", role="muted")])
    pieces: list[Table | Lines] = [Table(_HEADERS, blocks)]
    if not chat and any(cell.text == "unknown" for block in blocks for row in block for cell in row[1:]):
        pieces.append(Lines(["See legion limits --details for why."]))
    return View(pieces, note=Cell(parts=legend))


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
