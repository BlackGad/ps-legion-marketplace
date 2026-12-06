import json
from pathlib import Path

import pytest
from jsonschema import Draft7Validator
from pydantic import (
    JsonValue,
    ValidationError,
)

from legion.core._schemas import generated_schemas
from legion.core._settings_models import (
    Channel,
    ChannelDescriptor,
    PersonalisationSettings,
    ProjectSettings,
    ToolDescriptor,
)

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "tests" / "fixtures"
SKILLS = REPO / "plugins" / "legion" / "skills"
COPILOT = SKILLS / "legion-copilot" / "tool.json"
LTS_ZIP: dict[str, JsonValue] = {
    "kind": "zip",
    "resolver": "lts-index",
    "metadataUrl": "https://example.test/index.json",
    "assetName": "tool.zip",
    "url": "https://example.test/tool.zip",
    "checksumUrl": "https://example.test/sums.txt",
    "verification": "checksum-file",
    "arguments": [],
    "pathFolder": "tool",
}


def problems(error: pytest.ExceptionInfo[ValidationError]) -> list[str]:
    found: list[str] = []
    for problem in error.value.errors():
        where = ".".join(str(part) for part in problem["loc"])
        found.append(f"{where}: {problem['msg']}" if where else problem["msg"])
    return found


def with_download(download: dict[str, JsonValue]) -> str:
    data = json.loads(COPILOT.read_text(encoding="utf-8"))
    data["install"]["windows"]["download"]["zip"] = download
    return json.dumps(data)


@pytest.mark.parametrize("path", [*sorted(SKILLS.glob("legion-*/tool.json")), FIXTURES / "tools" / "legion-fourth" / "tool.json"], ids=lambda path: path.parent.name)
def test_every_tool_descriptor_is_accepted(path: Path) -> None:
    assert ToolDescriptor.model_validate_json(path.read_text(encoding="utf-8")).schema_version == 1


@pytest.mark.parametrize("path", [*sorted(SKILLS.glob("legion-*/channel.json")), *sorted((FIXTURES / "channels").glob("*/channel.json"))], ids=lambda path: path.parent.name)
def test_every_channel_descriptor_is_accepted(path: Path) -> None:
    assert ChannelDescriptor.model_validate_json(path.read_text(encoding="utf-8")).launch


@pytest.mark.parametrize("name", ["valid-owner", "valid-foundry", "invalid-tool", "invalid-duplicate", "invalid-foundry-default", "invalid-foundry-alias"])
def test_settings_with_the_right_shape_are_accepted(name: str) -> None:
    # Unknown tools and duplicate ids are reference problems; validate reports them after the shape passes.
    PersonalisationSettings.model_validate_json((FIXTURES / "personalisation" / f"{name}.json").read_text(encoding="utf-8"))


def test_project_file_is_accepted() -> None:
    ProjectSettings.model_validate_json((FIXTURES / "project" / "valid.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("personalisation/invalid-version.json", ["schemaVersion: Field required"]),
        ("personalisation/invalid-id.json", ["agents.0.id: String should match pattern '^[a-z][a-z0-9-]*$'"]),
    ],
)
def test_wrong_settings_shape_names_every_problem(path: str, expected: list[str]) -> None:
    with pytest.raises(ValidationError) as error:
        PersonalisationSettings.model_validate_json((FIXTURES / path).read_text(encoding="utf-8"))
    assert problems(error) == expected


def test_wrong_project_shape_names_every_problem() -> None:
    with pytest.raises(ValidationError) as error:
        ProjectSettings.model_validate_json((FIXTURES / "validate" / "invalid-project.json").read_text(encoding="utf-8"))
    assert problems(error) == ["schemaVersion: Input should be less than or equal to 1", "extra: Extra inputs are not permitted"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"schemaVersion": true}', "schemaVersion: Input should be a valid integer"),
        ('{"schemaVersion": 1, "$schema": null}', "Value error, '$schema' must not be null"),
        ('{"schemaVersion": "1"}', "schemaVersion: Input should be a valid integer"),
    ],
)
def test_project_rejects_json_types_the_schema_rejects(text: str, expected: str) -> None:
    with pytest.raises(ValidationError) as error:
        ProjectSettings.model_validate_json(text)
    assert problems(error) == [expected]


