from textwrap import wrap
from typing import TYPE_CHECKING

from legion.services.limits._models import LimitRow

if TYPE_CHECKING:
    from legion.services.limits import AccountLimits


_ICONS = {"claude": "🟠", "codex": "🔵", "copilot": "⚫"}
_COLUMN_WIDTH = 9  # Five cells, a space and up to three digits.
_SHORT_WINDOW = ("5h", "five_hour", "session")
_WEEKLY_WINDOW = ("7d", "seven_day", "weekly", "weekly_all")


def _window_cells(report: "AccountLimits") -> list[str]:
    copilot = report.tool == "copilot"
    columns: list[tuple[str, ...]] = [(), ("weekly",), ("included",)] if copilot else [_SHORT_WINDOW, _WEEKLY_WINDOW]

    windows: dict[str, LimitRow] = {}
    account_scope = "codex" if report.tool == "codex" else "account"
    for row in report.rows:
        # Ignore model-specific buckets and accept the scopes used for shared windows.
        claude_window_scope = report.tool == "claude" and ((row.limit_id == "session" and row.window in _SHORT_WINDOW) or (row.limit_id == "weekly" and row.window in _WEEKLY_WINDOW))
        if row.limit_id in (None, account_scope) or claude_window_scope:
            windows.setdefault(row.window, row)

    cells = []
    for names in columns:
        row = next((windows[name] for name in names if name in windows), None)
        if row is not None:
            cells.append(_bar(row) or "  ?")
        elif copilot and names != ("included",):
            cells.append("")
        else:
            cells.append("  ?" if report.state == "unknown" else "  —")
    return cells


def _bar(row: LimitRow) -> str:
    left = row.left
    if not left.endswith("%"):
        return ""
    percent = int(left.removesuffix("%"))
    filled = (percent + 10) // 20
    return f"{'█' * filled}{'░' * (5 - filled)} {percent}"


def bars_lines(reports: list["AccountLimits"]) -> list[str]:
    pools: dict[tuple[str, str], dict[str, AccountLimits]] = {}
    for report in reports:
        pool_id = report.pool[0] if report.pool else report.account
        pools.setdefault((report.tool, pool_id), {}).setdefault(report.account, report)

    name_width = 8
    lines = [" " * (name_width + 4) + f"{'5 hours':<{_COLUMN_WIDTH}} {'week':<{_COLUMN_WIDTH}} month"]
    for accounts in pools.values():
        report = next(iter(accounts.values()))
        prefix = report.tool + "-"
        name = report.account.removeprefix(prefix)
        icon = _ICONS.get(report.tool, "⚪")
        label = f"{icon} {name:<{name_width}}"
        if len(name) > name_width:
            lines.extend(wrap(label, width=44, subsequent_indent="   "))
            label = " " * (name_width + 3)
        cells = " ".join(cell.ljust(_COLUMN_WIDTH) for cell in _window_cells(report))
        line = f"{label} {cells}".rstrip()
        running = sum(item.running for item in accounts.values())
        lines.append(f"{line} ▶{running}" if running > 0 else line)

        mates = [account.removeprefix(prefix) for account in report.pool or [] if account != report.account]
        if mates:
            lines.extend(wrap(", ".join(mates), width=45, initial_indent="   ↳ shared by ", subsequent_indent="     "))
        if report.state == "unknown":
            reason = report.reason
            if reason is None:
                reason = "deployment headroom unknown" if any(row.status.startswith("pay per use") for row in report.rows) else "no limit readout"
            lines.append(f"   ↳ {reason}")
        for row in report.rows:
            if row.window == "paid" and (paid := _bar(row)):
                lines.append(f"   ↳ paid: {paid}")
                break
    return lines
