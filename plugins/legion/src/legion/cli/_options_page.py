from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import partial
from importlib import import_module
from pathlib import Path
from time import monotonic
from typing import Literal

from legion.cli._finished_letters_option import FinishedLettersOption
from legion.cli._page_helpers import choose_option
from legion.cli._tool_option_editor import ToolOptionEditor
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core import _service_contract, _settings_io
from legion.core._member_mode import (
    FULL_ACCESS,
    LIMITED,
    MEMBER_MODES,
    MODE_OPTION,
    limited_warning,
    mode_help,
)
from legion.core._service_contract import BROWSER_BLOCKED_PORTS, MAX_SERVICE_PORT, MIN_SERVICE_PORT
from legion.core._settings_models import (
    DASHBOARD_ADDRESS_INPUT,
    PersonalisationSettings,
    ToolDescriptor,
    parse_dashboard_address,
)
from legion.core._tool_options import read_tool_options
from legion.host._host_client import HostClient
from legion.host._service_folder import ServiceFolder

_ROLES: list[Literal["overseer", "member"]] = ["member", "overseer"]
_CUSTOM = "Custom"
_PORT_INPUT = f"Enter a port from {MIN_SERVICE_PORT} to {MAX_SERVICE_PORT}, or leave it empty for automatic."
_ADDRESS_LABEL = "Address for other devices"


def _parse_port(value: str) -> int | None:
    value = value.strip()
    if not value:
        return None
    digits = value.lstrip("0")
    if digits.isascii() and digits.isdigit() and len(digits) <= len(str(MAX_SERVICE_PORT)):
        port = int(digits)
        if MIN_SERVICE_PORT <= port <= MAX_SERVICE_PORT:
            if port in BROWSER_BLOCKED_PORTS:
                raise ValueError("Choose a different port because browsers block this one.")
            return port
    raise ValueError(_PORT_INPUT)