def test_channel_row_requires_one_guardian_and_rejects_accounts() -> None:
    row = {"id": "tg", "kind": "telegram", "target": "1"}
    text = json.dumps({"schemaVersion": 1, "agents": [], "channels": [row | {"accounts": ["a"]}]})
    with pytest.raises(ValidationError) as error:
        PersonalisationSettings.model_validate_json(text)
    assert problems(error) == ["channels.0.guardian: Field required", "channels.0.accounts: Extra inputs are not permitted"]
    valid = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [], "channels": [row | {"guardian": "keeper"}]})
    assert valid.channels[0].model_dump(exclude_none=True) == row | {"guardian": "keeper"}


def test_lts_index_zip_download_is_accepted() -> None:
    ToolDescriptor.model_validate_json(with_download(LTS_ZIP))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"pathFolder": None}, "a zip download needs pathFolder"),
        ({"kind": "msi"}, "only a zip download has pathFolder"),
        ({"assetPattern": "x"}, "resolver 'lts-index' does not allow assetPattern"),
        ({"checksumUrl": None}, "resolver 'lts-index' needs checksumUrl"),
        ({"verification": "asset-digest"}, "resolver 'lts-index' needs verification 'checksum-file'"),
        ({"resolver": "release-assets", "assetName": None, "url": None, "checksumUrl": None}, "resolver 'release-assets' needs assetPattern"),
    ],
)
def test_download_rules_follow_kind_and_resolver(change: dict[str, JsonValue], message: str) -> None:
    download: dict[str, JsonValue] = {key: value for key, value in (LTS_ZIP | change).items() if value is not None}
    with pytest.raises(ValidationError) as error:
        ToolDescriptor.model_validate_json(with_download(download))
    assert [problem.split("Value error, ")[-1] for problem in problems(error)] == [message]


@pytest.mark.parametrize(
    ("pointer", "value"),
    [
        (("install", "windows", "download", "zip", "assetPattern"), "("),
        (("plugin", "listing", "rejectPattern"), "["),
        (("allowRules",), ["x", "x"]),
        (("plugin", "defaultConfigDir"), "/abs"),
        (("plugin", "listingEnv"), {"lower": "1"}),
        (("foundry", "aliases"), ["a", "a"]),
        (("hooks", "extra"), ""),
        (("install", "windows", "portableCommand"), "C:/x.exe"),
        (("plugin", "installedRoot"), "~/x"),
    ],
)
def test_tool_descriptor_rejects_broken_values(pointer: tuple[str, ...], value: JsonValue) -> None:
    data = json.loads(COPILOT.read_text(encoding="utf-8"))
    target = data
    for key in pointer[:-1]:
        target = target[key]
    target[pointer[-1]] = value
    with pytest.raises(ValidationError) as error:
        ToolDescriptor.model_validate_json(json.dumps(data))
    (problem,) = problems(error)
    assert problem.startswith(pointer[0])
    assert pointer[-1] in problem


def test_tool_foundry_and_windows_may_be_null() -> None:
    data = json.loads(COPILOT.read_text(encoding="utf-8"))
    data["foundry"] = None
    data["install"]["windows"] = None
    tool = ToolDescriptor.model_validate_json(json.dumps(data))
    assert tool.foundry is None
    assert tool.install.windows is None


def test_committed_schemas_match_generated_output() -> None:
    schema_dir = REPO / "plugins" / "legion" / "schemas"
    committed = {path.name: path.read_text(encoding="utf-8") for path in schema_dir.glob("*.schema.json")}
    assert committed == generated_schemas()
    strategy = {"goal", "milestone", "task", "backlog-item", "closed-item", "goal-list", "goal-show", "backlog-list"}
    assert {f"{name}.schema.json" for name in strategy} <= set(committed)


def test_channel_greet_is_optional_and_requires_a_boolean() -> None:
    row = {"id": "chat", "kind": "telegram", "target": "1", "guardian": "keeper"}
    assert "greet" not in Channel.model_validate(row).model_dump(exclude_none=True)
    assert Channel.model_validate(row | {"greet": True}).greet is True
    for invalid in ("yes", 1, None):
        with pytest.raises(ValidationError, match="greet"):
            Channel.model_validate(row | {"greet": invalid})


