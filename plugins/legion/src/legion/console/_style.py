BORDER = "line"
HEADER = "column"
NOTE = "muted"
SECTION = "section"
HINT_KEY = "hint_key"

RULE = "─"
DOUBLE_RULE = "═"
VERTICAL = "│"
TOP = "┌┬┐"
MIDDLE = "├┼┤"
BOTTOM = "└┴┘"
POINTER = "❯ "
SEPARATOR = " · "
ELLIPSIS = "…"
DIAMOND = "◆"
WIDE_NAME = "L E G I O N"
NARROW_NAME = "LEGION"

MARKS = {
    "account": "●",
    "pool_member": "↳",
    "current": "◀",
    "running": "■",
    "done": "✓",
    "waiting": "⏸",
    "low": "!",
    "missing": "–",
    "add": "+",
    "bullet": "•",
    "more": "+",
    "filled": "▰",
    "unfilled": "▱",
}

COLORS = {
    "name": "#00FAFE",
    "running": "#00CADD",
    SECTION: "bold #00CADD",
    "text": "#E4EAF2",
    NOTE: "#8C9BAE",
    BORDER: "#3B4D63",
    HEADER: "italic #5FA8B8",
    "guardian": "#E29CD2",
    "channel": "#B8D86B",
    "id": "#6FA8DC",
    "add": "#8EC5FF",
    "hint": "#8EC5FF",
    HINT_KEY: "#8C9BAE",
    "side": "italic #8C9BAE",
    "owner": "#F5A524",
    "recent": "#58C98B",
    "done": "#58C98B",
    "low": "#E6C15A",
    "empty": "#F06474",
    "danger": "#F06474",
    "tool": "",
}

COLORS_16 = {
    "name": "bright_cyan",
    "running": "bright_cyan",
    SECTION: "bold bright_cyan",
    "text": "bright_white",
    NOTE: "bright_black",
    BORDER: "bright_black",
    HEADER: "italic bright_black",
    "guardian": "magenta",
    "channel": "green",
    "id": "bright_blue",
    "add": "bright_blue",
    "hint": "bright_blue",
    HINT_KEY: "white",
    "side": "italic bright_black",
    "owner": "bright_yellow",
    "recent": "bright_green",
    "done": "bright_green",
    "low": "yellow",
    "empty": "bright_red",
    "danger": "bright_red",
    "tool": "",
}

SURFACE = "#142334"
SURFACE_256 = "#1c1c30"
COMPACT_TITLE_WIDTH = 24
SCREEN_POINTER = "fg:#F5A524"
SCREEN_POINTER_16 = "ansibrightyellow"
TEXT_BOX_STYLE = f"fg:{COLORS[BORDER]}"
TEXT_BOX_STYLE_16 = "fg:ansibrightblack"

_KEY_LABELS = {"up": "↑", "down": "↓", "enter": "Enter", "escape": "Esc", "c-c": "Ctrl+C"}


def key_label(key: str) -> str:
    label = _KEY_LABELS.get(key, key.upper())
    return label if key in ("up", "down") else f"[{label}]"


def pointer_style(depth: str) -> str:
    return SCREEN_POINTER_16 if depth == "standard" else SCREEN_POINTER


def selection_background(depth: str) -> str:
    if depth == "standard":
        return ""
    return f"bg:{SURFACE_256 if depth == '256' else SURFACE}"
