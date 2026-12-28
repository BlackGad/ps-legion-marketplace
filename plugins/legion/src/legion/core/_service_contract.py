import os
import sys
from pathlib import Path

from legion.core._generated import legion_hint

SHUTDOWN_SECONDS = 3
SERVICE_COMMANDS = ("status", "register", "stop", "unregister")
SERVICE_FOLDER = Path(".legion/service")
SERVICE_STATE_FILE = "state.json"
LOOPBACK = "127.0.0.1"
MIN_SERVICE_PORT = 1024
MAX_SERVICE_PORT = 65535
CHECK = "check"
CHECK_CURRENT = 0
COMMAND_FAILED = 2
CHECK_REGISTER = 10
CHECK_UNAVAILABLE = 11
SKIP_LOGIN_START = "skip: Legion service login start is unavailable"
MANUAL_RESTART = "Stop the Legion service in its terminal and start it again using the installed command."


def installed_command() -> bool:
    return (Path(sys.prefix) / "uv-receipt.toml").is_file()


def login_fenced() -> bool:
    # The fence is inherited by installed interpreters and detached helpers in tests.
    return os.environ.get("LEGION_TEST_NO_LOGIN_START") == "1"


def register_hint(home: Path) -> str:
    return f"{legion_hint(home)} service register"
