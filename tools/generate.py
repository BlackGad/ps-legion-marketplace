# From the repository root: uv run --project plugins/legion python tools/generate.py

import json
import re
import runpy
from pathlib import Path
from typing import Optional

import click
from pydantic import BaseModel
from pydantic_core import from_json

from legion.core import _schemas
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe
from legion.core._plugin import skill_file
from legion.core._settings_models import (
    HelpersCatalog,
    ToolDescriptor,
    ToolsCatalog,
)
from legion.core._validate import read_text
from legion.services.post.channels import Kind, channel_fields

PLUGIN_ROOT = Path(__file__).resolve().parents[1] / "plugins" / "legion"
MAINTENANCE_TOOLS = {
    "check.py": "Run Ruff, Pyright and the unit tests.",
    "check_signoff.py": "Check commit sign-offs on a fork pull request.",
    "flaky.py": "Find flaky tests and other failures from GitHub Actions JUnit artifacts.",
    "generate.py": "Regenerate the tools indexes, native hooks, editor schemas and bootstrap copies.",
}
WIKI = {
    "marketplace": "llm-wiki",
    "pluginId": "wiki@llm-wiki",
    "source": "nvk/llm-wiki",
    "tag": "v1.0.0",
    "commit": "35d37c5591c7585643196333edd83922e7bbc757",
}


def _check_skill(path: Path, kind: str, skill_id: str) -> None:
    if path.parent.name != f"legion-{skill_id}":
        raise ValueError(f"{kind} id '{skill_id}' does not match its skill directory: {path}")
    if not (path.parent / "SKILL.md").is_file():
        raise ValueError(f"{kind} '{skill_id}' requires SKILL.md: {path}")


def _check_helpers(path: Path, tools: dict[str, ToolDescriptor]) -> None:
    try:
        helpers = HelpersCatalog.model_validate_json(read_text(path)).root
    except ValueError as error:
        raise ValueError(f"invalid helper recipes '{path}': {error}") from error
    for helper_id in helpers:
        if helper_id in tools:
            raise ValueError(f"helper/tool id collision '{helper_id}': {path}")
    recipes = {**helpers, **{tool.id: tool.install for tool in tools.values()}}
    for recipe_id, recipe in recipes.items():
        for platform in (recipe.macos, recipe.linux):
            for need in platform.needs:
                if need not in helpers:
                    raise ValueError(f"unknown helper prerequisite '{need}' for '{recipe_id}'")
            if platform.needs and recipe_id in helpers:
                raise ValueError(f"helper '{recipe_id}' cannot have prerequisites")


def _descriptor_paths(skills: Path, file_name: str) -> list[Path]:
    return sorted((path for path in skills.glob(f"legion-*/{file_name}") if path.is_file()), key=lambda path: path.parent.name)


def render_tools_index(skills: Path) -> str:
    if not skills.is_dir():
        raise ValueError(f"missing skills directory: {skills}")
    tools: dict[str, ToolDescriptor] = {}
    entries: dict[str, dict[str, object]] = {}
    skill_error: Optional[ValueError] = None
    for path in _descriptor_paths(skills, "tool.json"):
        try:
            if not all(owner_path_safe(file, skills.parent) for file in (path, path.with_name("SKILL.md"))):
                raise ValueError("linked tool skill")
            source = from_json(read_text(path))
            tool = ToolDescriptor.model_validate(source)
        except ValueError as error:
            raise ValueError(f"invalid tool descriptor '{path}': {error}") from error
        if tool.id in tools:
            raise ValueError(f"duplicate tool id '{tool.id}': {path}")
        tools[tool.id] = tool
        entries[tool.id] = {
            "id": tool.id,
            "command": tool.command,
            "configEnv": tool.config_env,
            "plugin": source.get("plugin"),
            "hooks": tool.hooks.model_dump(include={"hint", "approval_manifest"}, exclude_none=True, by_alias=True),
            "installHint": tool.install.hint,
        }
        # Descriptor errors (including duplicate IDs) take precedence over skill layout errors.
        if skill_error is None:
            try:
                _check_skill(path, "tool", tool.id)
            except ValueError as error:
                skill_error = error
    if skill_error is not None:
        raise skill_error
    _check_helpers(skills.parent / "helpers.json", tools)

    data = {"schemaVersion": 1, "wiki": WIKI, "tools": [entries[tool_id] for tool_id in sorted(entries) if tools[tool_id].plugin]}
    ToolsCatalog.model_validate(data)
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _native_outputs(plugin: Path, catalog: bytes) -> dict[Path, bytes | None]:
    hooks = plugin / "hooks"
    copies: dict[Path, bytes | None] = dict.fromkeys(sorted(hooks.glob("*.json")))
    for tool in from_json(catalog)["tools"]:
        root_env = tool["plugin"].get("rootEnv")
        templates = plugin / "skills" / f"legion-{tool['id']}" / "hooks"
        for template in sorted([*templates.glob("*.json"), *templates.glob("*.py")]):
            output = hooks / template.name
            if not re.fullmatch(r"[a-z][a-z0-9-]*\.(json|py)", template.name) or copies.get(output) is not None or not owner_path_safe(template, plugin):
                raise ValueError(f"invalid or duplicate hook template: {template}")
            body = template.read_bytes()
            # A backslash in a Windows hook path is doubled in the JSON template.
            for match in re.findall(rb"\$\{?(?:env:)?([A-Za-z_][A-Za-z0-9_]*)\}?(?:/|\\\\)hooks(?:/|\\\\)", body):
                variable = match.decode("ascii")
                if variable != root_env:
                    raise ValueError(f"{template.name} uses {variable} as the plugin root. Make it match plugin.rootEnv in tool.json ({root_env or 'unset'}).")
            copies[output] = body
        extensions = templates.with_name("extensions")
        for template in sorted(extensions.glob("*/extension.mjs")):
            output = plugin / "extensions" / template.relative_to(extensions)
            if output in copies or not owner_path_safe(template, plugin):
                raise ValueError(f"invalid or duplicate extension template: {template}")
            copies[output] = template.read_bytes()
    if any(not owner_path_safe(path, plugin) or (path.exists() and not path.is_file()) for path in copies):
        raise ValueError("invalid path in hook outputs")
    return copies


