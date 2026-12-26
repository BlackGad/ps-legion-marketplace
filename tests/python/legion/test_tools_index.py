import json
import re
import shutil
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from click.testing import CliRunner

from legion.core._plugin import packaged_skills
from legion.core._settings_models import ToolDescriptor, ToolsCatalog

REPO = Path(__file__).resolve().parents[3]
PLUGIN = REPO / "plugins" / "legion"
FOURTH = REPO / "tests" / "fixtures" / "tools" / "legion-fourth"
PLUGIN_ARGUMENTS = ("marketplaceAdd", "marketplaceRemove", "install", "marketplaceList", "list", "marketplaceUpdate", "update")


def page_blocks(section: str) -> dict[str, list[str]]:
    # Use the guide's code blocks so the checks run the examples as written.
    guide = (REPO / "docs/design/tools.md").read_text(encoding="utf-8")
    body = guide.split(f"\n### {section}\n", 1)[1].split("\n### ", 1)[0]
    blocks: dict[str, list[str]] = {}
    for language, code in re.findall(r"^```(\w+)\n(.*?)^```$", body, re.MULTILINE | re.DOTALL):
        blocks.setdefault(language, []).append(code)
    return blocks


def write_page_tool(plugin: Path, section: str) -> Path:
    shared, path = page_blocks("Shared part (both paths)"), page_blocks(section)
    skill = plugin / "skills/legion-quill"
    skill.mkdir()
    role = json.loads(path["json"][0])
    (skill / "tool.json").write_text(json.dumps(json.loads(shared["json"][0]) | role), encoding="utf-8")
    (skill / "limits.py").write_text(shared["python"][0], encoding="utf-8")
    (skill / "account.py").write_text(path["python"][0], encoding="utf-8")
    (skill / next(iter(role.values()))["script"]).write_text(path["python"][1], encoding="utf-8")
    (skill / "SKILL.md").write_text("---\nname: legion-quill\ndescription: Use when running Quill.\n---\n# Quill tool\n", encoding="utf-8")
    return skill


@pytest.fixture(scope="module")
def generator() -> ModuleType:
    spec = spec_from_file_location("generate", REPO / "tools" / "generate.py")
    assert spec is not None
    assert spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    root = tmp_path / "plugins" / "legion"
    for descriptor in (PLUGIN / "skills").glob("legion-*/*.json"):
        if descriptor.name not in ("tool.json", "channel.json"):
            continue
        skill = root / "skills" / descriptor.parent.name
        skill.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(descriptor, skill / descriptor.name)
        shutil.copyfile(descriptor.parent / "SKILL.md", skill / "SKILL.md")
        if descriptor.name == "tool.json":
            tool = ToolDescriptor.model_validate_json(descriptor.read_bytes())
            for role in (tool.member, tool.overseer):
                if role is not None:
                    shutil.copyfile(descriptor.parent / role.script, skill / role.script)
        if descriptor.name == "channel.json":
            shutil.copytree(descriptor.parent / "references/tools", skill / "references/tools")
        for folder in ("hooks", "extensions"):
            if (descriptor.parent / folder).is_dir():
                shutil.copytree(descriptor.parent / folder, skill / folder)
    shutil.copytree(PLUGIN / "schemas", root / "schemas")
    shutil.copyfile(PLUGIN / "helpers.json", root / "helpers.json")
    for name in ("install.sh", "install.ps1"):
        shutil.copyfile(REPO / name, tmp_path / name)
    (tmp_path / "tools").mkdir()
    return root


def edit_json(path: Path, keys: str, value: Any) -> None:
    data = json.loads(path.read_bytes())
    *parents, key = keys.split(".")
    target = data
    for parent in parents:
        target = target[parent]
    target[key] = value
    path.write_text(json.dumps(data), encoding="utf-8")


