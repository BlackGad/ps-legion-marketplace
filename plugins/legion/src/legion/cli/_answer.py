from typing import NoReturn

import click
from pydantic import JsonValue

from legion.reports._answer import Answer, ErrorCode, failure


def emit_answer(context: click.Context, answer: Answer) -> NoReturn:
    # Prints the answer and exits: 0 for success, 2 for usage and 1 for any other failure.
    click.echo(answer.model_dump_json())
    if answer.error is None:
        context.exit(0)
    context.exit(2 if answer.error["code"] == "usage" else 1)


def print_answer(data: JsonValue = None, *, warnings: list[str] | None = None) -> None:
    click.echo(Answer(ok=True, data=data, warnings=warnings or []).model_dump_json())


def exit_with_error(context: click.Context, message: str, *, warnings: list[str] | None = None, code: ErrorCode = "failed") -> NoReturn:
    emit_answer(context, failure(code, message, warnings))
