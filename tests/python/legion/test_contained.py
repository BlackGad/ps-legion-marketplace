import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest
from container_fakes import Containers
from dispatch_fakes import reserve
from pydantic import ValidationError
from test_dispatch import SESSION, DispatchBench
from test_dispatch import dispatch as dispatch_fixture

from legion.core import _home
from legion.services.accounts._launch import run_account_result
from legion.services.accounts._launchers import LauncherError
from legion.core._settings_models import Agent, ProjectSettings
from legion.services.dispatch import _contained, _security
from legion.services.dispatch._security import SecurityError

if sys.platform == "win32":
    import _winapi

# The dispatch bench fixture of test_dispatch.py, under the name the tests ask for.
dispatch = dispatch_fixture
LOGIN = {"claude": ".credentials.json", "codex": "auth.json"}


# A symlink, or a junction where Windows does not allow symlinks.
def link(path: Path, target: Path) -> None:
    try:
        path.symlink_to(target, target_is_directory=True)
    except OSError:
        if sys.platform != "win32":
            raise
        _winapi.CreateJunction(str(target), str(path))


def write_project(repo: Path, text: str) -> None:
    path = repo / ".legion" / "configuration" / "project.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def guest(home: Path, account: str = "claude-g", tool: str = "claude", **options: object) -> Agent:
    folder = home / ".legion" / "agents" / account
    folder.mkdir(parents=True, exist_ok=True)
    (folder / LOGIN.get(tool, "login")).write_text("{}", encoding="utf-8")
    return Agent.model_validate({"id": account, "tool": tool, "configDir": str(folder), "guest": True, **options})


@pytest.fixture
def containers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Containers:
    fakes = Containers(tmp_path / "fakes")
    fakes.on_path(monkeypatch)
    return fakes


# --- Settings ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("level", ["standard", "contained"])
def test_project_accepts_each_security_level(level: str) -> None:
    assert ProjectSettings.model_validate_json(json.dumps({"schemaVersion": 1, "securityLevel": level})).security_level == level


@pytest.mark.parametrize("value", ['"sentinel"', '"Contained"', "true", "null"])
def test_project_refuses_other_security_levels(value: str) -> None:
    with pytest.raises(ValidationError):
        ProjectSettings.model_validate_json('{"schemaVersion": 1, "securityLevel": ' + value + "}")


def test_account_guest_flag_is_a_boolean_that_may_be_omitted() -> None:
    assert Agent.model_validate({"id": "a", "tool": "claude", "configDir": "x"}).guest is None
    with pytest.raises(ValidationError):
        Agent.model_validate({"id": "a", "tool": "claude", "configDir": "x", "guest": "yes"})


# --- Level reader -----------------------------------------------------------------------------------------------


def test_missing_project_file_means_standard(tmp_path: Path) -> None:
    assert _security.security_level(tmp_path) == "standard"


@pytest.mark.parametrize(("text", "level"), [('{"schemaVersion": 1}', "standard"), ('{"schemaVersion": 1, "securityLevel": "contained"}', "contained")])
def test_reader_returns_the_stored_level(tmp_path: Path, text: str, level: str) -> None:
    write_project(tmp_path, text)
    assert _security.security_level(tmp_path) == level


@pytest.mark.parametrize("text", ['{"schemaVersion": 1, "securityLevel": "sentinel"}', "{not json", '{"schemaVersion": 2}'])
def test_invalid_project_file_is_refused(tmp_path: Path, text: str) -> None:
    write_project(tmp_path, text)
    with pytest.raises(SecurityError, match=r"project\.json is not valid"):
        _security.security_level(tmp_path)


def test_linked_project_folder_is_refused(tmp_path: Path) -> None:
    repo, elsewhere = tmp_path / "repo", tmp_path / "elsewhere"
    write_project(elsewhere, '{"schemaVersion": 1}')
    (repo / ".legion").mkdir(parents=True)
    link(repo / ".legion" / "configuration", elsewhere / ".legion" / "configuration")
    with pytest.raises(SecurityError, match="contains a link"):
        _security.security_level(repo)


