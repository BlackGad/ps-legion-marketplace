from typing import Literal, TypedDict

from pydantic import BaseModel, JsonValue

ErrorCode = Literal["failed", "refused", "usage"]


class AnswerError(TypedDict):
    code: ErrorCode
    message: str


class Answer(BaseModel):
    ok: bool
    data: JsonValue = None
    warnings: list[str] = []
    error: AnswerError | None = None


def failure(code: ErrorCode, message: str, warnings: list[str] | None = None) -> Answer:
    return Answer(ok=False, warnings=warnings or [], error={"code": code, "message": message})
