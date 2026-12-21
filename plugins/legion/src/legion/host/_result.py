from dataclasses import dataclass


@dataclass(frozen=True)
class Result:
    code: int
    message: str


STOPPED = Result(code=0, message="Legion service stopped")
ALREADY_STOPPED = Result(code=0, message="skip: Legion service (already stopped)")
