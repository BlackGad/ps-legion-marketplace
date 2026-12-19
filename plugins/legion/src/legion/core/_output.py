from collections.abc import Sequence

NO_ACCOUNTS = "No accounts yet. Add one: legion account add <tool>"


def list_lines(section: str | None, rows: Sequence[Sequence[str]]) -> list[str]:
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    lines = [section] if section is not None else []
    for row in rows:
        cells = [cell.ljust(width) for cell, width in zip(row, widths, strict=True)]
        lines.append("  " + "  ".join(cells).rstrip())
    return lines


def error_line(message: str) -> str:
    message = " ".join(line.strip() for line in message.splitlines() if line.strip())
    while message.startswith("Error: "):
        message = message.removeprefix("Error: ")
    return f"Error: {message}"
