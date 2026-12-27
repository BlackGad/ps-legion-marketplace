from dataclasses import dataclass
from pathlib import Path

from legion.core._home import settings_path
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor
from legion.core._validate import (
    Problem,
    check_text,
    finding,
    read_text,
    settings_reference_problems,
    validation_descriptors,
)
from legion.services.status._models import SettingsState


@dataclass
class SettingsReading:
    state: SettingsState
    settings: PersonalisationSettings | None
    problems: list[Problem]
    has_retired_settings: bool = False


@dataclass
class SettingsStatus:
    parsed_settings: PersonalisationSettings | None
    tools: list[ToolDescriptor]
    problems: list[Problem]
    descriptors_ready: bool
    has_retired_settings: bool

    @property
    def settings(self) -> PersonalisationSettings | None:
        return self.parsed_settings if not self.problems else None


def read_settings_state(home: Path) -> SettingsReading:
    file = settings_path(home)
    try:
        text = read_text(file)
    except FileNotFoundError:
        return SettingsReading(SettingsState(state="missing", path=str(file)), None, [])
    except OSError:
        problem = finding("personalisation.json cannot be read", "Put a readable settings file at this path. Move any directory at that path aside first")
        return SettingsReading(SettingsState(state="unreadable", path=str(file)), None, [problem])
    except UnicodeError:
        problem = finding("personalisation.json has an unreadable text encoding", "Open the file with its original encoding and save it as UTF-8")
        return SettingsReading(SettingsState(state="invalid", path=str(file)), None, [problem])
    retired_paths: list[str] = []
    settings, problems = check_text(PersonalisationSettings, text, references=False, retired_paths=retired_paths)
    return SettingsReading(SettingsState(state="invalid" if problems else "ok", path=str(file)), settings, problems, bool(retired_paths))


def settings_status(home: Path) -> SettingsStatus:
    reading = read_settings_state(home)
    tools = validation_descriptors()
    settings = reading.settings
    if settings is not None:
        reading.problems.extend(settings_reference_problems(settings, tools))
    return SettingsStatus(settings, tools or [], reading.problems, tools is not None, reading.has_retired_settings)
