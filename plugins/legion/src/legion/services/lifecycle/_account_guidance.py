# What the owner reads about adding an account.

from dataclasses import dataclass, field

from legion.core._output import list_lines
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor, resolve_worker
from legion.core._validate import placement_refusal, shared_signin_account
from legion.services.accounts import _launchers
from legion.services.installation import _tool_install

PREREQUISITE_NAMES = {"winget": "Windows Package Manager (WinGet)", "brew": "Homebrew"}


@dataclass(frozen=True)
class ToolAvailability:
    tool: ToolDescriptor
    state: str
    existing_account: str = ""

    def cells(self) -> list[str]:
        return [self.tool.id, self.tool.title, self.state]


@dataclass(frozen=True)
class AccountGuidance:
    heading: str
    intro: str
    tools: list[ToolAvailability]
    instructions: list[str]


@dataclass(frozen=True)
class SigninChoice:
    label: str
    details: list[str]
    command: str = ""
    signin_args: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SharedSignin:
    heading: str
    choices: list[SigninChoice]
    footer: str = ""


def shared_signin_choices(tool: ToolDescriptor, account: str, legion: str, *, alias: str | None = None) -> SharedSignin:
    place = f"SSH worker {alias}" if alias else "this computer"
    where = " on the worker" if alias else ""
    owner = "for that SSH user" if alias else f"also in your own {tool.title}"
    signin_args = ["account", "signin", account]
    if tool.signout_args and alias is None:
        signin_args.append("--switch")
        details = [f"It replaces the one in use, {owner}."]
    else:
        details = [f"Sign out inside {tool.title}{where} first."]
        if tool.shared_signin_hint:
            details.append(tool.shared_signin_hint)
        details.append(f"The next sign-in replaces the one in use, {owner}.")
    choices = [
        SigninChoice(f"Sign in to {account} with another account", details, f"{legion} {' '.join(signin_args)}", signin_args),
        SigninChoice(f"Keep {account} as it is", ["You need to do nothing."]),
    ]
    if placement_refusal(tool, "container") is None:
        choices.append(SigninChoice("Add a second account in a container", ["Both work at the same time."], f"{legion} account add {tool.id} --container default"))
    if placement_refusal(tool, "ssh") is None:
        choices.append(
            SigninChoice(
                "Add a second account on another computer (SSH)",
                ["Both work at the same time. Replace ssh-alias with the SSH alias for the other login."],
                f"{legion} account add {tool.id} --remote ssh-alias",
            )
        )
    return SharedSignin(
        f"{tool.title} keeps one sign-in for {place}, so {account} is the only account here.",
        choices,
        "Two accounts at the same time are not possible yet." if len(choices) == 2 else "",
    )


def shared_signin_guidance(tool: ToolDescriptor, account: str, legion: str, *, alias: str | None = None) -> list[str]:
    guidance = shared_signin_choices(tool, account, legion, alias=alias)
    lines = [f"{guidance.heading} Nothing was changed.", "What you can do:"]
    for choice in guidance.choices:
        lines.extend([f"  {choice.label}", *(f"    {line}" for line in choice.details)])
        if choice.command:
            lines.append(f"    {choice.command}")
    if guidance.footer:
        lines.append(guidance.footer)
    return lines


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


def account_setup_guidance(
    tools: list[ToolDescriptor], *, rejected_tools: set[str] | None = None, legion: str = "legion", adding_local: bool = False, settings: PersonalisationSettings | None = None
) -> AccountGuidance:
    rows = []
    platform = _tool_install.current_platform()
    rejected_tools = rejected_tools or set()
    example = None
    best_rank = 2
    for tool in tools:
        if settings is not None and (account := shared_signin_account(settings, tool, resolve_worker(settings, None))) is not None:
            rows.append(ToolAvailability(tool, f"Already added as {account.id}", account.id))
            continue
        description, rank = _tool_availability(tool, platform, rejected=tool.id in rejected_tools)
        rows.append(ToolAvailability(tool, description))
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


def account_guidance(tools: list[ToolDescriptor], *, rejected_tools: set[str] | None = None, legion: str = "legion", settings: PersonalisationSettings | None = None) -> list[str]:
    guidance = account_setup_guidance(tools, rejected_tools=rejected_tools, legion=legion, adding_local=bool(settings and settings.agents), settings=settings)
    lines = [guidance.heading, f"  {guidance.intro}", ""]
    if guidance.tools:
        lines.extend("  " + line for line in list_lines("Tools you can use", [row.cells() for row in guidance.tools]))
    lines.extend(["", *(f"  {line}" if line else "" for line in guidance.instructions)])
    return lines
