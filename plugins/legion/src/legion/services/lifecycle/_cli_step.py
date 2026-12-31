# The step that installs a missing coding CLI.

from functools import partial
from pathlib import Path

from legion.core._apply import Say, Step
from legion.core._settings_models import CatalogTool
from legion.services.installation import _tool_install
from legion.services.lifecycle import _targets
from legion.services.lifecycle._errors import LifecycleError
from legion.services.lifecycle._saved_path import add_saved_folders


def cli_step(home: Path, entry: CatalogTool, *, show_result: bool = True) -> Step:
    hints = ", ".join(_tool_install.install_hints(entry.id, _tool_install.current_platform()))
    return Step(f"Install {entry.id} ({hints})", entry.id, home, partial(_install_cli, home, entry), show_result=show_result)


def _install_cli(home: Path, entry: CatalogTool, say: Say) -> str:
    installer = _tool_install.ToolInstaller(home, _tool_install.current_platform(), True, say)
    if installer.install(entry.id) != 0:
        raise LifecycleError(f"{entry.id} install failed")
    add_saved_folders()
    if _targets.account_command(home, entry, None) is None:
        raise LifecycleError(f"{entry.id} is still missing from PATH. Open a new terminal, then run legion install again")
    return "available"
