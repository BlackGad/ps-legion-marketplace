import ast
from pathlib import Path

import click
from legion import cli

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "plugins/legion/src/legion"


def test_runtime_modules_live_in_packages() -> None:
    assert sorted(path.name for path in PACKAGE.glob("_*.py")) == ["__init__.py"]
    assert (PACKAGE / "cli/__init__.py").is_file()
    assert (PACKAGE / "hook/__init__.py").is_file()
    assert (PACKAGE / "services/lifecycle/_install_plan.py").is_file()
    assert not (PACKAGE / "services/installation/installer/__init__.py").exists()
    assert (PACKAGE / "services/installation/_uv_tool.py").is_file()
    assert (PACKAGE / "core/_stop_event.py").is_file()


def test_the_hidden_refresh_command_is_gone() -> None:
    assert cli.main.get_command(click.Context(cli.main), "refresh") is None


def test_services_are_grouped_by_area() -> None:
    services = PACKAGE / "services"
    assert sorted(path.name for path in services.glob("*.py")) == ["__init__.py"]
    for area in ("accounts", "installation", "lifecycle", "repository", "channels", "foundry", "limits", "status", "guardians", "sessions"):
        assert (services / area / "__init__.py").is_file()


def _imported_names(tree: ast.AST) -> list[str]:
    names = [f"{node.module}.{alias.name}" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module for alias in node.names]
    return names + [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]


def test_core_services_and_console_import_only_lower_layers() -> None:
    entry_points = ("legion.cli", "legion.hook", "legion.host", "legion.mcp")
    below_console = ("legion.services", *entry_points)
    for layer, forbidden in (
        ("core", ("legion.console", "legion.reports", *below_console)),
        ("services", ("legion.console", "legion.reports", *entry_points)),
        ("console", below_console),
    ):
        for source in (PACKAGE / layer).rglob("*.py"):
            tree = ast.parse(source.read_text(encoding="utf-8"))
            imported = _imported_names(tree)
            imported += [
                node.args[0].value
                for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "import_module"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ]
            assert not any(name == prefix or name.startswith(prefix + ".") for name in imported for prefix in forbidden), source


def test_mcp_takes_nothing_from_the_command_line_entry_point() -> None:
    for source in (PACKAGE / "mcp").rglob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        assert "legion.cli" not in _imported_names(tree), source
        assert not any(isinstance(node, ast.ImportFrom) and node.module == "legion.cli" for node in ast.walk(tree)), source


def test_one_file_reaches_into_the_private_parts_of_fastmcp() -> None:
    reaching = set()
    for source in PACKAGE.rglob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        if any(isinstance(node, ast.Attribute) and node.attr in ("_mcp_server", "_tool_manager") for node in ast.walk(tree)):
            reaching.add(source.relative_to(PACKAGE).as_posix())
    assert reaching == {"mcp/_fastmcp.py"}


def test_console_target_uses_cli_package() -> None:
    project = (ROOT / "plugins/legion/pyproject.toml").read_text(encoding="utf-8")
    assert 'legion = "legion.cli:main"' in project


def test_tests_hold_no_powershell_scripts() -> None:
    assert not list((ROOT / "tests").rglob("*.ps1"))
