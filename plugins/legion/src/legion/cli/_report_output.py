from collections.abc import Sequence
from typing import TextIO

import click
from pydantic import BaseModel, JsonValue

from legion.reports._answer import Answer, failure
from legion.cli._output_options import color_enabled, terminal_width
from legion.reports._report import Report, ReportError
from legion.console import Lines, Renderer, View
from legion.console._style import HTML_WIDTH
from legion.core._output import error_line


class ReportOutput:
    def __init__(self, stdout: TextIO, stderr: TextIO, *, as_json: bool, no_color: bool, width: int | None, as_html: bool = False) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.as_json = as_json
        self.as_html = as_html
        self.no_color = no_color
        self.width = width

    def show[T: BaseModel | Sequence[BaseModel]](self, report: Report[T]) -> int:
        try:
            reading = report.read()
            view = None if self.as_json else report.view(reading)
        except ReportError as error:
            if self.as_json:
                click.echo(failure("failed", str(error)).model_dump_json(), file=self.stdout)
            else:
                click.echo(error_line(str(error)), file=self.stderr)
            return 1

        if view is not None:
            if reading.messages:
                self._write(View([Lines(reading.messages)]), self.stderr)
            if self.as_html:
                self.stdout.write(Renderer(width=self.width or HTML_WIDTH, color=not self.no_color).html(view))
            else:
                self._write(view, self.stdout)
            if reading.warnings or reading.note:
                self._write(View([Lines(reading.warnings)], note=reading.note), self.stderr)
            return 0

        for message in reading.messages:
            click.echo(message, file=self.stderr)
        data = reading.data
        payload: JsonValue = data.model_dump(mode="json", by_alias=True) if isinstance(data, BaseModel) else [row.model_dump(mode="json", by_alias=True) for row in data]
        click.echo(Answer(ok=True, data=payload, warnings=reading.warnings).model_dump_json(), file=self.stdout)
        if reading.note:
            click.echo(reading.note, file=self.stderr)
        return 0

    @staticmethod
    def page_view[T: BaseModel | Sequence[BaseModel]](report: Report[T]) -> View:
        try:
            reading = report.read()
            view = report.view(reading)
        except ReportError as error:
            return View([Lines([error_line(str(error))])])
        before = [Lines(reading.messages)] if reading.messages else []
        after = [Lines(reading.warnings)] if reading.warnings else []
        return View([*before, *view.pieces, *after], note=reading.note or view.note)

    def _write(self, view: View, stream: TextIO) -> None:
        width = self.width if self.width is not None else terminal_width(stream)
        Renderer(width=width, color=color_enabled(stream, no_color=self.no_color)).write(view, stream)
