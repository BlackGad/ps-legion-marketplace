import sys
from collections.abc import Iterator
from contextlib import contextmanager

from keyring.backend import KeyringBackend
from keyring.errors import KeyringLocked

from legion.services.post.channels import SafeLockedError, SafeMissingError
from legion.services.post.letters import PostError

# Name the system's own safe. Keyring could otherwise pick a plugin that writes a plain file.
if sys.platform == "win32":
    from keyring.backends.Windows import WinVaultKeyring as SystemBackend
elif sys.platform == "darwin":
    from keyring.backends.macOS import Keyring as SystemBackend
else:
    from keyring.backends.SecretService import Keyring as SystemBackend

USER = "legion"


@contextmanager
def safe_errors(*, writing: bool = False) -> Iterator[None]:
    try:
        yield
    except KeyringLocked:
        raise SafeLockedError from None
    except Exception:
        if writing:
            raise PostError("The safe did not accept the key.") from None
        raise SafeMissingError from None


class SystemSafe:
    # Credential Manager, Keychain or Secret Service.

    def __init__(self, backend: KeyringBackend | None = None) -> None:
        self.backend: KeyringBackend = backend or SystemBackend()

    @staticmethod
    def name(reference: str) -> str:
        return f"Legion channel {reference}"

    def save(self, reference: str, key: str) -> None:
        with safe_errors(writing=True):
            self.backend.set_password(self.name(reference), USER, key)

    def read(self, reference: str) -> str | None:
        with safe_errors():
            return self.backend.get_password(self.name(reference), USER)

    def delete(self, reference: str) -> None:
        with safe_errors():
            if self.backend.get_password(self.name(reference), USER) is not None:
                self.backend.delete_password(self.name(reference), USER)
