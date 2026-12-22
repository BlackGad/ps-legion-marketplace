from datetime import UTC, datetime
from types import ModuleType
from typing import TYPE_CHECKING
from unicodedata import category, east_asian_width

from legion.core._skill_limits import load_limits
from legion.services.limits._models import LimitRow

if TYPE_CHECKING:
    from legion.services.limits import AccountLimits


_HEADERS = ["Account", "5 hours", "Week", "Month", "Paid"]
_PROVIDER_ORDER = {"claude": 0, "codex": 1, "copilot": 2}
_LOW = 25
_MISSING = "–"


def _width(text: str) -> int:
    return sum(2 if east_asian_width(char) in "WF" else 1 for char in text if category(char) not in {"Mn", "Me", "Cf"})


def _reset(at: datetime, now: datetime, narrow: bool) -> str:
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
    if narrow:
        return away
    local = at.astimezone()
    date = f"{local.day} {local:%b} " if local.date() != now.astimezone().date() else ""
    return f"{date}{local:%H:%M} {away}"


def _low(left: str) -> bool:
    return left.endswith("%") and int(left[:-1]) < _LOW


def _window(row: LimitRow | None, now: datetime, narrow: bool) -> str:
    if row is None:
        return _MISSING
    if not row.left.endswith("%"):
        label = row.status if row.status == "unlimited" else row.left
        if label == "unknown" and row.reset_at is not None:
            return f"{label} {_reset(row.reset_at, now, narrow)}"
        return label
    mark = "❗" if _low(row.left) else "  "
    reset = "not started" if row.reset_at is None else _reset(row.reset_at, now, narrow)
    return f"{row.left:>4} {mark} {reset}"


def _paid(row: LimitRow | None) -> str:
    if row is None:
        return _MISSING
    if row.left.endswith("%"):
        return f"{row.left:>4}" + (" ❗" if _low(row.left) else "")
    if row.left_amount is not None:
        return f"{row.left_amount} {row.unit or ''}".rstrip()
    return {"paid usage off": "off", "-": row.left}.get(row.status, row.status)


def _windows(report: "AccountLimits", display: ModuleType, now: datetime, narrow: bool) -> list[str]:
    windows: dict[str, LimitRow] = {}
    scopes = display.WINDOW_SCOPES
    for row in report.rows:
        if row.limit_id is None or (row.limit_id in scopes and (scopes[row.limit_id] is None or row.window in scopes[row.limit_id])):
            windows.setdefault(row.window, row)
    return [_window(next((windows[name] for name in names if name in windows), None), now, narrow) for names in display.TABLE_WINDOWS]


def _unknown_cells(report: "AccountLimits") -> list[str]:
    reason = report.display_reason or next(("deployment headroom unknown" for row in report.rows if row.status.startswith("pay per use")), "no limit readout")
    return ["unknown", reason, ""]


def _block(accounts: dict[str, "AccountLimits"], now: datetime, session: str, narrow: bool) -> list[list[str]]:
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
        cells = [report.rows[0].status, "", ""]
    else:
        cells = _windows(report, display, now, narrow)
    rows = [[label, *cells, paid]]
    for mate in report.pool or []:
        if mate != report.account:
            mate_report = accounts.get(mate)
            mate_cells = _unknown_cells(mate_report) if mate_report is not None and mate_report.state == "unknown" else ["", "", ""]
            rows.append([f"   ↳ {mate}" + (" ◀" if mate == session else ""), *mate_cells, ""])
    if report.reset_at is not None:
        rows.append(["", f"out until {_reset(report.reset_at, now, narrow)}", "", "", ""])
    return rows


def _table(blocks: list[list[list[str]]]) -> list[str]:
    widths = [max(map(_width, column)) for column in zip(_HEADERS, *(row for block in blocks for row in block), strict=True)]
    rules = ["─" * (size + 2) for size in widths]
    lines = ["┌" + "┬".join(rules) + "┐"]
    for block in [[_HEADERS], *blocks]:
        if len(lines) > 1:
            lines.append("├" + "┼".join(rules) + "┤")
        for row in block:
            lines.append("│" + "│".join(f" {cell}{' ' * (size - _width(cell))} " for cell, size in zip(row, widths, strict=True)) + "│")
    return [*lines, "└" + "┴".join(rules) + "┘"]


def table_lines(reports: list["AccountLimits"], *, session: str = "", columns: int | None = None) -> list[str]:
    now = datetime.now(UTC)
    pools: dict[str, dict[str, AccountLimits]] = {}
    for report in sorted(reports, key=lambda item: _PROVIDER_ORDER.get(item.tool, len(_PROVIDER_ORDER))):
        pool = report.pool[0] if report.pool else report.account
        pools.setdefault(pool, {}).setdefault(report.account, report)
    blocks = [_block(accounts, now, session, narrow=False) for accounts in pools.values()]
    lines = _table(blocks)
    if columns is not None and len(lines[0]) > columns:
        lines = _table([_block(accounts, now, session, narrow=True) for accounts in pools.values()])
    marked = session and any(session in (report.pool or [report.account]) for report in reports)
    legend = f"Read at {now.astimezone():%H:%M} · left, reset time [in how long]"
    if marked:
        legend += " · ◀ this session"
    return [*lines, f"{legend} · ❗ below {_LOW}%"]
