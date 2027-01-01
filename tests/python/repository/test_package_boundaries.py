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


def test_the_dashboard_plugin_carries_mermaid_with_its_license() -> None:
    host = REPO / "plugins/legion/src/legion/host"
    bundle = (host / "mermaid.min.js").read_bytes()
    assert b"11.17.0" in bundle
    assert b"</script" not in bundle.lower()
    assert (host / "mermaid.LICENSE").read_text(encoding="utf-8").startswith("The MIT License (MIT)")