def test_command_checks_writes_and_skips(generator: ModuleType, plugin: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    monkeypatch.setattr(generator, "PLUGIN_ROOT", plugin)
    index = plugin / "tools.json"
    check = runner.invoke(generator.main, ["--check"])
    assert check.exit_code == 1
    assert "missing or out of date" in check.output
    assert not index.exists()
    bootstraps = [plugin / "bootstrap" / name for name in ("install.sh", "install.ps1")]
    assert all(not script.exists() for script in bootstraps)

    schema = plugin / "schemas" / "tool.schema.json"
    schema.unlink()
    generation = runner.invoke(generator.main)
    assert generation.exit_code == 0, generation.output
    assert "updated: tool.schema.json" in generation.output
    list_schema = json.loads(schema.read_bytes())["$defs"]["Plugin"]["properties"]["list"]
    assert "{marketplace}" in list_schema.get("description", "")
    for script in bootstraps:
        assert f"updated: bootstrap copy {script.name}" in generation.output
        assert script.read_bytes() == (REPO / script.name).read_text(encoding="utf-8").encode("utf-8")
    assert schema.read_text(encoding="utf-8") == (PLUGIN / "schemas" / schema.name).read_text(encoding="utf-8")
    expected = (PLUGIN / "tools.json").read_bytes()
    assert index.read_bytes() == expected
    assert not expected.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in expected
    assert expected.endswith(b"\n")
    assert not expected.endswith(b"\n\n")
    scripts = plugin.parents[1] / "tools" / "README.md"
    assert scripts.read_bytes() == (REPO / "tools" / "README.md").read_bytes()
    assert "| [flaky.py](flaky.py) |" in scripts.read_text(encoding="utf-8")
    hooks = [plugin / "hooks" / name for name in ("hooks.json", "codex-hooks.json", "copilot-hooks.json", "claude-wake.py")]
    for hook in hooks:
        assert hook.read_bytes() == (PLUGIN / "hooks" / hook.name).read_bytes()
    extension = plugin / "extensions/legion-letters/extension.mjs"
    assert extension.read_bytes() == (PLUGIN / extension.relative_to(plugin)).read_bytes()
    options = []
    for descriptor in sorted((plugin / "skills").glob("*/tool.json")):
        tool = ToolDescriptor.model_validate_json(descriptor.read_bytes())
        options.extend(descriptor.parent / role.options for role in (tool.member, tool.overseer) if role is not None)
    assert all(path.is_file() for path in options)
    outputs = [index, scripts, *bootstraps, *hooks, extension, *options]
    original = [path.stat().st_mtime_ns for path in outputs]
    skip = runner.invoke(generator.main)
    assert skip.exit_code == 0
    assert "skip: tools index (already done)" in skip.output
    assert "updated: bootstrap copy" not in skip.output
    assert runner.invoke(generator.main, ["--check"]).exit_code == 0
    assert [path.stat().st_mtime_ns for path in outputs] == original

    for schema in options:
        schema.write_bytes(b"{}")
        check = runner.invoke(generator.main, ["--check"])
        assert check.exit_code == 1
        assert f"{schema.name} for {schema.parent.name} is missing or out of date" in check.output
        assert schema.read_bytes() == b"{}"
        assert runner.invoke(generator.main).exit_code == 0

    stale_hook = plugin / "hooks/removed-tool.json"
    stale_hook.write_bytes(b"{}")
    check = runner.invoke(generator.main, ["--check"])
    assert check.exit_code == 1
    assert "hook removed-tool.json is missing or out of date" in check.output
    assert stale_hook.read_bytes() == b"{}"
    assert runner.invoke(generator.main).exit_code == 0
    assert not stale_hook.exists()

    scripts.unlink()
    check = runner.invoke(generator.main, ["--check"])
    assert check.exit_code == 1
    assert "repository tools index is missing or out of date" in check.output
    assert not scripts.exists()
    assert runner.invoke(generator.main).exit_code == 0

    for script in bootstraps:
        contents = script.read_bytes()
        script.unlink()
        check = runner.invoke(generator.main, ["--check"])
        assert check.exit_code == 1
        assert f"bootstrap copy {script.name} is missing or out of date" in check.output
        assert not script.exists()
        script.write_bytes(contents + b"\n")
        check = runner.invoke(generator.main, ["--check"])
        assert check.exit_code == 1
        assert f"bootstrap copy {script.name} is missing or out of date" in check.output
        assert script.read_bytes() == contents + b"\n"
        repair = runner.invoke(generator.main)
        assert repair.exit_code == 0, repair.output
        assert f"updated: bootstrap copy {script.name}" in repair.output
        assert script.read_bytes() == contents

    index.write_bytes(expected + b"\n")
    assert runner.invoke(generator.main, ["--check"]).exit_code == 1
    assert index.read_bytes() == expected + b"\n"
    assert runner.invoke(generator.main).exit_code == 0
    assert index.read_bytes() == expected


@pytest.mark.parametrize("name", ["hooks.json", "Invalid Name.json"])
def test_invalid_hook_outputs_are_refused(generator: ModuleType, plugin: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setattr(generator, "PLUGIN_ROOT", plugin)
    hooks = plugin / "skills/legion-codex/hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / name).write_text("{}", encoding="utf-8")
    result = CliRunner().invoke(generator.main)
    assert result.exit_code == 1
    assert name in result.output
    assert not (plugin / "hooks").exists()


@pytest.mark.parametrize(
    "field",
    ['mode: Literal["plain", "compact"]', "mode: Mode = Mode.PLAIN"],
)
def test_generation_refuses_unsupported_options(generator: ModuleType, plugin: Path, monkeypatch: pytest.MonkeyPatch, field: str) -> None:
    monkeypatch.setattr(generator, "PLUGIN_ROOT", plugin)
    script = plugin / "skills/legion-codex/member.py"
    script.write_text(
        "from enum import Enum\nfrom typing import Literal\nfrom pydantic import BaseModel\n"
        'class Mode(str, Enum):\n    PLAIN = "plain"\n    COMPACT = "compact"\n'
        f"class MemberOptions(BaseModel):\n    {field}\n",
        encoding="utf-8",
    )
    result = CliRunner().invoke(generator.main)
    assert result.exit_code == 1
    assert "option 'mode'" in result.output
    assert not (plugin / "tools.json").exists()


@pytest.mark.parametrize(
    ("reference", "root_env"),
    [
        ("${OTHER_ROOT}/hooks/session_start.py", "CLAUDE_PLUGIN_ROOT"),
        (r"$env:OTHER_ROOT\hooks\session_start.py", "CLAUDE_PLUGIN_ROOT"),
        ("$OTHER_ROOT/hooks/session_start.py", None),
    ],
)
def test_generation_refuses_a_hook_root_that_differs_from_the_descriptor(generator: ModuleType, plugin: Path, monkeypatch: pytest.MonkeyPatch, reference: str, root_env: str | None) -> None:
    monkeypatch.setattr(generator, "PLUGIN_ROOT", plugin)
    skill = plugin / "skills/legion-claude"
    if root_env is None:
        descriptor = skill / "tool.json"
        data = json.loads(descriptor.read_bytes())
        del data["plugin"]["rootEnv"]
        descriptor.write_text(json.dumps(data), encoding="utf-8")
    template = skill / "hooks/hooks.json"
    edit_json(template, "hooks", {"SessionStart": [{"command": f'uv run "{reference}"'}]})

    runner = CliRunner()
    for args in ([], ["--check"]):
        result = runner.invoke(generator.main, args)
        assert result.exit_code == 1
        assert f"hooks.json uses OTHER_ROOT as the plugin root. Make it match plugin.rootEnv in tool.json ({root_env or 'unset'})." in result.output
    assert not (plugin / "hooks").exists()
    assert not (plugin / "tools.json").exists()


def test_generation_refuses_a_directory_at_a_hook_output(generator: ModuleType, plugin: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(generator, "PLUGIN_ROOT", plugin)
    output = plugin / "hooks/hooks.json"
    output.mkdir(parents=True)
    result = CliRunner().invoke(generator.main)
    assert result.exit_code == 1
    assert "invalid path in hook outputs" in result.output
    assert list(output.parent.iterdir()) == [output]


@pytest.mark.parametrize(
    ("file_name", "field", "value"),
    [
        ("helpers.json", "git.check", 42),
        ("skills/legion-codex/tool.json", "plugin.defaultConfigDir", "/outside"),
        ("skills/legion-telegram/channel.json", "launch", {"unknown": []}),
    ],
)
def test_command_keeps_index_when_validation_fails(generator: ModuleType, plugin: Path, monkeypatch: pytest.MonkeyPatch, file_name: str, field: str, value: Any) -> None:
    runner = CliRunner()
    monkeypatch.setattr(generator, "PLUGIN_ROOT", plugin)
    index = plugin / "tools.json"
    original = b"index contents to preserve"
    index.write_bytes(original)
    edit_json(plugin / file_name, field, value)
    for args in ([], ["--check"]):
        result = runner.invoke(generator.main, args)
        assert result.exit_code == 1
        assert Path(file_name).name in result.output
        assert index.read_bytes() == original


def test_generation_refuses_roles_sharing_an_options_output(generator: ModuleType, plugin: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(generator, "PLUGIN_ROOT", plugin)
    descriptor = plugin / "skills/legion-codex/tool.json"
    edit_json(descriptor, "overseer.options", "member.options.json")
    for args in ([], ["--check"]):
        result = CliRunner().invoke(generator.main, args)
        assert result.exit_code == 1
        assert "invalid options schema path:" in result.output
        assert "member.options.json" in result.output
    assert not (descriptor.parent / "member.options.json").exists()


@pytest.mark.parametrize("arguments", [[], ["--namespace", "", " ", "2026-11-19", "café <tag>"]])
def test_fourth_tool_projects_literal_arguments(generator: ModuleType, plugin: Path, arguments: list[str]) -> None:
    skills = plugin / "skills"
    skill = shutil.copytree(FOURTH, skills / FOURTH.name)
    for field in PLUGIN_ARGUMENTS:
        edit_json(skill / "tool.json", f"plugin.{field}", arguments)
    edit_json(skill / "tool.json", "hooks.hint", "")
    edit_json(skill / "tool.json", "id", "aaa")
    skill.rename(skills / "legion-aaa")
    channel = REPO / "tests" / "fixtures" / "channels" / "legion-fixture-channel"
    shutil.copytree(channel, skills / channel.name)
    content = generator.render_tools_index(skills)
    catalog = ToolsCatalog.model_validate_json(content)
    assert [tool.id for tool in catalog.tools] == sorted([*packaged_skills(PLUGIN), "aaa"])
    tool = next(tool for tool in catalog.tools if tool.id == "aaa")
    assert tool.command == "fourth-cli"
    assert tool.hooks.hint == ""
    for row in json.loads(content)["tools"]:
        expected_hooks = {"hint", "approvalManifest"} if row["id"] == "codex" else {"hint"}
        assert set(row["hooks"]) == expected_hooks
    projected = tool.plugin.model_dump(by_alias=True)
    assert all(projected[field] == arguments for field in PLUGIN_ARGUMENTS)
    assert all(key not in content for key in ("foundry", "SkillRoot", "legacyHookTrust"))


def test_external_catalog_uses_only_hook_approval_settings() -> None:
    catalog = json.loads((PLUGIN / "tools.json").read_bytes())
    codex = next(row for row in catalog["tools"] if row["id"] == "codex")
    hint = codex["hooks"]["hint"]
    codex["hooks"].update(threadEnv="CODEX_THREAD_ID", threadMeta="threadId", turnEnd=["hook_event_name", "Stop", "session_id"])
    parsed = ToolsCatalog.model_validate(catalog)
    assert next(tool for tool in parsed.tools if tool.id == "codex").hooks.model_dump() == {
        "hint": hint,
        "approval_manifest": ".codex-plugin/plugin.json",
    }


@pytest.mark.parametrize(("field", "value"), [("install", 42), ("marketplaceRemove", ["valid", None])])
def test_rejects_tool_argument_type(generator: ModuleType, plugin: Path, field: str, value: Any) -> None:
    descriptor = plugin / "skills" / "legion-codex" / "tool.json"
    edit_json(descriptor, f"plugin.{field}", value)
    with pytest.raises(ValueError, match=field):
        generator.render_tools_index(plugin / "skills")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("schemaVersion", 2, "schemaVersion"),
        ("id", "../outside", "id"),
        ("command", 12, "command"),
        ("unexpected", "value", "unexpected"),
        ("plugin", [], "plugin"),
        ("plugin.listing", [], "listing"),
        ("plugin.listing.format", ["json"], "listing"),
        ("plugin.listing.collectionField", "", "collectionField"),
        ("install.windows.portableCommand", "../outside.exe", "portableCommand"),
        ("overseer.script", "../outside.py", "overseer.script"),
        ("hooks.hint", ["status"], "hooks.hint"),
        ("member.capabilities", ["container", "container"], "member.capabilities"),
        ("member.capabilities", ["wake"], "member.capabilities"),
        ("overseer.capabilities", ["container"], "overseer.capabilities"),
        ("member.script", "../outside.py", "member.script"),
    ],
)
def test_rejects_invalid_tool(generator: ModuleType, plugin: Path, field: str, value: Any, message: str) -> None:
    edit_json(plugin / "skills" / "legion-codex" / "tool.json", field, value)
    with pytest.raises(ValueError, match=re.escape(message)):
        generator.render_tools_index(plugin / "skills")


@pytest.mark.parametrize(
    ("sections", "capabilities", "message"),
    [
        (["overseer"], ["start"], None),
        (["overseer"], ["wake"], None),
        (["member"], [], None),
        (["overseer", "member"], ["start", "wake"], None),
        ([], [], "needs an overseer or member section"),
    ],
)
def test_tool_roles_and_overseer_script(generator: ModuleType, plugin: Path, sections: list[str], capabilities: list[str], message: str | None) -> None:
    descriptor = plugin / "skills" / "legion-codex" / "tool.json"
    data = json.loads(descriptor.read_bytes())
    for role in ("overseer", "member"):
        if role not in sections:
            del data[role]
    if "overseer" in data:
        data["overseer"]["capabilities"] = capabilities
    descriptor.write_text(json.dumps(data), encoding="utf-8")
    if message is None:
        generator.render_tools_index(plugin / "skills")
    else:
        with pytest.raises(ValueError, match=message):
            generator.render_tools_index(plugin / "skills")


def test_rejects_invalid_tool_download_pattern(generator: ModuleType, plugin: Path) -> None:
    edit_json(plugin / "skills" / "legion-copilot" / "tool.json", "install.windows.download.zip.assetPattern", "[")
    with pytest.raises(ValueError, match="regular expression"):
        generator.render_tools_index(plugin / "skills")


@pytest.mark.parametrize("skill", ["codex", "telegram"])
def test_requires_skill_markdown(generator: ModuleType, plugin: Path, skill: str) -> None:
    (plugin / "skills" / f"legion-{skill}" / "SKILL.md").unlink()
    with pytest.raises(ValueError, match=r"SKILL\.md"):
        generator.render_tools_index(plugin / "skills")


@pytest.mark.parametrize("text", ["{invalid", '{"schemaVersion":1}'])
def test_rejects_malformed_or_incomplete_tool_descriptor(generator: ModuleType, plugin: Path, text: str) -> None:
    (plugin / "skills" / "legion-codex" / "tool.json").write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=r"tool\.json"):
        generator.render_tools_index(plugin / "skills")


def test_reports_invalid_neighbors_in_folder_order(generator: ModuleType, plugin: Path) -> None:
    edit_json(plugin / "skills" / "legion-codex" / "tool.json", "id", "aaa")
    edit_json(plugin / "skills" / "legion-claude" / "tool.json", "id", "zzz")
    with pytest.raises(ValueError, match="tool id 'zzz' does not match"):
        generator.render_tools_index(plugin / "skills")


def test_duplicate_tool_id_takes_precedence_over_a_skill_error(generator: ModuleType, plugin: Path) -> None:
    edit_json(plugin / "skills" / "legion-claude" / "tool.json", "id", "zzz")
    edit_json(plugin / "skills" / "legion-codex" / "tool.json", "id", "zzz")
    with pytest.raises(ValueError, match="duplicate tool id 'zzz'"):
        generator.render_tools_index(plugin / "skills")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("schemaVersion", 2, "schemaVersion"),
        ("state", None, "must not be null"),
        ("extra", 1, "extra"),
    ],
)
def test_rejects_invalid_channel(generator: ModuleType, plugin: Path, field: str, value: Any, message: str) -> None:
    edit_json(plugin / "skills" / "legion-telegram" / "channel.json", field, value)
    with pytest.raises(ValueError, match=re.escape(message)):
        generator.render_tools_index(plugin / "skills")


