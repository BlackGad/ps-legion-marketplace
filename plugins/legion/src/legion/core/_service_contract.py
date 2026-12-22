import os
from pathlib import Path

from legion.core._generated import owner_shell_literal
from legion.core._home import legion_home, resolve_directory, same_path

SERVICE_COMMANDS = ("status", "register", "stop", "unregister")
SERVICE_FOLDER = Path(".legion/service")
CHECK = "check"
CHECK_CURRENT = 0
COMMAND_FAILED = 2
CHECK_REGISTER = 10
CHECK_UNAVAILABLE = 11
SKIP_LOGIN_START = "skip: Legion service login start is unavailable"


def login_fenced() -> bool:
    # The fence is inherited by installed interpreters and detached helpers in tests.
    return os.environ.get("LEGION_TEST_NO_LOGIN_START") == "1"


def register_hint(home: Path) -> str:
    default = same_path(resolve_directory(home), resolve_directory(legion_home(None)))
    option = "" if default else f" --home {owner_shell_literal(str(home))}"
    return f"legion{option} service register"
