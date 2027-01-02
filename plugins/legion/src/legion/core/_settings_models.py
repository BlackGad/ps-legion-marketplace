import re
from collections.abc import Sequence
from dataclasses import dataclass
from ipaddress import IPv6Address
from typing import (
    Annotated,
    Literal,
    Optional,
    Self,
    TypeVar,
    Union,
    cast,
)

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ModelWrapValidatorHandler,
    RootModel,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import InitErrorDetails, PydanticCustomError

from legion.core._member_mode import MEMBER_MODES, MODE_OPTION, MemberMode
from legion.core._plugin import NAME_PATTERN
from legion.core._service_contract import MAX_SERVICE_PORT, MIN_SERVICE_PORT

DEFAULT_REREAD_HOURS = 2
DEFAULT_FINISHED_LETTER_DAYS = 3
MAX_FINISHED_LETTER_DAYS = 365
DASHBOARD_ADDRESS_INPUT = "Enter an http:// or https:// address with a host and optional port, or leave it empty."


def parse_dashboard_address(value: str | None) -> str | None:
    address = value.strip() if value is not None else ""
    if not address:
        return None
    label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    match = re.fullmatch(rf"((?ai:https?))://({label}(?:\.{label})*|\[([A-Fa-f0-9:.]+)\])(:[0-9]+)?(?:/dashboard|/)?", address)
    if match:
        scheme, host, ipv6, port = match.groups()
        try:
            if ipv6:
                IPv6Address(ipv6)
            if port is None or 1 <= int(port[1:]) <= 65535:
                return f"{scheme.lower()}://{host}{port or ''}"
        except ValueError:
            pass
    raise ValueError(DASHBOARD_ADDRESS_INPUT)


def _unique[Items: Sequence[str]](items: Items) -> Items:
    if len(set(items)) < len(items):
        raise ValueError("items must be unique")
    return items


# Apply constraints on the list before checking its uniqueness.
_StringList = TypeVar("_StringList", bound=Sequence[str])
UniqueItems = Annotated[_StringList, Field(json_schema_extra={"uniqueItems": True}), AfterValidator(_unique)]


def _regex(pattern: str) -> str:
    try:
        re.compile(pattern)
    except re.error as error:
        raise ValueError(f"not a regular expression: {error}") from None
    return pattern


Regex = Annotated[str, Field(json_schema_extra={"format": "regex"}), AfterValidator(_regex)]


def _version_banner(banner: str) -> str:
    probe = _regex(banner.replace("{version}", "(?P<version>0)", 1))
    if "version" not in re.compile(probe).groupindex:
        raise ValueError("the banner must capture {version}")
    return banner


_EXECUTABLE_PATTERN = r"^[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9_-])?$"
Executable = Annotated[str, Field(pattern=_EXECUTABLE_PATTERN)]


def _named_command(words: list[str]) -> list[str]:
    if not re.fullmatch(_EXECUTABLE_PATTERN, words[0]):
        raise ValueError("the first word must be an executable basename")
    return words


def _command_schema(schema: JsonSchemaValue) -> None:
    # Draft-07 tuple validation lets us constrain the first array item.
    items = schema["items"]
    schema["items"] = [{**items, "pattern": _EXECUTABLE_PATTERN}]
    schema["additionalItems"] = items


Command = Annotated[list[str], Field(min_length=1, json_schema_extra=_command_schema), AfterValidator(_named_command)]


def _schema_version_const(schema: JsonSchemaValue) -> None:
    schema["const"] = schema.pop("minimum")
    schema.pop("maximum")


# Account and tool ids; an id names files under the legion home, so it cannot hold a path.
Name = Annotated[str, Field(pattern=f"^{NAME_PATTERN}$")]
Text = Annotated[str, Field(min_length=1)]
# A Literal[1] would accept true; JSON Schema's const 1 does not.
_SCHEMA_VERSION = 1
SchemaVersion = Annotated[int, Field(ge=_SCHEMA_VERSION, le=_SCHEMA_VERSION, json_schema_extra=_schema_version_const)]


