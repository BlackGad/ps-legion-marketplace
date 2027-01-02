from dataclasses import dataclass
from pathlib import Path

from legion.core._home import settings_path
from legion.core._settings_io import DAMAGE_HINT, read_repair, repairable
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor
from legion.core._validate import (
    Problem,
    check_text,
    finding,
    has_retired_settings,
    newer_settings,
    read_text,
    settings_reference_problems,
    validation_descriptors,
)
from legion.services.status._checks import Checks
from legion.services.status._models import Issue, IssueCode, SettingsState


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
    settings, problems = check_text(PersonalisationSettings, text, references=False)
    return SettingsReading(SettingsState(state="invalid" if problems else "ok", path=str(file)), settings, problems, has_retired_settings(text))


def settings_status(home: Path, checks: Checks | None = None) -> SettingsStatus:
    reading = read_settings_state(home)
    tools = validation_descriptors()
    settings = reading.settings
    if settings is not None:
        reading.problems.extend(settings_reference_problems(settings, tools, legion=checks.command if checks else "legion"))
    if checks is not None:
        if reading.has_retired_settings and not newer_settings(reading.problems):
            checks.issues.append(Issue(code=IssueCode.SETTINGS_RETIRED, item="Settings", message="An old setting is still in the file"))
        path = settings_path(home)
        if reading.state.state == "missing" and (repair := read_repair(home)) is not None and repair.kind == "copy" and repair.original is None:
            checks.repair(IssueCode.SETTINGS_INVALID, "Settings", f"The settings file is missing. Run {checks.command} install to restore the last good copy.", "install")
        elif reading.state.state == "invalid" and repairable(home, reading.problems):
            checks.repair(IssueCode.SETTINGS_INVALID, "Settings", DAMAGE_HINT, "install")
        else:
            for problem in reading.problems:
                separator = "\n" if "\n" in problem["fix"] else " "
                checks.manual(IssueCode.SETTINGS_INVALID, "Settings", problem["problem"], f"{problem['fix'].rstrip('.')}.{separator}File: {path}")
    return SettingsStatus(settings, tools or [], reading.problems, tools is not None, reading.has_retired_settings)