def _options_schemas(skills: Path) -> dict[Path, bytes]:
    outputs: dict[Path, bytes] = {}
    for descriptor in _descriptor_paths(skills, "tool.json"):
        tool = ToolDescriptor.model_validate_json(read_text(descriptor))
        folder = descriptor.parent
        for role, model in ((tool.member, "MemberOptions"), (tool.overseer, "OverseerOptions")):
            if role is None:
                continue
            script = skill_file(folder, role.script)
            output = folder / role.options
            schema = _options_schema(skills, outputs, descriptor, script, output, model)
            for name, field in schema["properties"].items():
                default = field.get("default")
                if not ((field.get("type") == "boolean" and isinstance(default, bool)) or (field.get("type") == "string" and isinstance(default, str) and default in field.get("enum", []))):
                    raise ValueError(f"{script}: option {name!r} needs a default and must be a switch or an inline list of string choices")
    for descriptor in _descriptor_paths(skills, "channel.json"):
        kind = Kind.model_validate_json(read_text(descriptor))
        _check_skill(descriptor, "channel", kind.id)
        program = skill_file(descriptor.parent / kind.program, "__main__.py").parent
        output = program / kind.options
        if output.parent != program:
            raise ValueError(f"The channel options schema belongs beside options.py: {output}")
        script = skill_file(program, "options.py")
        schema = _options_schema(skills, outputs, descriptor, script, output, "ChannelOptions")
        channel_fields(schema, output)
    return outputs


def _options_schema(skills: Path, outputs: dict[Path, bytes], descriptor: Path, script: Path, output: Path, model: str) -> dict:
    if output in outputs or output == descriptor or not owner_path_safe(output, skills.parent) or (output.exists() and not output.is_file()):
        raise ValueError(f"invalid options schema path: {output}")
    options = runpy.run_path(str(script)).get(model)
    if not isinstance(options, type) or not issubclass(options, BaseModel):
        raise TypeError(f"{script} needs the model {model}")
    schema = options.model_json_schema()
    outputs[output] = (json.dumps(schema, ensure_ascii=False, indent=2) + "\n").encode()
    return schema


@click.command()
@click.option("--check", is_flag=True, help="Check the tools indexes, native hooks, options schemas and bootstrap copies without writing files.")
def main(check: bool) -> None:
    try:
        content = render_tools_index(PLUGIN_ROOT / "skills").encode("utf-8")
        index = PLUGIN_ROOT / "tools.json"
        scripts = PLUGIN_ROOT.parents[1] / "tools" / "README.md"
        rows = "\n".join(f"| [{name}]({name}) | {description} |" for name, description in MAINTENANCE_TOOLS.items())
        script_index = (f"# Repository tools\n\n<!-- Generated by tools/generate.py. -->\n\n| Script | Purpose |\n| --- | --- |\n{rows}\n").encode()
        copies = _native_outputs(PLUGIN_ROOT, content)
        outputs = [(path, data, f"{'hook' if path.parent.name == 'hooks' else 'extension'} {path.name}") for path, data in copies.items()]
        for name in ("install.sh", "install.ps1"):
            copy = PLUGIN_ROOT / "bootstrap" / name
            script = (PLUGIN_ROOT.parents[1] / name).read_text(encoding="utf-8")
            if not copy.is_file() or copy.read_text(encoding="utf-8") != script:
                outputs.append((copy, script.encode(), f"bootstrap copy {name}"))
        outputs.extend(((scripts, script_index, "repository tools index"), (index, content, "tools index")))
        outputs.extend((path, data, f"{path.name} for {path.parent.name}") for path, data in _options_schemas(PLUGIN_ROOT / "skills").items())
        if not check:
            _schemas.main(PLUGIN_ROOT / "schemas")
        for path, data, label in outputs:
            if path.is_file() and path.read_bytes() == data:
                if path == index:
                    click.echo("skip: tools index (already done)")
                continue
            if check:
                raise click.ClickException(f"{label} is missing or out of date. Run tools/generate.py.")
            if data is None:
                path.unlink()
            else:
                atomic_write_bytes(path, data, keep_mode=False, add_mode=0o644)
            click.echo(f"{'removed' if data is None else 'updated'}: {label}")
    except (OSError, TypeError, ValueError) as error:
        raise click.ClickException(str(error)) from error


if __name__ == "__main__":
    main()