def test_agent_command_is_a_non_empty_text_and_stays_in_field_order() -> None:
    data = json.loads((FIXTURES / "personalisation" / "valid-owner.json").read_text(encoding="utf-8"))
    settings = PersonalisationSettings.model_validate(data)
    assert [agent.command for agent in settings.agents] == [None] * 5 + ["~/bin/codex-custom"]
    dumped = json.loads(settings.model_dump_json(by_alias=True, exclude_none=True))
    assert list(dumped["agents"][5]) == ["id", "tool", "configDir", "command"]
    data["agents"][5]["command"] = ""
    with pytest.raises(ValidationError) as error:
        PersonalisationSettings.model_validate(data)
    assert problems(error) == ["agents.5.command: String should have at least 1 character"]


IDENTITY = "5b1e" + "0" * 28
LOCAL_ACCOUNT: dict[str, JsonValue] = {"id": "claude-a", "tool": "claude", "configDir": "~/.legion/agents/claude-a"}
FOUNDRY_PROVIDER: dict[str, JsonValue] = {"kind": "foundry", "endpoint": "https://a", "default": "d", "deployments": [{"name": "d"}]}
REMOTE_ACCOUNT: dict[str, JsonValue] = {"id": "claude-remote", "tool": "claude", "worker": "build-box"}


def personalisation(agents: list[dict[str, JsonValue]], workers: list[dict[str, JsonValue]] | None = None) -> dict[str, JsonValue]:
    data: dict[str, JsonValue] = {"schemaVersion": 1, "agents": list(agents), "channels": []}
    if workers is not None:
        data["workers"] = list(workers)
    return data


def schema_problems(data: dict[str, JsonValue]) -> int:
    schema = json.loads(generated_schemas()["personalisation.schema.json"])
    return len(list(Draft7Validator(schema).iter_errors(data)))


def test_remote_account_and_its_worker_are_accepted_without_a_folder() -> None:
    data = personalisation([LOCAL_ACCOUNT, REMOTE_ACCOUNT], [{"id": "build-box", "identity": IDENTITY}])
    settings = PersonalisationSettings.model_validate(data)
    assert settings.workers is not None
    assert settings.workers[0].identity == IDENTITY
    assert settings.agents[1].worker == "build-box"
    assert settings.model_dump(by_alias=True, exclude_none=True)["agents"][1] == REMOTE_ACCOUNT
    assert schema_problems(data) == 0


def test_settings_without_workers_stay_without_them() -> None:
    settings = PersonalisationSettings.model_validate(personalisation([LOCAL_ACCOUNT]))
    assert settings.workers is None
    assert "workers" not in settings.model_dump(by_alias=True, exclude_none=True)


@pytest.mark.parametrize(
    ("account", "expected"),
    [
        (REMOTE_ACCOUNT | {"configDir": "~/x"}, "agents.0: Value error, an account on a worker does not allow configDir"),
        (REMOTE_ACCOUNT | {"guest": True, "command": "x"}, "agents.0: Value error, an account on a worker does not allow command, guest"),
        (REMOTE_ACCOUNT | {"provider": FOUNDRY_PROVIDER}, "agents.0: Value error, an account on a worker does not allow provider"),
        ({"id": "claude-a", "tool": "claude"}, "agents.0: Value error, configDir is required for an account on this machine"),
    ],
)
def test_account_folder_rules_follow_the_worker(account: dict[str, JsonValue], expected: str) -> None:
    data = personalisation([account], [{"id": "build-box", "identity": IDENTITY}])
    with pytest.raises(ValidationError) as error:
        PersonalisationSettings.model_validate(data)
    assert problems(error) == [expected]
    assert schema_problems(data) > 0


@pytest.mark.parametrize("identity", ["", "5B1E" + "0" * 28, "5b1e", "5b1e" + "0" * 29, "g" * 32])
def test_worker_identity_is_32_lowercase_hex(identity: str) -> None:
    with pytest.raises(ValidationError):
        PersonalisationSettings.model_validate(personalisation([], [{"id": "build-box", "identity": identity}]))


def test_worker_id_uses_the_name_grammar() -> None:
    with pytest.raises(ValidationError):
        PersonalisationSettings.model_validate(personalisation([], [{"id": "Build Box", "identity": IDENTITY}]))
