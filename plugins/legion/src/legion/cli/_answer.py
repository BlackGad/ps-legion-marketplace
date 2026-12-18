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


def print_answer(data: JsonValue = None, *, warnings: list[str] | None = None) -> None:
    click.echo(Answer(ok=True, data=data, warnings=warnings or [], error=None).model_dump_json())


def exit_with_error(context: click.Context, message: str, *, warnings: list[str] | None = None, code: Literal["failed", "refused", "usage"] = "failed") -> NoReturn:
    # Prints the failure answer and exits: 2 for usage, 1 otherwise.
    click.echo(Answer(ok=False, data=None, warnings=warnings or [], error={"code": code, "message": message}).model_dump_json())
    context.exit(2 if code == "usage" else 1)
