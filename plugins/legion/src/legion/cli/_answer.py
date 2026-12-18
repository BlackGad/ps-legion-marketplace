from typing import Literal, TypedDict

import click
from pydantic import BaseModel, JsonValue


class AnswerError(TypedDict):
    code: Literal["failed", "refused", "usage"]
    message: str


class Answer(BaseModel):
    ok: bool
    data: JsonValue
    warnings: list[str]
    error: AnswerError | None


def print_answer(context: click.Context, data: JsonValue = None, *, warnings: list[str] | None = None, error: str | None = None) -> None:
    problem: AnswerError | None = {"code": "failed", "message": error} if error is not None else None
    click.echo(Answer(ok=problem is None, data=data, warnings=warnings or [], error=problem).model_dump_json())
    if problem is not None:
        context.exit(1)