# --- Guest accounts ---------------------------------------------------------------------------------------------


def test_designated_account_returns_its_resolved_folder(tmp_path: Path) -> None:
    agent = guest(tmp_path)
    assert _home.same_path(_security.guest_folder(tmp_path, agent, [agent]), _home.resolve_directory(Path(agent.config_dir)))


def test_codex_account_needs_its_auth_file(tmp_path: Path) -> None:
    agent = guest(tmp_path, "codex-g", "codex")
    assert _security.guest_folder(tmp_path, agent, [agent])


def changed(agent: Agent, **options: object) -> Agent:
    data = {**agent.model_dump(by_alias=True, exclude_none=True), **options}
    return Agent.model_validate({key: value for key, value in data.items() if value is not None})


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"guest": None}, "not a guest account"),
        ({"guest": False}, "not a guest account"),
        ({"command": "claude-wrapper"}, "custom command"),
        ({"provider": {"kind": "foundry", "endpoint": "https://example.invalid", "default": "d", "deployments": [{"name": "d"}]}}, "Foundry"),
    ],
)
def test_account_rules_refuse_unsupported_accounts(tmp_path: Path, options: dict[str, object], reason: str) -> None:
    agent = changed(guest(tmp_path), **options)
    with pytest.raises(SecurityError, match=reason):
        _security.guest_folder(tmp_path, agent, [agent])


def test_copilot_account_is_refused(tmp_path: Path) -> None:
    agent = guest(tmp_path, "copilot-g", "copilot")
    with pytest.raises(SecurityError, match="Claude Code and Codex"):
        _security.guest_folder(tmp_path, agent, [agent])


def test_account_without_a_file_backed_login_is_refused(tmp_path: Path) -> None:
    agent = guest(tmp_path)
    (Path(agent.config_dir) / ".credentials.json").unlink()
    with pytest.raises(SecurityError, match="file-backed login"):
        _security.guest_folder(tmp_path, agent, [agent])


def test_account_folder_may_not_be_the_host_tool_folder(tmp_path: Path) -> None:
    host = tmp_path / ".claude"
    host.mkdir()
    (host / ".credentials.json").write_text("{}", encoding="utf-8")
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(host), "guest": True})
    with pytest.raises(SecurityError, match="host"):
        _security.guest_folder(tmp_path, agent, [agent])


@pytest.mark.parametrize("folder", ["", ".legion", ".legion/state", ".legion/configuration", ".ssh", ".aws/profile"])
def test_account_folder_may_not_hold_or_sit_in_owner_data(tmp_path: Path, folder: str) -> None:
    path = tmp_path / folder
    path.mkdir(parents=True, exist_ok=True)
    (path / ".credentials.json").write_text("{}", encoding="utf-8")
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(path), "guest": True})
    with pytest.raises(SecurityError, match="owner"):
        _security.guest_folder(tmp_path, agent, [agent])


def test_account_folder_may_not_hold_the_home_above_it(tmp_path: Path) -> None:
    parent = tmp_path.parent
    (parent / ".credentials.json").write_text("{}", encoding="utf-8")
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(parent), "guest": True})
    try:
        with pytest.raises(SecurityError, match="owner"):
            _security.guest_folder(tmp_path, agent, [agent])
    finally:
        (parent / ".credentials.json").unlink()


@pytest.mark.parametrize("other", ["same", "inside", "above"])
def test_account_folder_may_not_overlap_another_account(tmp_path: Path, other: str) -> None:
    agent = guest(tmp_path)
    folder = Path(agent.config_dir)
    path = {"same": folder, "inside": folder / "nested", "above": folder.parent}[other]
    neighbour = Agent.model_validate({"id": "codex-a", "tool": "codex", "configDir": str(path)})
    with pytest.raises(SecurityError, match="codex-a"):
        _security.guest_folder(tmp_path, agent, [agent, neighbour])


