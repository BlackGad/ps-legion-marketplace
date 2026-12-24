from typing import Optional

import click


@click.group(help="Check and install the CLI tools legion needs", hidden=True)
def tool() -> None:
    pass


@tool.command("install", help="Show what installing a tool would do; with --yes, install it")
@click.option("--tool", "tool_id", required=True, help="the tool, such as claude, git or uv")
@click.option("--yes", is_flag=True, help="the owner agreed: run the install")
@click.option("--method", type=click.Choice(["winget", "msi", "zip"]), help="Windows only: how to install")
@click.pass_context
def tool_install(context: click.Context, tool_id: str, yes: bool, method: Optional[str]) -> None:
    from legion.services.installation._tool_install import ToolInstaller, ToolInstallError, current_platform

    try:
        context.exit(ToolInstaller(context.meta["session_home"], current_platform(), yes, click.echo).install(tool_id, method))
    except (ToolInstallError, ValueError, OSError) as error:
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(1)
