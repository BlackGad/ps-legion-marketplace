import ast
import json
from importlib.util import resolve_name

from conftest import REPO

POST = "legion.services.post"


def imported_modules(node: ast.Import | ast.ImportFrom, package: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    module = node.module or ""
    if node.level:
        if not package:
            return []
        module = resolve_name("." * node.level + module, package)
    if module == "legion.services" and any(alias.name == "post" for alias in node.names):
        return [POST]
    return [module]


def test_post_and_its_host_have_no_provider_names() -> None:
    source = REPO / "plugins/legion/src/legion"
    paths = [*(source / "services/post").rglob("*.py"), *(source / "host").rglob("*.py")]
    assert paths
    assert [path.relative_to(source) for path in paths if "telegram" in path.read_text(encoding="utf-8").casefold()] == []


def test_post_imports_use_public_modules() -> None:
    source = REPO / "plugins/legion/src/legion"
    public: dict[str, set[str]] = {}
    for name in ("letters", "channels", "skill"):
        tree = ast.parse((source / "services/post" / f"{name}.py").read_text(encoding="utf-8"))
        exports = next(node.value for node in tree.body if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets))
        public[f"{POST}.{name}"] = set(ast.literal_eval(exports))
    skills = REPO / "plugins/legion/skills"
    channel_parts = set(skills.glob("*/channel"))
    for descriptor in skills.glob("*/channel.json"):
        part = json.loads(descriptor.read_text(encoding="utf-8")).get("part")
        if part:
            channel_parts.add(descriptor.parent / part)
    violations = []
    for root in (source, skills, REPO / "tests", REPO / "tools"):
        for path in root.rglob("*.py"):
            if path.is_relative_to(source / "services/post"):
                continue
            channel_part = any(path.is_relative_to(folder) for folder in channel_parts)
            package = ".".join(path.parent.relative_to(source.parent).parts) if path.is_relative_to(source) else ""
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
                if not isinstance(node, (ast.Import, ast.ImportFrom)):
                    continue
                for module in imported_modules(node, package):
                    if channel_part and (module == "legion" or module.startswith("legion.")):
                        allowed = module == f"{POST}.skill"
                    elif module == POST or module.startswith(f"{POST}."):
                        allowed = module in public
                    else:
                        continue
                    if not allowed:
                        violations.append(f"{path.relative_to(REPO)}:{node.lineno} {module}")
                    elif isinstance(node, ast.ImportFrom):
                        violations.extend(f"{path.relative_to(REPO)}:{node.lineno} {module}.{alias.name}" for alias in node.names if alias.name not in public[module])
    assert violations == []
