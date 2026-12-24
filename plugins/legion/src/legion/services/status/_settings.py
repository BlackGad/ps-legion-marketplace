from pathlib import Path
from typing import Literal


from legion.core._home import settings_path
from legion.core._settings_models import (
    PersonalisationSettings,
)
from legion.core._validate import (
    Problem,
    check_text,
    finding,
    read_text,
)

from legion.services.status._models import SettingsState


def read_settings_state(home: Path) -> tuple[SettingsState, PersonalisationSettings | None, list[Problem]]:
    file = settings_path(home)
    settings = None
    state: Literal["ok", "missing", "unreadable", "invalid"] = "ok"
    problems: list[Problem] = []
    try:
        text = read_text(file)
    except FileNotFoundError:
        state = "missing"
    except OSError:
        state = "unreadable"
        problems.append(finding("personalisation.json cannot be read", "Put a readable settings file at this path. Move any directory at that path aside first"))
    except UnicodeError:
        state = "invalid"
        problems.append(finding("personalisation.json has an unreadable text encoding", "Open the file with its original encoding and save it as UTF-8"))
    else:
        settings, problems = check_text(PersonalisationSettings, text, references=False)
        if problems:
            state = "invalid"
    return SettingsState(state=state, path=str(file)), settings, problems
