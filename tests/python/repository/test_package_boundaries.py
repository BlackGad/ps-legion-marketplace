import ast
from pathlib import Path

from conftest import REPO


def imported_modules(path: Path) -> list[str]:
    modules: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules += [f"{node.module}.{alias.name}" for alias in node.names]
    return modules


def test_the_service_the_tools_and_the_reports_do_not_import_the_console_program() -> None:
    source = REPO / "plugins/legion/src/legion"
    paths = [path for package in ("host", "mcp", "reports") for path in (source / package).rglob("*.py")]
    assert paths
    assert [path.relative_to(source) for path in paths if any(f"{module}.".startswith("legion.cli.") for module in imported_modules(path))] == []