class OptionsPage:
    def __init__(self, home: Path, tools: Sequence[ToolDescriptor], finished_letters: FinishedLettersOption, *, color: bool) -> None:
        self.home = home
        self.tools = tools
        self.finished_letters = finished_letters
        self.color = color
        self.selected = ""

    def show(self) -> None:
        message = ""
        while True:
            page = Page(View([Section("Options")], note=message), self.groups(), color=self.color)
            chosen = page.choose(first=False, selected=self.selected)
            if chosen is None or (message := chosen()) is None:
                return

    def run_row(self, key: str, change: Callable[[], str]) -> str:
        self.selected = key
        return change()

    def groups(self) -> list[ActionGroup[str]]:
        readable = True
        try:
            settings = _settings_io.load_or_empty(self.home, references=False)
        except _settings_io.SettingsError:
            # The rows stay, and a change explains what is wrong with the settings.
            readable = False
            settings = PersonalisationSettings.model_validate_json(_settings_io.EMPTY)
        tools = {tool.id: tool for tool in self.tools}
        found = {role: {tool.id: options for tool in self.tools if (options := read_tool_options(settings, tool, role)) is not None} for role in _ROLES}
        # One width, so the values of all groups stand in one column.
        width = max(map(len, [self.finished_letters.label, _ADDRESS_LABEL, *(f"  {option.title}" for by_tool in found.values() for options in by_tool.values() for option in options)])) + 1

        access = settings.member_mode or _CUSTOM
        help_line = f"Each tool has its own mode. It starts with {FULL_ACCESS}." if access == _CUSTOM else mode_help(access)
        access_row = Action(
            "access",
            Cell("Access".ljust(width), role="hint"),
            partial(self.run_row, "access", partial(self.change_access, access)),
            [Cell(access if readable else "unknown", role="side")],
            enter="Change",
            help=help_line if readable else "",
        )
        groups = [ActionGroup([access_row], "Local members")]
        for role in _ROLES:
            rows: list[Action[str]] = []
            for tool_id, options in found[role].items():
                tool = tools[tool_id]
                name = Cell(tool.title, role="tool", tool_color=tool.account_color, tool_color_16=tool.account_color_16)
                rows.append(Action(f"{role}:{tool.id}", name, None))
                if not options:
                    rows.append(Action(f"{role}:{tool.id}:none", Cell("  No options", role="muted"), None))
                for option in options:
                    key = f"{role}:{tool.id}:{option.name}"
                    if role == "member" and option.name == MODE_OPTION and settings.member_mode is not None:
                        rows.append(Action(key, Cell(f"  {option.title}".ljust(width), role="side"), None, [Cell(settings.member_mode, role="side")]))
                        continue
                    editor = ToolOptionEditor(self.home, tool, role, option, color=self.color)
                    rows.append(self.option_row(key, editor, width, readable=readable))
            if rows:
                groups.append(ActionGroup(rows, role.title()))

        letters = self.finished_letters
        run = partial(self.run_row, letters.id, letters.change)
        row = Action(letters.id, Cell(letters.label.ljust(width), role="hint"), run, [Cell(letters.value(), role="side")], enter="Change", help=letters.hint)
        port = str(settings.service_port) if settings.service_port is not None else "Automatic"
        cells = [Cell(port if readable else "unknown", role="side")]
        port_row = Action("service-port", Cell("Port".ljust(width), role="hint"), partial(self.run_row, "service-port", self.change_port), cells, enter="Change")
        address = settings.dashboard_address or "None"
        cells = [Cell(address if readable else "unknown", role="side")]
        address_row = Action("dashboard-address", Cell(_ADDRESS_LABEL.ljust(width), role="hint"), partial(self.run_row, "dashboard-address", self.change_dashboard_address), cells, enter="Change")
        pages: list[Action[str]] = []
        switches: list[tuple[Literal["swagger", "redoc"], str, str]] = [
            ("swagger", "Swagger", "Try the API in your browser, on this computer only."),
            ("redoc", "ReDoc", "Read the API as one page, on this computer only."),
        ]
        for name, title, hint in switches:
            value = ("On" if getattr(settings, name) else "Off") if readable else "unknown"
            run = partial(self.run_row, name, partial(self.change_switch, name))
            pages.append(Action(name, Cell(title.ljust(width), role="hint"), run, [Cell(value, role="side")], enter="Change", help=hint))
        groups.extend([ActionGroup([row], "Letters"), ActionGroup([port_row, address_row, *pages], "Service")])
        return [replace(group, actions=[replace(action, help=f"    {action.help.lstrip()}") if action.help else action for action in group.actions]) for group in groups]

    def change_port(self) -> str:
        try:
            current = _settings_io.load_or_empty(self.home).service_port
            view = View([Section("Options / Service / Port"), Lines([_PORT_INPUT])])
            typed = Page(view, color=self.color).read("" if current is None else str(current), prefill=True, validate=_parse_port)
            if typed is None:
                return ""
            port = _parse_port(typed)
            with _settings_io.writer(self.home, require_existing=False):
                settings = _settings_io.load_or_empty(self.home)
                if settings.service_port != port:
                    _settings_io.save_locked(self.home, settings.model_copy(update={"service_port": port}))
        except _settings_io.SettingsError as error:
            return str(error)
        try:
            host = import_module("legion.host._container")
        except ModuleNotFoundError:
            return _service_contract.PORT_UNCONFIRMED
        message: str | None = None
        client = HostClient(ServiceFolder(self.home))
        deadline: float | None = None

        def restart() -> bool:
            nonlocal deadline, message
            try:
                if deadline is None:
                    with host.build_container(client.folder.home) as container:
                        failure = container.require(host.HostCommands).restart_port()
                    if failure is not None:
                        message = failure
                        return True
                    deadline = monotonic() + 5
                if client.status().code == 0:
                    message = f"Legion restarted on port {client.folder.read().port}."
                    return True
            except (OSError, ValueError):
                return True
            return monotonic() >= deadline

        Page(View([Section("Options / Service / Port"), Lines(["Restarting the Legion service..."])]), color=self.color).watch(restart, cancellable=False)
        return message or client.port_problem() or _service_contract.PORT_UNCONFIRMED

    def change_dashboard_address(self) -> str:
        try:
            current = _settings_io.load_or_empty(self.home).dashboard_address
            view = View([Section(f"Options / Service / {_ADDRESS_LABEL}"), Lines([DASHBOARD_ADDRESS_INPUT])])
            typed = Page(view, color=self.color).read(current or "", prefill=True, validate=parse_dashboard_address)
            if typed is None:
                return ""
            address = parse_dashboard_address(typed)
            with _settings_io.writer(self.home, require_existing=False):
                settings = _settings_io.load_or_empty(self.home)
                if settings.dashboard_address != address:
                    _settings_io.save_locked(self.home, settings.model_copy(update={"dashboard_address": address}))
        except _settings_io.SettingsError as error:
            return str(error)
        return "Address saved." if address else "Address cleared."

    def change_switch(self, name: Literal["swagger", "redoc"]) -> str:
        try:
            with _settings_io.writer(self.home, require_existing=False):
                settings = _settings_io.load_or_empty(self.home)
                _settings_io.save_locked(self.home, settings.model_copy(update={name: not getattr(settings, name)}))
        except _settings_io.SettingsError as error:
            return str(error)
        return ""

    def change_access(self, access: str) -> str:
        try:
            _settings_io.load_or_empty(self.home)
            labels = {mode: mode for mode in MEMBER_MODES}
            labels[_CUSTOM] = f"{_CUSTOM} (default)"
            chosen = choose_option("Options / Local members / Access", labels, color=self.color, selected=access, help_lines={LIMITED: limited_warning()})
            if chosen is None or chosen == access:
                return ""
            with _settings_io.writer(self.home, require_existing=False):
                settings = _settings_io.load_or_empty(self.home)
                _settings_io.save_locked(self.home, settings.model_copy(update={"member_mode": None if chosen == _CUSTOM else chosen}))
        except _settings_io.SettingsError as error:
            return str(error)
        return "Counts from the next start."

    def option_row(self, key: str, editor: ToolOptionEditor, width: int, *, readable: bool) -> Action[str]:
        option = editor.option
        value = ("on" if option.value else "off") if option.switch else option.value
        cells = [Cell(str(value) if readable else "unknown", role="low" if option.lost else "side")]
        if option.lost:
            cells.append(Cell("Your earlier choice is gone.", role="low"))
        return Action(key, Cell(f"  {option.title}".ljust(width), role="hint"), partial(self.run_row, key, editor.change), cells, enter="Change", help=option.help or "")
