from collections.abc import Sequence
from unicodedata import category


def safe_text(text: str) -> str:
    return "".join(" " if char == "\t" or category(char) == "Zs" else char if char.isprintable() or char == "\u200d" else char.encode("unicode_escape").decode("ascii") for char in text)


def no_accounts(command: str) -> str:
    return f"No accounts yet. Run {command} account add to see the tools."


def list_lines(section: str | None, rows: Sequence[Sequence[str]]) -> list[str]:
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    lines = [section] if section is not None else []
    for row in rows:
        cells = [cell.ljust(width) for cell, width in zip(row, widths, strict=True)]
        lines.append("  " + "  ".join(cells).rstrip())
    return lines


def sign_in_lines(legion: str, account: str) -> list[str]:
    return [
        "Next: sign in to your account",
        "  Run this command and follow the sign-in prompts.",
        "",
        f"  {legion} account signin {account}",
    ]


def error_line(message: str) -> str:
    message = " ".join(line.strip() for line in message.splitlines() if line.strip())
    while message.startswith("Error: "):
        message = message.removeprefix("Error: ")
    return f"Error: {message}"
