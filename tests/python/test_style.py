import ast
import io
import os
import tokenize
import subprocess
import sys
from pathlib import Path

import pytest

from legion.hook import _hook

REPO = Path(__file__).resolve().parents[2]
SOURCE = REPO / "plugins/legion/src"
HOOKS = REPO / "plugins/legion/hooks"
SKILLS = REPO / "plugins/legion/skills"


def test_no_dict_any_in_src() -> None:
    untyped_mappings = {f"{name}[str, Any]" for name in ("dict", "Dict", "Mapping", "MutableMapping")}
    for path in SOURCE.rglob("*.py"):
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        for node in ast.walk(ast.parse("\n".join(lines), filename=str(path))):
            if isinstance(node, ast.Subscript) and ast.unparse(node) in untyped_mappings:
                assert any("Hand-built, reason:" in line for line in lines[max(0, node.lineno - 2) : node.lineno]), f"{path.relative_to(REPO)}:{node.lineno}"


def test_mcp_sdk_imports_stay_in_mcp_package() -> None:
    for path in SOURCE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            if any(name == "mcp" or name.startswith("mcp.") for name in names):
                assert path.is_relative_to(SOURCE / "legion/mcp"), path


def test_no_private_name_is_used_from_another_module() -> None:
    def is_module(name: str) -> bool:
        path = SOURCE / name.replace(".", "/")
        return path.is_dir() or path.with_suffix(".py").is_file()

    found: list[str] = []
    for path in [*SOURCE.rglob("*.py"), *SKILLS.rglob("*.py")]:
        nodes = list(ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))))
        modules: set[str] = set()
        used: list[tuple[int, str]] = []
        for node in nodes:
            if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "legion":
                for alias in node.names:
                    if is_module(f"{node.module}.{alias.name}"):
                        modules.add(alias.asname or alias.name)
                    elif alias.name.startswith("_"):
                        used.append((node.lineno, alias.name))
        for node in nodes:
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in modules and node.attr.startswith("_") and not node.attr.startswith("__"):
                used.append((node.lineno, f"{node.value.id}.{node.attr}"))
        found.extend(f"{path.relative_to(REPO).as_posix()}:{line}: {name}" for line, name in used)
    assert found == []


# -I -S: no site-packages and no user site, so the shipped entry script and its imports see only the standard library and the plugin source.
def test_session_start_script_runs_with_standard_library_only(tmp_path: Path) -> None:
    environment = {"LEGION_ROLE": "member", "LEGION_TASK": "task.md", "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
    result = subprocess.run([sys.executable, "-I", "-S", str(HOOKS / "session_start.py"), "--format", "text"], capture_output=True, text=True, check=False, cwd=tmp_path, env=environment, input="")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == _hook.MEMBER


def test_hook_and_cli_import_no_mcp() -> None:
    script = "import sys, legion.cli, legion.hook\nassert not any(name == 'mcp' or name.startswith('mcp.') for name in sys.modules)"
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_python_files_have_no_inline_suppressions() -> None:
    # Worker sign-in imports limits lazily because account commands import worker setup.
    worker_setup = SOURCE / "legion/services/workers/_setup.py"
    signin_imports = {
        "from legion.services.limits import check_login, login_refusal",
        "from legion.services.limits._pool import forget_identity",
    }
    for path in [*SOURCE.rglob("*.py"), *HOOKS.rglob("*.py"), *(REPO / "tests/python").rglob("*.py")]:
        comments = (token for token in tokenize.generate_tokens(io.StringIO(path.read_text(encoding="utf-8-sig")).readline) if token.type == tokenize.COMMENT)
        for token in comments:
            if path == worker_setup and token.string == "# noqa: PLC0415" and token.line[: token.start[1]].strip() in signin_imports:
                continue
            for suppression in ("noqa", "type: ignore", "pyright: ignore"):
                assert suppression not in token.string, f"{path.relative_to(REPO)}:{token.start[0]}"


# The autouse fence shares the test's monkeypatch, so undo() would also lift the fence; use pytest.MonkeyPatch.context().
def test_tests_never_undo_the_shared_monkeypatch() -> None:
    for path in (REPO / "tests/python").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "undo" and isinstance(node.func.value, ast.Name) and node.func.value.id == "monkeypatch":
                pytest.fail(f"{path.relative_to(REPO).as_posix()}:{node.lineno}: monkeypatch.undo() also undoes the fence")


@pytest.mark.parametrize("path", sorted([*SOURCE.rglob("*.py"), *HOOKS.glob("*.py"), *(REPO / "tests/python").rglob("*.py")]), ids=lambda path: path.relative_to(REPO).as_posix())
def test_no_docstrings(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(node) is not None:
            pytest.fail(f"{path.relative_to(REPO).as_posix()}:{node.body[0].lineno}: docstrings are forbidden; use a comment")


def test_long_imports_are_parenthesized() -> None:
    for folder in (SOURCE, HOOKS, REPO / "tests/python", REPO / "tests/integration"):
        for path in folder.rglob("*.py"):
            source = path.read_text(encoding="utf-8-sig")
            for node in ast.walk(ast.parse(source, filename=str(path))):
                if isinstance(node, ast.Import) and len(node.names) > 3:
                    raise AssertionError(f"{path.relative_to(REPO)}:{node.lineno} import of more than three names; split it into one import per line")
                if isinstance(node, ast.ImportFrom) and len(node.names) > 3:
                    assert "(" in (ast.get_source_segment(source, node) or ""), f"{path.relative_to(REPO)}:{node.lineno}"


# Path.replace takes one argument (str.replace takes two). A call on a module such as `_files` or `_validate` is not a path's.
def test_files_are_read_and_changed_through_the_file_component() -> None:
    # The handover also runs as a script without Legion installed.
    exempt = {"_files.py", "_handover.py"}
    direct = {"read_text", "read_bytes", "write_text", "write_bytes", "unlink", "rmdir", "rename", "replace"}
    for path in SOURCE.rglob("*.py"):
        if path.name in exempt:
            continue
        source = path.read_text(encoding="utf-8-sig")
        lines = source.splitlines()
        for node in ast.walk(ast.parse(source, filename=str(path))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            name, receiver = node.func.attr, node.func.value
            if isinstance(receiver, ast.Name) and receiver.id.startswith("_"):
                continue
            if name == "replace" and ast.unparse(receiver) != "os" and (len(node.args) != 1 or node.keywords):
                continue
            temporary = name in ("mkstemp", "NamedTemporaryFile")
            reason = any("# file-ok: " in line for line in lines[node.lineno - 1 : node.end_lineno])
            if temporary or (name in direct and not reason):
                pytest.fail(f"{path.relative_to(REPO).as_posix()}:{node.lineno}: use core/_files.py, or give the reason in a `# file-ok:` comment")
