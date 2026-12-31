import sys
from typing import Literal, get_args

MemberMode = Literal["Full access", "Limited"]
MEMBER_MODES = list(get_args(MemberMode))
FULL_ACCESS, LIMITED = MEMBER_MODES
MODE_OPTION = "mode"

MODE_HELP = {
    FULL_ACCESS: "Everything works. An agent can change all that you can.",
    LIMITED: "Agents write only in their own places, as far as their tool can keep this. Some work may fail.",
}


def limited_warning() -> str:
    if sys.platform == "win32":
        return "On Windows, Claude Code restricts file edits. Its shell commands keep full access."
    if sys.platform == "darwin":
        return "Limited has not been tried on macOS."
    return ""


def mode_help(mode: str) -> str:
    help_line = MODE_HELP[mode]
    if mode == LIMITED and (warning := limited_warning()):
        return f"{help_line} {warning}"
    return help_line
