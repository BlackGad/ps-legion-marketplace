import os
import sys
from uuid import uuid4

import pytest
from keyring.backend import KeyringBackend
from keyring.errors import InitError, KeyringLocked, PasswordDeleteError
from legion.services.post._safe import SafeLockedError, SafeMissingError
from legion.services.post._system_safe import SystemSafe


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
    for action in (lambda: safe.save("one", "key"), lambda: safe.read("one"), lambda: safe.delete("one")):
        with pytest.raises(expected) as caught:
            action()
        assert "secret" not in str(caught.value)


@pytest.mark.integration
@pytest.mark.skipif(not os.environ.get("CI"), reason="uses the safe of this computer")
def test_the_safe_of_the_system() -> None:
    safe = SystemSafe()
    reference = uuid4().hex
    if sys.platform.startswith("linux"):
        with pytest.raises(SafeMissingError):
            safe.read(reference)
        return
    try:
        assert safe.read(reference) is None
        safe.save(reference, "42:made-up_Key")
        assert safe.read(reference) == "42:made-up_Key"
    finally:
        safe.delete(reference)
    assert safe.read(reference) is None
