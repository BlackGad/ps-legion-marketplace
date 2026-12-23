from contextlib import suppress
from datetime import UTC, datetime, timedelta
from types import ModuleType

from legion.console import (
    Cell,
    CellRole,
    Lines,
    ListPiece,
    Section,
    Table,
    View,
)
from legion.console import _style
from legion.core._output import NO_ACCOUNTS
from legion.core._plugin import packaged_skills
from legion.core._skill_limits import load_limits
from legion.services.limits import AccountLimits
from legion.services.limits._models import LimitRow, LimitSnapshot

_HEADERS = ["Account", "5 hours", "Week", "Month", "Paid"]
_LOW = 25


def _reset(label: str, at: datetime, now: datetime, *, role: CellRole | None = None, group_message: bool = False) -> Cell:
    minutes = max(0, (at - now).total_seconds() / 60)
    count = round(minutes)
    unit = "min"
    if minutes >= 2880:
        count = round(minutes / 1440)
        unit = "day"
    elif minutes >= 120:
        count = round(minutes / 60)
        unit = "hr"
    away = f"[in {count} {unit}{'' if count == 1 else 's'}]"
    local = at.astimezone()
    date = f"{local.day} {local:%b} " if local.date() != now.astimezone().date() else ""
    return Cell(f"{label}{date}{local:%H:%M} {away}", short=f"{label}{away}", role=role, group_message=group_message)


def _low(left: str) -> bool:
    return left.endswith("%") and int(left[:-1]) < _LOW


def _window(row: LimitRow | None, now: datetime) -> Cell:
    if row is None:
        return Cell(_style.MISSING)
    if not row.left.endswith("%"):
        label = row.status if row.status == "unlimited" else row.left
        if label == "unknown" and row.reset_at is not None:
            return _reset(f"{label} ", row.reset_at, now)
        return Cell(label)
    low = _low(row.left)
    mark = _style.LOW_MARK if low else "  "
    label = f"{row.left:>4} {mark} "
    role = "empty" if row.left == "0%" else "low" if low else None
    if row.reset_at is None:
        return Cell(f"{label}not started", role=role)
    return _reset(label, row.reset_at, now, role=role)


def _paid(row: LimitRow | None) -> Cell:
    if row is None:
        return Cell(_style.MISSING)
    if row.left.endswith("%"):
        low = _low(row.left)
        role = "empty" if row.left == "0%" else "low" if low else None
        return Cell(f"{row.left:>4}" + (f" {_style.LOW_MARK}" if low else ""), role=role)
    if row.left_amount is not None:
        return Cell(f"{row.left_amount} {row.unit or ''}".rstrip())
    return Cell({"paid usage off": "off", "-": row.left}.get(row.status, row.status))


def _windows(report: AccountLimits, display: ModuleType, now: datetime) -> list[Cell]:
    windows: dict[str, LimitRow] = {}
    scopes = display.WINDOW_SCOPES
    for row in report.rows:
        if row.limit_id is None or (row.limit_id in scopes and (scopes[row.limit_id] is None or row.window in scopes[row.limit_id])):
            windows.setdefault(row.window, row)
    return [_window(next((windows[name] for name in names if name in windows), None), now) for names in display.TABLE_WINDOWS]


def _block(accounts: dict[str, AccountLimits], now: datetime, session: str) -> list[list[Cell]]:
    first = next(iter(accounts.values()))
    report = next((item for item in accounts.values() if item.state == "current"), first)
    display = load_limits(report.tool, "ICON", "TABLE_WINDOWS", "WINDOW_SCOPES")
    label = f"{display.ICON} {report.account}" + (f" {_style.CURRENT_SESSION}" if report.account == session else "")
    running = sum(item.running for item in accounts.values())
    if running > 0:
        label += f" {_style.ACTIVE}{running}"
    if report.state == "unknown":
        cells = [Cell("unknown", group_message=True), Cell(""), Cell(""), Cell("")]
    elif report.state == "unlimited":
        cells = [Cell(report.rows[0].status, group_message=True), Cell(""), Cell(""), Cell(_style.MISSING)]
    else:
        paid = _paid(next((row for row in report.rows if row.window == "paid"), None))
        cells = [*_windows(report, display, now), paid]
    rows = [[Cell(label, role="account"), *cells]]
    for mate in report.pool or []:
        if mate != report.account:
            rows.append([Cell(f"   {_style.POOL_MEMBER} {mate}" + (f" {_style.CURRENT_SESSION}" if mate == session else ""), role="account"), *([Cell("")] * 4)])
    if report.reset_at is not None:
        rows.append([Cell(""), _reset("out until ", report.reset_at, now, role="empty", group_message=True), Cell(""), Cell(""), Cell("")])
    return rows


def limits_view(reports: list[AccountLimits], *, session: str = "", now: datetime | None = None) -> View:
    if now is None:
        now = datetime.now(UTC)
    tools = {tool: index for index, tool in enumerate(packaged_skills())}
    pools: dict[str, dict[str, AccountLimits]] = {}
    for report in sorted(reports, key=lambda item: tools.get(item.tool, len(tools))):
        pool = report.pool[0] if report.pool else report.account
        pools.setdefault(pool, {}).setdefault(report.account, report)
    blocks = [_block(accounts, now, session) for accounts in pools.values()]
    marked = session and any(session in (report.pool or [report.account]) for report in reports)
    legend = f"Read at {now.astimezone():%H:%M}{_style.SEPARATOR}left, reset time [in how long]"
    if marked:
        legend += f"{_style.SEPARATOR}{_style.CURRENT_SESSION} this session"
    pieces: list[Table | Lines] = [Table(_HEADERS, blocks)]
    if any(cell.text.partition(" ")[0] == "unknown" for block in blocks for row in block for cell in row[1:]):
        pieces.append(Lines(["See legion limits --details for why."]))
    return View(pieces, note=f"{legend}{_style.SEPARATOR}{_style.LOW_MARK} below {_LOW}%")


_DETAIL_HEADERS = ["Account", "Tool", "Running", "Plan", "Window", "Left", "Resets at", "Status"]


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
        status = reading.reason if status == "-" else f"{status}{_style.SEPARATOR}{reading.reason}"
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
        prefix = [item.account, item.tool, str(item.running)]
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
            rows[-1][-1] = note if status == "-" else f"{status}{_style.SEPARATOR}{note}"
    cells = [[Cell(row[0], role="account"), *(Cell(value) for value in row[1:])] for row in rows]
    pieces = [Section("Limits"), ListPiece(_DETAIL_HEADERS, cells, NO_ACCOUNTS)] if cells else [Lines([], empty=NO_ACCOUNTS)]
    return View(pieces)
