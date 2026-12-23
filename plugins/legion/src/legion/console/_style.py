BORDER = "table.border"
HEADER = "table.header"
NOTE = "note"
SECTION = "section.title"
HINT_KEY = "hint_key"

RULE = "─"
VERTICAL = "│"
TOP = "┌┬┐"
MIDDLE = "├┼┤"
BOTTOM = "└┴┘"
POINTER = "❯ "
SEPARATOR = " · "
ADD = "+"
LOW_MARK = "❗"
POOL_MEMBER = "↳"
CURRENT_SESSION = "◀"
ACTIVE = "▶"
DONE = "✓"
WAITING = "⏸"
ELLIPSIS = "…"
MISSING = "–"

_PAGE_ROLES = {"add": "green", "danger": "red", "side": "italic grey70", HINT_KEY: "grey93", "hint": "grey70", "low": "yellow", "empty": "red"}
COLORS = {BORDER: "grey70", HEADER: "italic underline grey93", NOTE: "grey70", SECTION: "bold plum2", "account": "pale_green3", **_PAGE_ROLES}
COLORS_16 = {
    BORDER: "white",
    HEADER: "italic underline bright_white",
    NOTE: "white",
    SECTION: "bold magenta",
    "account": "green",
    **_PAGE_ROLES,
    "side": "italic bright_black",
    HINT_KEY: "bright_white",
    "hint": "white",
    "low": "none",
    "empty": "none",
}
SCREEN_COLORS = {"pointer": "ansimagenta bold", "cursor-line": "bg:#173255"}

_KEY_LABELS = {"up": "↑", "down": "↓", "enter": "Enter", "escape": "Esc", "c-c": "Ctrl+C"}


def key_label(key: str) -> str:
    label = _KEY_LABELS.get(key, key.upper())
    return label if key in ("up", "down") else f"[{label}]"
