from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from legion.console import View
    from pydantic import BaseModel


@dataclass(frozen=True)
class Reading[T: BaseModel | Sequence[BaseModel]]:
    data: T
    messages: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    note: str = ""


class Report[T: BaseModel | Sequence[BaseModel]](Protocol):
    def read(self) -> Reading[T]: ...

    def view(self, reading: Reading[T]) -> View: ...


class ReportError(Exception):
    pass


@contextmanager
def report_errors(*errors: type[Exception]) -> Iterator[None]:
    try:
        yield
    except errors as error:
        raise ReportError(str(error)) from error