def test_account_folder_may_not_be_linked(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / ".credentials.json").write_text("{}", encoding="utf-8")
    agents = tmp_path / ".legion" / "agents"
    agents.mkdir(parents=True)
    link(agents / "claude-g", real)
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(agents / "claude-g"), "guest": True})
    with pytest.raises(SecurityError, match="contains a link"):
        _security.guest_folder(tmp_path, agent, [agent])


def test_alias_of_another_accounts_folder_is_an_overlap(tmp_path: Path) -> None:
    agent = guest(tmp_path)
    alias = tmp_path / "alias"
    link(alias, Path(agent.config_dir))
    neighbour = Agent.model_validate({"id": "claude-b", "tool": "claude", "configDir": str(alias)})
    with pytest.raises(SecurityError, match="claude-b"):
        _security.guest_folder(tmp_path, agent, [agent, neighbour])


# --- Preflight --------------------------------------------------------------------------------------------------


def test_preflight_builds_the_image_once_and_reports_its_id(containers: Containers) -> None:
    first = _contained.preflight()
    second = _contained.preflight()
    assert first == second
    assert first.image == "sha256:" + "cd" * 32
    assert first.tag.startswith("legion-member:")
    assert len(containers.builds()) == 1
    build = containers.builds()[0]
    assert "--file" in build
    assert not [call for call in containers.calls() if call[1] == "run"]


def test_preflight_never_calls_up(containers: Containers) -> None:
    _contained.preflight()
    assert not [call for call in containers.calls() if call[0] == "devcontainer" and call[1] == "up"]


@pytest.mark.parametrize("name", ["docker", "devcontainer"])
def test_preflight_names_the_missing_tool(containers: Containers, name: str) -> None:
    containers.remove(name)
    with pytest.raises(SecurityError, match=name):
        _contained.preflight()
    assert not containers.builds()


@pytest.mark.parametrize("endpoint", ["tcp://203.0.113.5:2375", "ssh://owner@host.invalid", "https://host.invalid"])
def test_preflight_refuses_a_remote_docker_endpoint(containers: Containers, endpoint: str) -> None:
    containers.set_endpoint(endpoint)
    with pytest.raises(SecurityError, match="local"):
        _contained.preflight()
    assert not containers.builds()


@pytest.mark.usefixtures("containers")
def test_preflight_refuses_a_remote_docker_host_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCKER_HOST", "tcp://203.0.113.5:2375")
    with pytest.raises(SecurityError, match="local"):
        _contained.preflight()


@pytest.mark.parametrize("endpoint", ["unix:///var/run/docker.sock", "npipe:////./pipe/docker_engine"])
def test_preflight_accepts_local_endpoints(containers: Containers, endpoint: str) -> None:
    containers.set_endpoint(endpoint)
    assert _contained.preflight().image


def test_failed_build_is_a_refusal(containers: Containers) -> None:
    containers.fail_build()
    with pytest.raises(SecurityError, match="build"):
        _contained.preflight()


@pytest.mark.parametrize(
    ("config", "reason"),
    [
        ({"User": ""}, "non-root"),
        ({"User": "root"}, "non-root"),
        ({"User": "0:0"}, "non-root"),
        ({"Volumes": {"/data": {}}}, "volumes"),
        ({"Labels": {"devcontainer.metadata": json.dumps([{"privileged": True}])}}, "privileged"),
        ({"Labels": {"devcontainer.metadata": json.dumps([{"postStartCommand": "id"}])}}, "postStartCommand"),
        ({"Labels": {"devcontainer.metadata": "not json"}}, "metadata"),
    ],
)
def test_image_that_is_not_closed_is_refused(containers: Containers, config: dict[str, object], reason: str) -> None:
    containers.set_image(**config)
    with pytest.raises(SecurityError, match=reason):
        _contained.preflight()


def copy_definition(tmp_path: Path) -> Path:
    folder = tmp_path / "definition"
    shutil.copytree(_contained.DEFINITION, folder)
    return folder