def _settings_schema(schema: JsonSchemaValue, model: type["SettingsModel"]) -> None:
    properties = schema["properties"]
    for field in model.model_fields.values():
        if field.is_required():
            continue
        property_schema = properties[field.alias]
        choices = property_schema.get("anyOf")
        if choices is None:
            continue
        non_null = [choice for choice in choices if choice.get("type") != "null"]
        if len(non_null) == len(choices):
            continue
        if property_schema.get("default") is None:
            property_schema.pop("default", None)
        if len(non_null) == 1:
            del property_schema["anyOf"]
            property_schema.update(non_null[0])
        else:
            property_schema["anyOf"] = non_null


class SettingsModel(BaseModel):
    # A legion JSON file: camelCase property names, no unknown properties, exact JSON types.
    model_config = ConfigDict(alias_generator=to_camel, extra="forbid", strict=True, json_schema_extra=_settings_schema)

    # A property with a default may be omitted. If supplied, it must have a value.
    @model_validator(mode="before")
    @classmethod
    def _optional_is_not_null(cls, data: object) -> object:
        if isinstance(data, dict):
            for name, field in cls.model_fields.items():
                key = field.alias or name
                if not field.is_required() and key in data and data[key] is None:
                    raise ValueError(f"'{key}' must not be null")
        return data


class Deployment(SettingsModel):
    name: str = Field(description="Unique deployment name.")
    model: Annotated[Optional[str], Field(description="Underlying model name when discovery knows it.")] = None
    alias: Annotated[Optional[Text], Field(description="Optional unique model alias supported by the tool.")] = None


class Provider(SettingsModel):
    kind: Text
    endpoint: str = Field(pattern=r"^https://[^/]+$", description="HTTPS endpoint scheme and host, without a path or trailing slash.")
    default: str = Field(description="Default deployment name from deployments.")
    deployments: Annotated[list[Deployment], Field(min_length=1)]


WorkerSystem = Literal["windows", "linux", "macos"]


class Worker(SettingsModel):
    id: Name = Field(description="Unique worker name. It is also the Host alias in the owner's SSH config.")
    identity: str = Field(pattern=r"^[0-9a-f]{32}$", description="Random ID created when enrolling the SSH alias. A different ID is refused.")
    os: Optional[WorkerSystem] = Field(None, description="Operating system detected over SSH at setup.")
    version: Optional[str] = Field(default=None, description="Legion version last verified by deploy.")


_HOST_WORKERS = ["local", "container"]
_REMOTE_REFUSED = ["config_dir", "provider", "command"]
_CONTAINER_REFUSED = ["provider", "command"]
Placement = Literal["local", "container", "ssh"]
_CONTAINER_PATTERN = rf"^container(:{NAME_PATTERN})?$"
# Windows device names that fit NAME_PATTERN. Reject them on every host.
_WINDOWS_DEVICE_NAME = r"aux|con|nul|prn|com[1-9]|lpt[1-9]"
INVALID_CONTAINER_NAME = "Use a lowercase container name starting with a letter."


def valid_container_name(name: str) -> bool:
    # The commands accept "default" as the name of the packaged environment.
    return re.fullmatch(NAME_PATTERN, name) is not None and re.fullmatch(_WINDOWS_DEVICE_NAME, name) is None


def container_name(selector: object) -> str | None:
    if isinstance(selector, str) and selector.startswith("container:"):
        name = selector.removeprefix("container:")
        if name != "default" and valid_container_name(name):
            return name
    return None


def parse_worker(selector: object) -> tuple[Placement, str | None]:
    if selector is None or selector == "local":
        return "local", None
    if selector == "container" or container_name(selector) is not None:
        return "container", None
    return "ssh", selector.removeprefix("ssh:") if isinstance(selector, str) else None


