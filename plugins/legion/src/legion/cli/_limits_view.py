from datetime import UTC, datetime
from types import ModuleType

from legion.console import (
    Cell,
    CellRole,
    Table,
    View,
)
from legion.core._skill_limits import load_limits
from legion.services.limits import AccountLimits
from legion.services.limits._models import LimitRow

_HEADERS = ["Account", "5 hours", "Week", "Month", "Paid"]
_PROVIDER_ORDER = {"claude": 0, "codex": 1, "copilot": 2}
_LOW = 25
_MISSING = "–"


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
        return Cell(_MISSING)
    if not row.left.endswith("%"):
        label = row.status if row.status == "unlimited" else row.left
        if label == "unknown" and row.reset_at is not None:
            return _reset(f"{label} ", row.reset_at, now)
        return Cell(label)
    low = _low(row.left)
    mark = "❗" if low else "  "
    label = f"{row.left:>4} {mark} "
    role = "empty" if row.left == "0%" else "low" if low else None
    if row.reset_at is None:
        return Cell(f"{label}not started", role=role)
    return _reset(label, row.reset_at, now, role=role)


def _paid(row: LimitRow | None) -> Cell:
    if row is None:
        return Cell(_MISSING)
    if row.left.endswith("%"):
        low = _low(row.left)
        role = "empty" if row.left == "0%" else "low" if low else None
        return Cell(f"{row.left:>4}" + (" ❗" if low else ""), role=role)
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


def _unknown_cells(report: AccountLimits) -> list[Cell]:
    reason = report.display_reason or next(("deployment headroom unknown" for row in report.rows if row.status.startswith("pay per use")), "no limit readout")
    return [Cell("unknown", group_message=True), Cell(reason, group_message=True), Cell("")]


def _block(accounts: dict[str, AccountLimits], now: datetime, session: str) -> list[list[Cell]]:
    first = next(iter(accounts.values()))
    report = next((item for item in accounts.values() if item.state == "current"), first)
    display = load_limits(report.tool, "ICON", "TABLE_WINDOWS", "WINDOW_SCOPES")
    label = f"{display.ICON} {report.account}" + (" ◀" if report.account == session else "")
    running = sum(item.running for item in accounts.values())
    if running > 0:
        label += f" ▶{running}"
    paid = _paid(next((row for row in report.rows if row.window == "paid"), None))
    if report.state == "unknown":
        cells = _unknown_cells(report)
    elif report.state == "unlimited":
        cells = [Cell(report.rows[0].status, group_message=True), Cell(""), Cell("")]
    else:
        cells = _windows(report, display, now)
    rows = [[Cell(label, role="account"), *cells, paid]]
    for mate in report.pool or []:
        if mate != report.account:
            mate_report = accounts.get(mate)
            mate_cells = _unknown_cells(mate_report) if mate_report is not None and mate_report.state == "unknown" else [Cell("")] * 3
            rows.append([Cell(f"   ↳ {mate}" + (" ◀" if mate == session else ""), role="account"), *mate_cells, Cell("")])
    if report.reset_at is not None:
        rows.append([Cell(""), _reset("out until ", report.reset_at, now, role="empty", group_message=True), Cell(""), Cell(""), Cell("")])
    return rows


def limits_view(reports: list[AccountLimits], *, session: str = "", now: datetime | None = None) -> View:
    if now is None:
        now = datetime.now(UTC)
    pools: dict[str, dict[str, AccountLimits]] = {}
    for report in sorted(reports, key=lambda item: _PROVIDER_ORDER.get(item.tool, len(_PROVIDER_ORDER))):
        pool = report.pool[0] if report.pool else report.account
        pools.setdefault(pool, {}).setdefault(report.account, report)
    blocks = [_block(accounts, now, session) for accounts in pools.values()]
    marked = session and any(session in (report.pool or [report.account]) for report in reports)
    legend = f"Read at {now.astimezone():%H:%M} · left, reset time [in how long]"
    if marked:
        legend += " · ◀ this session"
    return View([Table(_HEADERS, blocks)], note=f"{legend} · ❗ below {_LOW}%")
