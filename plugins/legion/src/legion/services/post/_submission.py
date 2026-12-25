from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from legion.services.post._topic_data import OutsideReceipt, SendReceipt
from legion.services.post._upload import Upload


class Work(Protocol):
    async def __call__[T](self, operation: Callable[[], T]) -> T: ...


@dataclass
class Submission[R: (OutsideReceipt, SendReceipt)]:
    upload: Upload
    receipt: R | None = None