def test_packaged_definition_has_a_digest_pinned_base_and_a_closed_profile() -> None:
    assert _contained.definition_issues(_contained.DEFINITION) == []


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        ("privileged", True, "privileged"),
        ("initializeCommand", "id", "initializeCommand"),
        ("postCreateCommand", "id", "postCreateCommand"),
        ("mounts", ["source=/,target=/host,type=bind"], "mounts"),
        ("forwardPorts", [80], "forwardPorts"),
        ("features", {"x": {}}, "features"),
        ("dockerComposeFile", "c.yml", "dockerComposeFile"),
        ("capAdd", ["SYS_ADMIN"], "capAdd"),
        ("runArgs", ["--privileged"], "runArgs"),
        ("runArgs", ["--network=host"], "runArgs"),
        ("runArgs", ["--device=/dev/fuse"], "runArgs"),
    ],
)
def test_definition_outside_the_closed_profile_is_refused(tmp_path: Path, key: str, value: object, reason: str) -> None:
    folder = copy_definition(tmp_path)
    path = folder / "devcontainer.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config[key] = value
    path.write_text(json.dumps(config), encoding="utf-8")
    assert any(reason in issue for issue in _contained.definition_issues(folder))


def test_rendered_keys_are_allowed_only_when_the_runner_names_them() -> None:
    config = {"workspaceMount": "x", "mounts": []}
    assert _contained.profile_issues(config)
    assert not _contained.profile_issues(config, rendered=frozenset({"workspaceMount", "mounts"}))


def test_base_image_without_a_digest_is_refused(tmp_path: Path) -> None:
    folder = copy_definition(tmp_path)
    dockerfile = folder / "Dockerfile"
    lines = [line.split("@sha256:")[0] if line.startswith("FROM ") else line for line in dockerfile.read_text(encoding="utf-8").splitlines()]
    dockerfile.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert any("digest" in issue for issue in _contained.definition_issues(folder))


def test_tampered_definition_stops_preflight_before_any_docker_call(tmp_path: Path, containers: Containers) -> None:
    folder = copy_definition(tmp_path)
    (folder / "devcontainer.json").write_text('{"privileged": true}', encoding="utf-8")
    with pytest.raises(SecurityError, match="privileged"):
        _contained.preflight(folder)
    assert containers.calls() == []


@pytest.mark.usefixtures("containers")
def test_changed_definition_builds_a_new_tag(tmp_path: Path) -> None:
    first = _contained.preflight()
    folder = copy_definition(tmp_path)
    (folder / "Dockerfile").write_text((folder / "Dockerfile").read_text(encoding="utf-8") + "\nENV EXTRA=1\n", encoding="utf-8")
    assert _contained.preflight(folder).tag != first.tag


# --- Admission --------------------------------------------------------------------------------------------------


def configure_guest(bench: DispatchBench, *, level: str | None = "contained") -> Agent:
    settings = _home.settings_path(bench.home)
    data = json.loads(settings.read_text(encoding="utf-8"))
    agent = guest(bench.home, "claude-g")
    data["agents"].append(agent.model_dump(by_alias=True, exclude_none=True))
    settings.write_text(json.dumps(data), encoding="utf-8")
    if level is not None:
        write_project(bench.repo, json.dumps({"schemaVersion": 1, "securityLevel": level}))
    return agent


def journal_rows(bench: DispatchBench) -> list[tuple[str, dict[str, object]]]:
    with sqlite3.connect(_home.dispatch_journal(bench.home)) as db:
        return [(id, json.loads(launch)) for id, launch in db.execute("SELECT id, launch FROM dispatches ORDER BY requested_at")]


