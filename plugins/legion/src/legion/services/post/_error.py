from typing import Literal


# A refusal message safe to present to the caller.
class PostError(ValueError):
    def __init__(self, message: str, *, code: Literal["invalid", "missing", "conflict", "oversized", "unavailable"] = "invalid") -> None:
        super().__init__(message)
        self.code = code
