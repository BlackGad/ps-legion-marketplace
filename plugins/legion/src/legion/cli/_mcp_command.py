import json
import os
import sys
from pathlib import Path

import click

from legion.core import _files
from legion.cli._command_context import select_home
from legion.mcp._bridge import (
    MEMBER_BRIDGE_REFUSAL,
    JsonObject,
    assign,
    parse_path,
)


_MCP_USAGE = "legion mcp [TOOL] [-p PATH VALUE]... [--input FILE|-]"


@click.command(
    "mcp",
    add_help_option=False,
    help="Serve Legion's MCP tools over stdio, or call one tool from the shell. Successful overseer answers are text. Other answers are JSON.",
    short_help="Call a Legion tool from the shell or run the MCP server",
)
@click.argument("tool", required=False)
@click.option("--help", "show_help", is_flag=True, help="List the tools, or with a tool name show its description and input schema.")
@click.option("-p", "assignments", nargs=2, multiple=True, metavar="PATH VALUE", help="Set one argument, for example -p action list. Repeat for more.")
@click.option("--input", "input_source", metavar="FILE|-", help="Read all arguments as one JSON object from a file or standard input.")
@click.pass_context
def mcp_command(context: click.Context, tool: str | None, show_help: bool, assignments: tuple[tuple[str, str], ...], input_source: str | None) -> None:
    from legion.core._launch_record import is_member

    if is_member(os.environ):
        from legion.cli._answer import exit_with_error

        if not show_help and (tool is not None or assignments or input_source is not None):
            exit_with_error(context, MEMBER_BRIDGE_REFUSAL, code="refused")
        raise click.ClickException(MEMBER_BRIDGE_REFUSAL)
    import anyio

    from legion.cli._answer import emit_answer, exit_with_error

    calling = tool is not None and not show_help
    select_home(context, as_json=calling, repair=calling)
    try:
        from legion.mcp.server import call
        from legion.mcp.server import main as serve
    except ModuleNotFoundError as error:
        if error.name != "mcp":
            raise
        message = "MCP dependencies are missing; run legion install."
        if calling:
            exit_with_error(context, message)
        click.echo(message, err=True)
        context.exit(1)
    if show_help:
        for line in _mcp_help(context, context.meta["session_home"], tool):
            click.echo(line)
        return
    if tool is None:
        if assignments or input_source is not None:
            exit_with_error(context, f"name a tool: {_MCP_USAGE}", code="usage")
        context.exit(serve(context.meta["session_home"]))
    if assignments and input_source is not None:
        exit_with_error(context, "use either -p or --input, not both", code="usage")

    def arguments(schema: JsonObject) -> JsonObject:
        if input_source is not None:
            return _read_input(input_source)
        result: JsonObject = {}
        for path, text in assignments:
            assign(schema, parse_path(path), text, result)
        return result

    answer = anyio.run(call, context.meta["session_home"], tool, arguments, lambda message: click.echo(message, err=True))
    if tool == "overseer" and answer.ok:
        click.echo(answer.data)
        context.exit(0)
    emit_answer(context, answer)


def _read_input(source: str) -> JsonObject:
    try:
        data = sys.stdin.buffer.read() if source == "-" else _files.read_bytes(Path(source))
        text = data.decode("utf-8")
    except OSError as error:
        raise ValueError(f"cannot read the input: {error}") from None
    except UnicodeDecodeError:
        raise ValueError("the input is not JSON: it must be UTF-8") from None
    try:
        value = json.loads(text)
    except ValueError as error:
        raise ValueError(f"the input is not JSON: {error}") from None
    if isinstance(value, dict):
        return value
    raise ValueError("the input must be one JSON object")


def _mcp_help(context: click.Context, home: Path, tool: str | None) -> list[str]:
    import anyio

    from legion.cli._answer import exit_with_error
    from legion.mcp.server import build

    tools = {item.name: item for item in anyio.run(build(home).list_tools)}
    if tool is None:
        rows = [f"  {name}  {item.description.split('. ')[0].rstrip('.')}" for name, item in tools.items() if item.description]
        return [f"Usage: {_MCP_USAGE}", "", "Without a tool, serve MCP over stdio. Tool calls print JSON, with text for successful overseer answers.", "", "Tools:", *rows]
    if tool not in tools:
        exit_with_error(context, f"unknown tool {tool!r}; run legion mcp --help", code="usage")
    return [tool, "", tools[tool].description or "", "", "Input schema:", json.dumps(tools[tool].inputSchema, indent=2)]
