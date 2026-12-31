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
DANGER_TOP = "╭╮"
DANGER_BOTTOM = "╰╯"
DANGER_WIDTH = 64
POINTER = "❯ "
POINTER_ROLE = "pointer"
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
    "review": "⬡",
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

SURFACE = "#142334"
HEADING = "#A9B6C6"
COLORS = {
    POINTER_ROLE: "bold #8EC5FF",
    "name": "#00FAFE",
    "running": "#00CADD",
    "review": "#A79BFF",
    SECTION: "bold #00CADD",
    NOTE: "#8C9BAE",
    "quiet": "#6E7F93",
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
    "low": "#A89878",
    "empty": "#F06474",
    "danger": "#F06474",
    "tool": "",
    "strong": "bold #E8EEF6",
    "box_title": f"bold {HEADING}",
    "selected": f"bold on {SURFACE}",
    "needs_frame": "#B07A1E",
    "goal": "#E8EEF6",
    "milestone": "#B79CF2",
    "task": "#6FB7E8",
    "backlog": "#D0A878",
}

COLORS_16 = {
    POINTER_ROLE: "bold bright_blue",
    "name": "bright_cyan",
    "running": "bright_cyan",
    "review": "bright_magenta",
    SECTION: "bold bright_cyan",
    NOTE: "bright_black",
    "quiet": "bright_black",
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
    "strong": "bold bright_white",
    "box_title": "bold white",
    "selected": "bold reverse",
    "goal": "bright_white",
    "milestone": "bright_magenta",
    "task": "bright_blue",
    "backlog": "yellow",
}

HTML_WIDTH = 100
_HTML_BODY = "body { background: #080D18; color: #E4EAF2; }"
_HTML_PRE = 'pre { font: 14px/1.4 "Cascadia Mono", Consolas, Menlo, monospace; }'
DASHBOARD_COLORS = {
    **{role: COLORS[role] for role in ("running", "review", "muted", "line", "guardian", "id", "hint", "owner", "done", "low", "empty", "danger", "goal", "milestone", "task", "backlog")},
    "background": "#080C16",
    "text": "#E8EEF6",
    "frame": "#24364B",
    "selected": SURFACE,
    "heading": HEADING,
    "quiet": "#6E7F93",
    "detail": "#D3DBE5",
    "row-line": "#182638",
    "hover": "#0F1C2B",
    "step-done": "#4F9C78",
    "step-line": "#3B7A5E",
    "step-next": "#4E5F73",
    "needs": "#1F1A10",
}
HTML_PAGE = (
    """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>Legion</title>
<style>
"""
    + (_HTML_BODY + "\n" + _HTML_PRE).replace("{", "{{").replace("}", "}}")
    + """
{stylesheet}
</style>
</head>
<body>
<pre>{code}</pre>
</body>
</html>
"""
)

SURFACE_256 = "#1c1c30"
COMPACT_TITLE_WIDTH = 24
TEXT_BOX_STYLE = f"fg:{COLORS[BORDER]}"
TEXT_BOX_STYLE_16 = "fg:ansibrightblack"

_KEY_LABELS = {"up": "↑", "down": "↓", "enter": "Enter", "escape": "Esc", "pageup": "PgUp", "pagedown": "PgDn"}


def key_label(key: str) -> str:
    label = _KEY_LABELS.get(key, key.upper())
    return label if key in ("up", "down") else f"[{label}]"


def selection_background(depth: str) -> str:
    if depth == "standard":
        return ""
    return f"bg:{SURFACE_256 if depth == '256' else SURFACE}"
