from typing import Literal, NoReturn, TypedDict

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


def emit_answer(context: click.Context, answer: Answer) -> NoReturn:
    # Prints the answer and exits: 0 for success, 2 for usage and 1 for any other failure.
    click.echo(answer.model_dump_json())
    if answer.error is None:
        context.exit(0)
    context.exit(2 if answer.error["code"] == "usage" else 1)


def print_answer(data: JsonValue = None, *, warnings: list[str] | None = None) -> None:
    click.echo(Answer(ok=True, data=data, warnings=warnings or [], error=None).model_dump_json())


def exit_with_error(context: click.Context, message: str, *, warnings: list[str] | None = None, code: Literal["failed", "refused", "usage"] = "failed") -> NoReturn:
    emit_answer(context, Answer(ok=False, data=None, warnings=warnings or [], error={"code": code, "message": message}))