def placement(agent: "Agent") -> Placement:
    # Destination checks only need the syntax of a validated account.
    return parse_worker(agent.worker)[0]


def ssh_alias(agent: "Agent") -> str | None:
    return parse_worker(agent.worker)[1]


def ssh_selector(alias: str) -> str:
    return f"ssh:{alias}" if alias in _HOST_WORKERS else alias


def _agent_schema(schema: JsonSchemaValue, model: type[SettingsModel]) -> None:
    _settings_schema(schema, model)
    schema["required"] = [name for name in schema["required"] if name != "configDir"]
    del schema["properties"]["configDir"]["default"]
    schema["if"] = {"required": ["worker"], "properties": {"worker": {"not": {"anyOf": [{"const": "local"}, {"pattern": _CONTAINER_PATTERN}]}}}}
    schema["then"] = {"properties": {to_camel(name): False for name in _REMOTE_REFUSED}}
    schema["else"] = {
        "required": ["configDir"],
        "if": {"required": ["worker"], "properties": {"worker": {"pattern": _CONTAINER_PATTERN}}},
        "then": {"properties": dict.fromkeys(_CONTAINER_REFUSED, False)},
    }


class Agent(SettingsModel):
    model_config = ConfigDict(json_schema_extra=_agent_schema)

    id: Name = Field(description="Unique lowercase hyphenated account id.")
    tool: Name = Field(description="CLI provider.")
    # Unset only for a remote account, which the validator below enforces; typed as text so code for accounts on this machine stays simple.
    config_dir: Text = Field(cast(str, None), description="Concrete account configuration folder. New accounts use ~/.legion/agents/<id>/. A remote account has none: its folder is on the worker.")
    command: Annotated[Optional[Text], Field(description="The account's own CLI program, only when it is not the tool's stock command. Subscription accounts only.")] = None
    provider: Optional[Provider] = None
    worker: Optional[str] = Field(
        None,
        pattern=rf"^(ssh:|container:)?{NAME_PATTERN}$",
        json_schema_extra={"not": {"pattern": rf"^container:(?:default|{_WINDOWS_DEVICE_NAME})$"}},
        description=(
            "Omit for local. Use container for the default, container:<name> for a repository environment, or an enrolled SSH alias. "
            "Container names cannot be Windows device names. Qualify reserved SSH aliases with ssh:."
        ),
    )

    @field_validator("worker")
    @classmethod
    def _named_container_selector(cls, worker: str | None) -> str | None:
        if worker == "container:default":
            raise ValueError("Use container for Legion's default container.")
        if worker is not None and worker.startswith("container:") and container_name(worker) is None:
            raise ValueError(INVALID_CONTAINER_NAME)
        return worker

    # An account on this machine needs its folder. This reports it next to any other problem of the same account.
    @model_validator(mode="wrap")
    @classmethod
    def _folder_is_required_here(cls, data: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        missing = False
        if isinstance(data, dict):
            worker = data.get("worker")
            missing = parse_worker(worker)[0] != "ssh" and "configDir" not in data
        try:
            agent = handler(data)
        except ValidationError as error:
            if not missing:
                raise
            found: list[InitErrorDetails] = []
            for problem in error.errors():
                detail = InitErrorDetails(type=problem["type"], loc=problem["loc"], input=problem["input"])
                if "ctx" in problem:
                    detail["ctx"] = problem["ctx"]
                found.append(detail)
            raise ValidationError.from_exception_data(error.title, [*found, {"type": "missing", "loc": ("configDir",), "input": data}]) from None
        if missing:
            raise ValidationError.from_exception_data(cls.__name__, [{"type": "missing", "loc": ("configDir",), "input": data}])
        return agent

    @model_validator(mode="after")
    def _placement_fields(self) -> Self:
        destination, _ = parse_worker(self.worker)
        if destination == "local":
            return self
        refused = _REMOTE_REFUSED if destination == "ssh" else _CONTAINER_REFUSED
        extra = [to_camel(name) for name in refused if name in self.model_fields_set]
        if extra:
            location = "a worker" if destination == "ssh" else "a container"
            raise ValueError(f"an account on {location} does not allow {', '.join(extra)}")
        return self


SavedToolOptions = dict[Literal["overseer", "member"], dict[Name, dict[str, JsonValue]]]


class PersonalisationSettings(SettingsModel):
    schema_uri: Optional[str] = Field(None, alias="$schema")
    schema_version: SchemaVersion
    agents: list[Agent]
    workers: Optional[list[Worker]] = None
    knowledge_enabled: Optional[bool] = None
    tool_options: SavedToolOptions | None = Field(None, alias="tool_options")
    member_mode: MemberMode | None = Field(None, alias="member_mode")
    reread_hours: int = Field(DEFAULT_REREAD_HOURS, alias="reread_hours", ge=0, description="Hours between overseer context rereads. Zero disables periodic rereads.")
    finished_letter_days: int = Field(DEFAULT_FINISHED_LETTER_DAYS, alias="finished_letter_days", ge=1, le=MAX_FINISHED_LETTER_DAYS, description="Days that finished letters can be read.")
    service_port: int | None = Field(None, alias="service_port", ge=MIN_SERVICE_PORT, le=MAX_SERVICE_PORT, description="Loopback port for the service. Omit for automatic.")
    dashboard_address: Annotated[str | None, AfterValidator(parse_dashboard_address)] = Field(
        None, alias="dashboard_address", description="HTTP or HTTPS address for other devices, with a host and optional port. Omit to leave it unset."
    )
    swagger: bool = Field(True, description="Whether the service shows Swagger on this computer, to try the API. On when omitted.")
    redoc: bool = Field(True, description="Whether the service shows ReDoc on this computer, to read the API. On when omitted.")

    @field_validator("tool_options")
    @classmethod
    def _member_modes(cls, value: SavedToolOptions | None) -> SavedToolOptions | None:
        for tool, options in (value or {}).get("member", {}).items():
            if MODE_OPTION in options and options[MODE_OPTION] not in MEMBER_MODES:
                raise ValueError(f"member.{tool}.{MODE_OPTION} must be {' or '.join(MEMBER_MODES)}")
        return value

    @model_validator(mode="before")
    @classmethod
    def _reserved_worker_bindings(cls, data: object) -> object:
        if not isinstance(data, dict) or not isinstance(data.get("workers"), list) or not isinstance(data.get("agents"), list):
            return data
        reserved = [row.get("id") for row in data["workers"] if isinstance(row, dict) and row.get("id") in _HOST_WORKERS]
        for index, row in enumerate(data["agents"]):
            if isinstance(row, dict) and row.get("worker") in reserved and "configDir" not in row:
                raise PydanticCustomError("reserved_worker", "SSH worker alias needs the ssh: prefix", {"index": index})
        return data


@dataclass(frozen=True)
class ResolvedWorker:
    selector: str
    kind: Placement
    alias: str | None
    identity: str | None
    system: WorkerSystem | None = None


class UnknownWorkerError(ValueError):
    def __init__(self, alias: str) -> None:
        self.alias = alias
        super().__init__(f"unknown worker '{alias}'")


def resolve_worker(settings: PersonalisationSettings, selector: str | None) -> ResolvedWorker:
    kind, alias = parse_worker(selector)
    if alias is None:
        return ResolvedWorker(selector or kind, kind, None, None)
    for worker in settings.workers or ():
        if worker.id == alias:
            return ResolvedWorker(ssh_selector(alias), "ssh", alias, worker.identity, worker.os)
    raise UnknownWorkerError(alias)


class ProjectSettings(SettingsModel):
    schema_uri: Optional[str] = Field(None, alias="$schema")
    schema_version: SchemaVersion


# Tool descriptor patterns use look-ahead, which needs Python regular expressions.
class ToolModel(SettingsModel):
    model_config = ConfigDict(regex_engine="python-re")


NO_PARENT = r"(?!.*(?:^|[/\\])\.\.(?:[/\\]|$))"
RelativeFolder = Annotated[str, Field(pattern=rf"^(?![/\\]|[A-Za-z]:){NO_PARENT}.*$")]
EnvironmentName = Annotated[str, Field(pattern=r"^[A-Z_][A-Z0-9_]*$")]


def _listing_env_schema(schema: JsonSchemaValue) -> None:
    # patternProperties alone would leave keys outside the pattern unconstrained.
    ((pattern, value_schema),) = schema.pop("patternProperties").items()
    schema["propertyNames"] = {"pattern": pattern}
    schema["additionalProperties"] = value_schema


class Foundry(ToolModel):
    deployment_prefix: Text
    aliases: UniqueItems[list[Text]]
    preferred_token: Text | None = None


class MarketplaceListing(ToolModel):
    format: Literal["json"]
    collection_field: Optional[Text] = None
    root_field: Optional[Text] = None
    name_field: Text


class JsonListing(ToolModel):
    format: Literal["json"]
    collection_field: Optional[Text] = None
    id_field: Text
    marketplace_field: Optional[Text] = None
    enabled_field: Text
    required_fields: dict[Text, Text] = Field(default_factory=dict)


PluginManifestPath = Annotated[str, Field(pattern=rf"^{NO_PARENT}[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$")]


class Plugin(ToolModel):
    default_config_dir: Optional[Annotated[str, Field(pattern=rf"^{NO_PARENT}~/[^:]+$")]] = None
    installed_root: Optional[Annotated[str, Field(pattern=rf"^(?![/\\]|[A-Za-z]:|~[/\\]){NO_PARENT}.+$")]] = None
    manifest_path: PluginManifestPath = "plugin.json"
    root_env: EnvironmentName | None = None
    marketplace_add: list[str]
    marketplace_add_ref: list[str]
    marketplace_remove: list[str]
    install: list[str]
    uninstall: list[str]
    marketplace_update: list[str]
    update: list[str]
    marketplace_listing: MarketplaceListing
    listing_env: Optional[Annotated[dict[EnvironmentName, str], Field(json_schema_extra=_listing_env_schema)]] = None
    marketplace_list: list[str]
    list_command: list[str] = Field(alias="list", description="Command arguments for the plugin listing. {marketplace} expands to the marketplace from the plugin ID.")
    listing: JsonListing


class CatalogHooks(ToolModel):
    # Lifecycle commands read catalogs from other Legion releases.
    model_config = ConfigDict(extra="ignore")
    hint: str
    approval_manifest: PluginManifestPath | None = None


class Hooks(CatalogHooks):
    model_config = ConfigDict(extra="forbid")
    approve: str = Field(default="", description='How the owner approves the hooks, in the words that follow "Approve Legion\'s hooks".')
    rules_file: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.md$")] | None = None
    import_prefix: Text | None = None
    expands_rule_imports: bool = False
    thread_evidence: Annotated[list[Text], Field(min_length=3, max_length=3, description="Conversation evidence (event field, matching values separated by |, and ID field).")] | None = None
    turn_end: Annotated[list[Text], Field(min_length=2, max_length=2, description="Event field and matching value.")] | None = None


class Platform(ToolModel):
    needs: UniqueItems[list[Name]]
    commands: list[Command]
    docs: str


class ScriptDownload(ToolModel):
    kind: Literal["script"]
    url: Text


_ZIP_KIND = "zip"
_PATH_FOLDER = "path_folder"


def _binary_download_schema(schema: JsonSchemaValue, model: type[SettingsModel]) -> None:
    _settings_schema(schema, model)
    path_folder = to_camel(_PATH_FOLDER)
    schema["allOf"] = [
        {
            "if": {"properties": {"kind": {"const": _ZIP_KIND}}},
            "then": {"required": [path_folder]},
            "else": {"properties": {path_folder: False}},
        }
    ]


class BinaryDownload(ToolModel):
    model_config = ConfigDict(json_schema_extra=_binary_download_schema)

    kind: Literal["msi", "exe", "zip"]
    resolver: Literal["release-assets"]
    metadata_url: Text
    asset_pattern: Annotated[Regex, Field(min_length=1)]
    verification: Literal["asset-digest"]
    arguments: list[str]
    path_folder: Optional[RelativeFolder] = None

    @model_validator(mode="after")
    def _path_folder_rule(self) -> Self:
        given = self.model_fields_set
        if self.kind == _ZIP_KIND and _PATH_FOLDER not in given:
            raise ValueError("a zip download needs pathFolder")
        if self.kind != _ZIP_KIND and _PATH_FOLDER in given:
            raise ValueError("only a zip download has pathFolder")
        return self


Download = Annotated[Union[ScriptDownload, BinaryDownload], Field(discriminator="kind")]


class WindowsDownload(ToolModel):
    msi: Download
    zip: Download


class NpmInstall(ToolModel):
    check: Text
    command: Command


class Windows(ToolModel):
    winget_id: Text
    portable_command: Annotated[RelativeFolder, Field(min_length=1)]
    npm_when_available: Optional[NpmInstall] = None
    download: WindowsDownload


# How to find and install one program; the helpers in helpers.json have no hint.
class InstallRecipe(ToolModel):
    check: Command
    windows: Optional[Windows]
    macos: Platform
    linux: Platform


class Install(InstallRecipe):
    hint: str


class OverseerRole(ToolModel):
    script: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*\.py$")]
    options: Annotated[str, Field(pattern=r"^[a-z][a-z0-9.-]*\.json$")]
    capabilities: UniqueItems[list[Literal["start", "wake"]]]


class MemberRole(ToolModel):
    script: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*\.py$")]
    options: Annotated[str, Field(pattern=r"^[a-z][a-z0-9.-]*\.json$")]
    capabilities: UniqueItems[list[Literal["container", "ssh-windows", "ssh-linux", "ssh-macos"]]]


class MemberResume(ToolModel):
    directory: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
    argument_prefix: Text


class IdentityEnvironment(ToolModel):
    local_presence_only: bool = False
    requires_terminal: bool = False
    prefixes: list[EnvironmentName] = Field(default_factory=list)
    config_variable: EnvironmentName | None = None
    directory: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")] | None = None
    reserved: list[EnvironmentName] = Field(default_factory=list)
    grant_prefixes: list[EnvironmentName] = Field(default_factory=list)
    clear_on_launch: list[EnvironmentName] = Field(default_factory=list)
    defaults: dict[EnvironmentName, str] = Field(default_factory=dict)
    probe_defaults: dict[EnvironmentName, str] = Field(default_factory=dict)
    guest_defaults: dict[EnvironmentName, str] = Field(default_factory=dict)


class ToolDescriptor(ToolModel):
    schema_version: SchemaVersion
    id: Name
    mcp_client_aliases: list[Text] = Field(default_factory=list)
    display_name: Text | None = None
    account_color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")] | None = None
    account_color_16: Annotated[str, Field(pattern=r"^(bright_)?(black|red|green|yellow|blue|magenta|cyan|white)$")] | None = None
    icon: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.svg$")] | None = None
    icon_text: Annotated[str, Field(min_length=1, max_length=1)] | None = None
    command: Executable
    config_env: EnvironmentName | None = None
    config_argument: Annotated[str, Field(pattern=r"^[^{}\r\n]*\{folder\}[^{}\r\n]*$", description="One profile argument with {folder}, used in place of configEnv.")] | None = None
    shared_signin: bool = Field(False, description="One sign-in per operating system user, shared by the tool's programs.")
    shared_signin_hint: Text | None = Field(None, description="Manual sign-out instructions and other programs that share the sign-in.")
    signin_args: list[str]
    signout_args: Annotated[list[Text], Field(min_length=1, description="Arguments for the tool's own sign-out command.")] | None = None
    signin_hint: list[Text] = Field(default_factory=list, description="Steps to show before opening a local sign-in window.")
    login_files: dict[Literal["ready", "link"], Annotated[str, Field(pattern=r"^\.?[A-Za-z0-9][A-Za-z0-9_.-]*$")]]
    local_login_file_only_on: UniqueItems[list[WorkerSystem]] = Field(default_factory=list, description="Host systems where loginFiles.ready is the only sign-in store.")
    foundry: Optional[Foundry]
    overseer: OverseerRole | None = None
    member: MemberRole | None = None
    member_resume: Optional[MemberResume] = None
    minimum_member_version: Optional[Text] = None
    version_banner: Optional[Annotated[str, Field(pattern=r"\{version\}", json_schema_extra={"format": "regex"}), AfterValidator(_version_banner)]] = None
    version_check_args: list[str] = Field(default_factory=list)
    identity_environment: Optional[IdentityEnvironment] = None
    allow_rules: Optional[UniqueItems[list[Text]]] = None
    account_settings: Optional[dict[str, dict[str, str]]] = None
    plugin: Plugin | None = None
    hooks: Hooks
    install: Install

    @field_validator("account_color", "account_color_16", "icon", "icon_text", mode="wrap")
    @classmethod
    def _optional_appearance(cls, value: object, validate: ValidatorFunctionWrapHandler) -> str | None:
        try:
            return validate(value)
        except ValidationError:
            return None

    @model_validator(mode="after")
    def _check_tool_requirements(self) -> Self:
        if self.overseer is None and self.member is None:
            raise ValueError("a tool needs an overseer or member section")
        if self.config_env is not None and self.config_argument is not None:
            raise ValueError("Choose either configEnv or configArgument.")
        if self.signout_args and not (self.has_profile_folder or self.shared_signin):
            raise ValueError("signoutArgs needs a profile folder or sharedSignin: true.")
        if (self.config_env is None) != (self.plugin is None):
            raise ValueError("Give configEnv and plugin together or leave both out.")
        if self.config_env is None:
            if self.overseer:
                raise ValueError("an overseer needs a plugin")
            if self.member and self.member.capabilities:
                raise ValueError("member placement capabilities need configEnv")
            if self.foundry:
                raise ValueError("Foundry needs configEnv")
        if self.local_login_file_only_on and "ready" not in self.login_files:
            raise ValueError("localLoginFileOnlyOn needs a loginFiles.ready entry")
        return self

    @property
    def title(self) -> str:
        return self.display_name or self.id

    @property
    def has_profile_folder(self) -> bool:
        return self.config_env is not None or self.config_argument is not None

    def profile_arguments(self, folder: str) -> list[str]:
        return [self.config_argument.replace("{folder}", folder)] if self.config_argument is not None else []

    def profile_environment(self, folder: str) -> dict[str, str]:
        return {self.config_env: folder} if self.config_env else {}

    def can_lead(self, placement: Placement) -> bool:
        return placement == "local" and self.overseer is not None and "start" in self.overseer.capabilities

    @property
    def presence_only(self) -> bool:
        return bool(self.identity_environment and self.identity_environment.local_presence_only and "ready" in self.login_files)


class CatalogTool(ToolModel):
    id: Name
    command: Executable
    config_env: EnvironmentName
    plugin: Plugin
    hooks: CatalogHooks
    install_hint: str


class PluginPin(ToolModel):
    marketplace: Name
    plugin_id: Text
    source: Text
    tag: Text
    commit: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]


class ToolsCatalog(ToolModel):
    schema_version: SchemaVersion
    tools: list[CatalogTool]
    wiki: Optional[PluginPin] = None


class HelpersCatalog(RootModel[dict[Name, InstallRecipe]]):
    model_config = ConfigDict(strict=True)


class PluginManifest(BaseModel):
    name: str
    version: str
