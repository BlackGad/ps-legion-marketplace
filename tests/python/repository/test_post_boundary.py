import ast
import json

from conftest import REPO


def test_post_and_its_host_have_no_provider_names() -> None:
    source = REPO / "plugins/legion/src/legion"
    paths = [*(source / "services/post").rglob("*.py"), *(source / "host").rglob("*.py")]
    assert paths
    assert [path.relative_to(source) for path in paths if "telegram" in path.read_text(encoding="utf-8").casefold()] == []


def test_post_imports_use_public_modules() -> None:
    post = "legion.services.post"
    public = {f"{post}.{name}" for name in ("letters", "channels", "skill")}
    source = REPO / "plugins/legion/src/legion"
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
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
                if isinstance(node, ast.ImportFrom) and node.level == 0:
                    module = node.module or ""
                    modules = [module]
                    if module == "legion.services" and any(alias.name == "post" for alias in node.names):
                        modules = [post]
                elif isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                else:
                    continue
                for module in modules:
                    if channel_part and (module == "legion" or module.startswith("legion.")):
                        allowed = module == f"{post}.skill"
                    elif module == post or module.startswith(f"{post}."):
                        allowed = module in public
                    else:
                        continue
                    if not allowed:
                        violations.append(f"{path.relative_to(REPO)}:{node.lineno} {module}")
    assert violations == []
