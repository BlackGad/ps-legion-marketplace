# What the owner reads about adding an account.

from dataclasses import dataclass

from legion.core._output import list_lines
from legion.core._settings_models import ToolDescriptor
from legion.services.accounts import _launchers
from legion.services.installation import _tool_install

PREREQUISITE_NAMES = {"winget": "Windows Package Manager (WinGet)", "brew": "Homebrew"}


@dataclass(frozen=True)
class AccountGuidance:
    heading: str
    intro: str
    tools: list[list[str]]
    instructions: list[str]


# Prefer an existing CLI, then one Legion can install.
def _tool_availability(tool: ToolDescriptor, platform: str, *, rejected: bool) -> tuple[str, int]:
    if rejected:
        return "Install a supported version first.", 2
    if _tool_install.command_available(tool.command) or _launchers.local_bin_command(tool.command):
        return "Found on this computer", 0
    recipe = tool.install
    if platform == "windows":
        windows = recipe.windows
        if windows is None:
            return "No install recipe for this system.", 2
        npm = windows.npm_when_available
        executable = npm.command[0] if npm and _tool_install.command_available(npm.check) else "winget"
        if not _tool_install.command_available(executable):
            return f"Install {PREREQUISITE_NAMES.get(executable, executable)} first", 2
    else:
        unix = recipe.macos if platform == "macos" else recipe.linux
        if not unix.commands:
            return (f"Install it first using {unix.docs}." if unix.docs else "No install recipe for this system."), 2
        missing = [need for need in unix.needs if not _tool_install.command_available(_tool_install.find_recipe(need).check[0])]
        executable = unix.commands[0][0]
        if executable not in missing and not _tool_install.command_available(executable):
            missing.append(executable)
        if missing:
            names = ", ".join(PREREQUISITE_NAMES.get(need, need) for need in missing)
            return f"Install {names} first", 2
    return "Legion can install it", 1


def account_setup_guidance(tools: list[ToolDescriptor], *, rejected_tools: set[str] | None = None, legion: str = "legion", adding_local: bool = False) -> AccountGuidance:
    rows = []
    platform = _tool_install.current_platform()
    rejected_tools = rejected_tools or set()
    example = None
    best_rank = 2
    for tool in tools:
        description, rank = _tool_availability(tool, platform, rejected=tool.id in rejected_tools)
        rows.append([tool.id, tool.title, description])
        if rank < best_rank and tool.can_lead("local"):
            example, best_rank = tool.id, rank
    instructions = [f"{legion} account add <tool> <name>"]
    if example is not None:
        instructions.append(f"Example: {legion} account add {example} {example}-personal")
    instructions.extend(["", "Start the name with a lowercase letter. Use lowercase letters, digits and hyphens."])
    return AccountGuidance(
        "Next: add a local account" if adding_local else "Next: add your first account",
        "An account lets Legion use one AI subscription that you sign in to yourself.",
        rows,
        instructions,
    )


def account_guidance(tools: list[ToolDescriptor], *, rejected_tools: set[str] | None = None, legion: str = "legion") -> list[str]:
    guidance = account_setup_guidance(tools, rejected_tools=rejected_tools, legion=legion)
    lines = [guidance.heading, f"  {guidance.intro}", ""]
    if guidance.tools:
        lines.extend("  " + line for line in list_lines("Tools you can use", guidance.tools))
    lines.extend(["", *(f"  {line}" if line else "" for line in guidance.instructions)])
    return lines
