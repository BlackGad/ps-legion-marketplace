"""The table of `legion limits`, drawn like the real one, with demo accounts."""
from dataclasses import asdict
from datetime import datetime, timedelta
from unicodedata import east_asian_width

from sessions import ACCOUNTS, Account

HEADERS = ["Account", "5 hours", "Week", "Month", "Paid"]
ICONS = {"Claude Code": "🟠", "Codex": "🔵", "Copilot": "⚫"}
LOW = 25


def width(text: str) -> int:
    return sum(2 if east_asian_width(char) in "WF" else 1 for char in text)


def reset(hours: int, now: datetime, narrow: bool) -> str:
    count, unit = (round(hours / 24), "day") if hours >= 48 else (hours, "hr") if hours >= 2 else (hours * 60, "min")
    away = f"[in {count} {unit}{'' if count == 1 else 's'}]"
    at = now + timedelta(hours=hours)
    date = f"{at.day} {at:%b} " if at.date() != now.date() else ""
    return away if narrow else f"{date}{at:%H:%M} {away}"


def window(left: int | None, hours: int, now: datetime, narrow: bool) -> str:
    if left is None:
        return "–"
    return f"{left:>3}% {'❗' if left < LOW else '  '} {reset(hours, now, narrow)}"


def block(item: Account, now: datetime, narrow: bool) -> list[list[str]]:
    """An account, and under it the other accounts of the same subscription."""
    windows = [window(item.left, item.hours, now, narrow), window(item.week, item.week_hours, now, narrow), window(item.month, item.month_hours, now, narrow)]
    mates = [[f"   ↳ {mate.name}", "", "", "", ""] for mate in ACCOUNTS if mate.shares == item.name]
    return [[f"{ICONS[item.tool]} {item.name}", *windows, item.paid], *mates]


def draw(blocks: list[list[list[str]]]) -> list[str]:
    widths = [max(map(width, column)) for column in zip(HEADERS, *(row for rows in blocks for row in rows), strict=True)]
    rules = ["─" * (size + 2) for size in widths]
    lines = ["┌" + "┬".join(rules) + "┐"]
    for rows in [[HEADERS], *blocks]:
        if len(lines) > 1:
            lines.append("├" + "┼".join(rules) + "┤")
        for row in rows:
            lines.append("│" + "│".join(f" {cell}{' ' * (size - width(cell))} " for cell, size in zip(row, widths, strict=True)) + "│")
    return [*lines, "└" + "┴".join(rules) + "┘"]


def data(now=None) -> list[dict]:
    now = now or datetime.now().astimezone()
    return [{**asdict(item), "resets": {
        name: (now + timedelta(hours=hours)).isoformat()
        for name, hours in (("five_hours", item.hours), ("week", item.week_hours), ("month", item.month_hours)) if hours
    }} for item in ACCOUNTS]


def table(columns: int | None = None, narrow_blocks: bool = False) -> str:
    now = datetime.now().astimezone()
    accounts = sorted((item for item in ACCOUNTS if not item.shares), key=lambda item: list(ICONS).index(item.tool))
    lines = draw([block(item, now, narrow=False) for item in accounts])
    if columns is not None and len(lines[0]) > columns:
        lines = draw([block(item, now, narrow=True) for item in accounts])
    if narrow_blocks and columns is not None and len(lines[0]) > columns:
        lines = []
        for item in accounts:
            main, *mates = block(item, now, narrow=True)
            lines += [main[0], *(f"  {head:<7} {value}" for head, value in zip(HEADERS[1:], main[1:], strict=True)),
                      *(mate[0] for mate in mates), ""]
    return "\n".join([*lines, f"Read at {now:%H:%M} · left, reset time [in how long] · ❗ below {LOW}%"])
