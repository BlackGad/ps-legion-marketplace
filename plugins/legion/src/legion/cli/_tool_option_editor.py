from pathlib import Path
from typing import Literal

from pydantic import JsonValue

from legion.cli._page_helpers import choose_option
from legion.core import _settings_io
from legion.core._settings_models import ToolDescriptor
from legion.core._tool_options import ToolOption, read_tool_options


# Changes one option of one tool and role.
class ToolOptionEditor:
    def __init__(self, home: Path, tool: ToolDescriptor, role: Literal["overseer", "member"], option: ToolOption, *, color: bool) -> None:
        self.home = home
        self.tool = tool
        self.role: Literal["overseer", "member"] = role
        self.option = option  # As the page shows it.
        self.color = color

    def change(self) -> str:
        option = self.option
        try:
            # Unreadable settings are explained before any question.
            _settings_io.load_or_empty(self.home)
            if option.switch:
                return self.save(not option.value)
            labels = {choice: f"{choice} (default)" if choice == option.default else choice for choice in option.choices}
            title = f"Options / {self.role.title()} / {self.tool.title} / {option.title}"
            chosen = choose_option(title, labels, color=self.color, selected=str(option.value))
            # Choosing the shown default also clears a lost choice.
            if chosen is None or (chosen == option.value and not option.lost):
                return ""
            return self.save(chosen)
        except _settings_io.SettingsError as error:
            return str(error)

    # Changes the settings as they are now, so another window's changes stay.
    def save(self, value: str | bool) -> str:
        with _settings_io.writer(self.home, require_existing=False):
            settings = _settings_io.load_or_empty(self.home)
            options = {option.name: option for option in read_tool_options(settings, self.tool, self.role, local=False) or []}
            present = options.get(self.option.name)
            if present is None:
                return ""
            if present.value != value or present.lost:
                # Only choices that differ from the default are kept, so lost ones go here.
                kept: dict[str, JsonValue] = {name: chosen for name, option in options.items() if (chosen := value if option is present else option.value) != option.default}
                saved = {role: dict(tools) for role, tools in (settings.tool_options or {}).items()}
                tools = saved.setdefault(self.role, {})
                tools[self.tool.id] = kept
                if not kept:
                    del tools[self.tool.id]
                if not tools:
                    del saved[self.role]
                _settings_io.save_locked(self.home, settings.model_copy(update={"tool_options": saved or None}))
        return "Counts from the next start."
