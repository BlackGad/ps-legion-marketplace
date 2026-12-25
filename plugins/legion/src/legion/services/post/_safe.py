from typing import Protocol


class SafeMissingError(Exception):
    pass


class SafeLockedError(Exception):
    pass


class Safe(Protocol):
    def save(self, reference: str, key: str) -> None: ...
    def read(self, reference: str) -> str | None: ...
    def delete(self, reference: str) -> None: ...  # Deleting an absent key succeeds.


class MissingSafe:
    def save(self, reference: str, key: str) -> None:
        raise SafeMissingError

    def read(self, reference: str) -> str | None:
        raise SafeMissingError

    def delete(self, reference: str) -> None:
        raise SafeMissingError