def test_channel_id_must_match_skill_directory(generator: ModuleType, plugin: Path) -> None:
    skills = plugin / "skills"
    (skills / "legion-telegram").rename(skills / "legion-wrong")
    with pytest.raises(ValueError, match="channel id 'telegram' does not match"):
        generator.render_tools_index(skills)


@pytest.mark.parametrize(
    ("tool", "data", "message"),
    [
        ("unknown", {"attach": []}, "unknown channel tool 'unknown'"),
        ("claude", {"attach": [1]}, "attach"),
        ("claude", {"attach": "not an array"}, "attach"),
        ("claude", {"attach": [], "pairing": {"label": "Telegram", "steps": []}}, "pairing.steps"),
        ("codex", {"attach": [], "pairing": {"label": "Pair", "steps": ["Start"]}}, "pairing requires one tool with channel state"),
        ("codex", {"attach": [], "listener": True}, "receiver PID file"),
    ],
)
def test_rejects_invalid_channel_tool(generator: ModuleType, plugin: Path, tool: str, data: dict, message: str) -> None:
    path = plugin / "skills/legion-telegram/references/tools" / f"{tool}.md"
    path.write_text("~~~json\n" + json.dumps(data) + "\n~~~", encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(message)):
        generator.render_tools_index(plugin / "skills")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("git.windows.download.msi.assetPattern", "[", "regular expression"),
        ("git.windows.download.zip.assetPattern", None, "assetPattern"),
        ("git.macos.needs", ["git"], "helper 'git' cannot have prerequisites"),
        ("git.linux.needs", ["missing"], "unknown helper prerequisite 'missing'"),
    ],
)
def test_rejects_invalid_helper(generator: ModuleType, plugin: Path, field: str, value: Any, message: str) -> None:
    edit_json(plugin / "helpers.json", field, value)
    with pytest.raises(ValueError, match=re.escape(message)):
        generator.render_tools_index(plugin / "skills")


def test_rejects_helper_tool_collision(generator: ModuleType, plugin: Path) -> None:
    helpers = plugin / "helpers.json"
    recipe = json.loads(helpers.read_bytes())["git"]
    edit_json(helpers, "codex", recipe)
    with pytest.raises(ValueError, match="helper/tool id collision 'codex'"):
        generator.render_tools_index(plugin / "skills")


@pytest.mark.parametrize("need", ["codex", "missing-helper"])
def test_tool_prerequisites_must_be_helpers(generator: ModuleType, plugin: Path, need: str) -> None:
    edit_json(plugin / "skills" / "legion-codex" / "tool.json", "install.macos.needs", [need])
    with pytest.raises(ValueError, match=f"unknown helper prerequisite '{need}'"):
        generator.render_tools_index(plugin / "skills")