def test_standard_dispatch_makes_no_docker_call_and_records_standard(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    containers.on_path(monkeypatch)
    dispatch.start("plain")
    assert dispatch.wait("plain").returncode == 0
    assert containers.calls() == []
    assert journal_rows(dispatch)[0][1]["security"] == "standard"


def test_contained_dispatch_runs_preflight_and_records_level_image_and_folder(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch)
    receipt = dispatch.start("boxed", account="claude-g")
    assert receipt["tool"] == "claude"
    ((_, launch),) = journal_rows(dispatch)
    assert launch["security"] == "contained"
    assert launch["image"] == "sha256:" + "cd" * 32
    assert len(containers.builds()) == 1
    assert Path(agent.config_dir).is_dir()


@pytest.mark.usefixtures("containers")
def test_contained_dispatch_never_starts_a_host_process(dispatch: DispatchBench) -> None:
    configure_guest(dispatch)
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed")
    assert result.returncode != 0
    assert "no fallback to the host" in result.stdout
    assert not (dispatch.temp / "starts").exists()


def test_contained_dispatch_refuses_when_docker_is_missing_before_reserving(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    containers.remove("docker")
    dispatch.refuse("boxed", "docker", account="claude-g")
    assert not _home.dispatch_journal(dispatch.home).exists()


@pytest.mark.usefixtures("containers")
def test_contained_dispatch_refuses_an_account_that_is_not_a_guest(dispatch: DispatchBench) -> None:
    configure_guest(dispatch)
    dispatch.refuse("boxed", "not a guest account", account="claude-a")
    assert not _home.dispatch_journal(dispatch.home).exists()


def test_invalid_project_file_refuses_admission(dispatch: DispatchBench, containers: Containers) -> None:
    write_project(dispatch.repo, '{"schemaVersion": 1, "securityLevel": "sentinel"}')
    dispatch.refuse("plain", "project.json is not valid")
    assert containers.calls() == []


@pytest.mark.usefixtures("containers")
def test_a_guest_account_is_refused_for_a_standard_repository(dispatch: DispatchBench) -> None:
    configure_guest(dispatch, level=None)
    dispatch.refuse("plain", "Contained members only", account="claude-g")


@pytest.mark.usefixtures("containers")
def test_guest_account_is_used_by_one_dispatch_at_a_time(dispatch: DispatchBench) -> None:
    configure_guest(dispatch)
    # The Contained runner is not available yet, so an instant failure would free the account; hold it with a reserved row.
    assert reserve(dispatch.home, "first", account="claude-g", repo=dispatch.repo)
    dispatch.refuse("second", "already in use by dispatch first", account="claude-g")


@pytest.mark.usefixtures("containers")
def test_repeat_with_a_changed_level_is_refused(dispatch: DispatchBench) -> None:
    configure_guest(dispatch)
    dispatch.start("boxed", account="claude-g")
    assert dispatch.start("boxed", account="claude-g")["skip"]
    write_project(dispatch.repo, '{"schemaVersion": 1}')
    dispatch.refuse("boxed", "exists with other inputs", account="claude-g")


def test_old_rows_without_a_level_repeat_and_resume_as_standard(dispatch: DispatchBench) -> None:
    dispatch.start("old")
    assert dispatch.wait("old").returncode == 0
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        (launch,) = db.execute("SELECT launch FROM dispatches").fetchone()
        stored = json.loads(launch)
        del stored["security"]
        db.execute("UPDATE dispatches SET launch = ?, session_id = ?", (json.dumps(stored), SESSION))
    assert dispatch.start("old")["skip"]
    assert not dispatch.start("next", resume="old")["skip"]


def test_resume_across_levels_is_refused(dispatch: DispatchBench) -> None:
    dispatch.start("plain")
    assert dispatch.wait("plain").returncode == 0
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        (launch,) = db.execute("SELECT launch FROM dispatches").fetchone()
        db.execute("UPDATE dispatches SET launch = ?, session_id = ?", (json.dumps({**json.loads(launch), "security": "contained"}), SESSION))
    dispatch.refuse("next", "cannot resume", resume="plain")


def test_host_launch_of_a_guest_account_is_refused(dispatch: DispatchBench) -> None:
    configure_guest(dispatch, level=None)
    with pytest.raises(LauncherError, match="Contained members only"):
        run_account_result("claude-g", [], dispatch.home)
