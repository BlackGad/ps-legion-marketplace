import ast
from hashlib import sha256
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


# swagger-ui-dist 5.36.0 (Apache-2.0) and redoc 2.5.4 (MIT), unchanged.
API_PAGE_LIBRARIES = {
    "swagger-ui-bundle.js": "b164c5a22535e40dae08c00271674a67e437ec195098c55fcedf8ffac7ac3c88",
    "swagger-ui-bundle.js.LICENSE.txt": "37eb6e7e59aed57b2c1acf076574b818ea07b74265717e0bd67b59e0baf9abbb",
    "swagger-ui.css": "7eb9f5a125e4bc9b3f0b71869b66d1a3d7c501f972f53d44ef91c2ae6c5bda5e",
    "swagger-ui.LICENSE": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
    "swagger-ui.NOTICE": "0d20d1adef18aee3f40dd258172155521ce702ac445cb5f7b7d60ed32dad2fb2",
    "redoc.standalone.js": "dcaf76612bc4a3fbcc923a8966dee2f6146a5f32e5ce1b6f02dd60cbbf89500b",
    "redoc.standalone.js.LICENSE.txt": "eed602ec32e00b2b9df1984fbcc26a687b1b3193ec01961389c4b8439e6edf73",
    "redoc.LICENSE": "d3026d549cf68ab7355bcfa85877bf8f845b3334a7efbfdc63936432fb34ff0e",
}


def test_the_plugin_carries_swagger_and_redoc_unchanged_with_their_licenses() -> None:
    host = REPO / "plugins/legion/src/legion/host"
    assert {name: sha256((host / name).read_bytes()).hexdigest() for name in API_PAGE_LIBRARIES} == API_PAGE_LIBRARIES
