import os
import subprocess
import sys

import pytest
from keyring.backend import KeyringBackend
from keyring.errors import InitError, KeyringLocked, PasswordDeleteError
from legion.host._system_safe import SystemSafe
from legion.services.post.channels import SafeLockedError, SafeMissingError
from legion.services.post.letters import PostError


if sys.platform != "win32":
    import pwd


class Backend(KeyringBackend):
    def __init__(self) -> None:
        super().__init__()
        self.saved: dict[tuple[str, str], str] = {}
        self.fault: Exception | None = None

    def get_password(self, service: str, username: str) -> str | None:
        if self.fault:
            raise self.fault
        return self.saved.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        if self.fault:
            raise self.fault
        self.saved[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self.saved:
            raise PasswordDeleteError
        del self.saved[service, username]


def test_keys_do_not_touch_each_other_and_an_absent_key_deletes() -> None:
    safe = SystemSafe(Backend())
    safe.save("one", "first")
    safe.save("two", "second")
    safe.delete("one")
    safe.delete("one")
    assert safe.read("one") is None
    assert safe.read("two") == "second"


@pytest.mark.parametrize(("fault", "expected"), [(KeyringLocked("secret"), SafeLockedError), (InitError("secret"), SafeMissingError), (OSError("secret"), SafeMissingError)])
def test_a_locked_and_a_missing_safe_are_told_apart(fault: Exception, expected: type[Exception]) -> None:
    backend = Backend()
    backend.fault = fault
    safe = SystemSafe(backend)
    for action in (lambda: safe.read("one"), lambda: safe.delete("one")):
        with pytest.raises(expected) as caught:
            action()
        assert "secret" not in str(caught.value)


def test_a_failed_write_says_the_safe_refused_the_key() -> None:
    backend = Backend()
    safe = SystemSafe(backend)
    backend.fault = OSError("provider details")
    with pytest.raises(PostError, match=r"^The safe did not accept the key\.$"):
        safe.save("one", "key")


_USE_THE_SAFE = """
from uuid import uuid4

from legion.host._system_safe import SystemSafe

safe = SystemSafe()
reference = uuid4().hex
assert safe.read(reference) is None
try:
    safe.save(reference, "42:made-up_Key")
    assert safe.read(reference) == "42:made-up_Key"
finally:
    safe.delete(reference)
assert safe.read(reference) is None
"""


@pytest.mark.integration
@pytest.mark.skipif(not os.environ.get("CI"), reason="uses the safe of this computer")
def test_the_safe_of_the_system() -> None:
    # The tests change the home folder. A Mac finds its keychain only in the real one, and otherwise opens a window.
    environment = {**os.environ, "HOME": pwd.getpwuid(os.getuid()).pw_dir} if sys.platform != "win32" else None
    result = subprocess.run([sys.executable, "-c", _USE_THE_SAFE], check=False, env=environment, capture_output=True, text=True, timeout=60)
    if sys.platform.startswith("linux"):
        assert "SafeMissingError" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
