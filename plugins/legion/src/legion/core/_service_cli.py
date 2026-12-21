import os

SERVICE_COMMANDS = ("status", "register", "stop", "unregister")
LOGIN_ENABLED = "Start at login: enabled"


def login_fenced() -> bool:
    return os.environ.get("LEGION_TEST_NO_LOGIN_START") == "1"
