import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psutil
import pytest
from click.testing import CliRunner
from container_fakes import Containers
from dispatch_fakes import hold_attachment_open, reserve
from launcher_fakes import only_on_path
from ssh_fake import Workers
from test_dispatch import (
    BRIEF_TEXT,
    SESSION,
    DispatchBench,
    codex_metadata,
    git,
)
from test_dispatch import dispatch as dispatch_fixture
from test_lifecycle import Lifecycle
from test_lifecycle import lifecycle as lifecycle_fixture

from legion.cli import main
from legion.core import _home, _stop_event
from legion.core._exchange_archive import EXCHANGE_PROTOCOL, INPUT_LAUNCH, INPUT_PACK
from legion.core._run import hidden_creation_flags
from legion.core._plugin import PLUGIN_ROOT
from legion.services.accounts._launch import run_account_result
from legion.services.accounts._launchers import LauncherError
from legion.core._settings_models import Agent
from settings_fakes import settings_for
from legion.services.dispatch import (
    DispatchError,
    _attachments,
    _contained,
    _target_git,
    _contained_up,
    _exchange,
    _journal,
    _security,
    close_dispatch as close_run,
    collect as collect_run,
    progress as read_progress,
)
from legion.services.dispatch._security import SecurityError
from legion.services.dispatch._exchange import CollectError
from legion.services.installation import _uv_tool
from legion.services.limits import limit_reached_line

if sys.platform == "win32":
    import _winapi

pytestmark = pytest.mark.integration

# The dispatch bench fixture of test_dispatch.py, under the name the tests ask for.
dispatch = dispatch_fixture
lifecycle = lifecycle_fixture
LOGIN = {"claude": ".credentials.json", "codex": "auth.json"}
GUEST_TOKEN = "a" * 32
# Startup runs Git and two detached Python processes before the Docker checks.
CONTAINED_WAIT = "120"


def wait_for_guest_file(path: Path) -> None:
    deadline = time.monotonic() + 75
    while not path.is_file():
        if time.monotonic() >= deadline:
            pytest.fail(f"the Docker fixture did not create {path.name}")
        time.sleep(0.05)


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
    return Agent.model_validate({"id": account, "tool": tool, "configDir": str(folder), "worker": "container", **options})


@pytest.fixture
def containers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Containers]:
    fakes = Containers(tmp_path / "fakes")
    fakes.on_path(monkeypatch)
    yield fakes
    home = tmp_path / "home"
    _journal.stop_idle_containers(home)
    deadline = time.monotonic() + 10
    while any(pid != os.getpid() for pid in _stop_event.running(home)):
        assert time.monotonic() < deadline
        time.sleep(0.05)


# --- Project reader ----------------------------------------------------------------------------------------------


def test_missing_project_file_keeps_the_default_schema_version(tmp_path: Path) -> None:
    assert _security.project_settings(tmp_path).schema_version == 1


@pytest.mark.parametrize("text", ['{"schemaVersion": 1, "securityLevel": "standard"}', "{not json", '{"schemaVersion": 2}'])
def test_invalid_project_file_is_refused(tmp_path: Path, text: str) -> None:
    write_project(tmp_path, text)
    with pytest.raises(SecurityError, match=r"project\.json is not valid"):
        _security.project_settings(tmp_path)


def test_linked_project_folder_is_refused(tmp_path: Path) -> None:
    repo, elsewhere = tmp_path / "repo", tmp_path / "elsewhere"
    write_project(elsewhere, '{"schemaVersion": 1}')
    (repo / ".legion").mkdir(parents=True)
    link(repo / ".legion" / "configuration", elsewhere / ".legion" / "configuration")
    with pytest.raises(SecurityError, match="contains a link"):
        _security.project_settings(repo)


# --- Guest accounts ---------------------------------------------------------------------------------------------


def test_designated_account_returns_its_resolved_folder(tmp_path: Path) -> None:
    agent = guest(tmp_path)
    assert _home.same_path(_security.guest_folder(tmp_path, agent, settings_for(agent)), _home.resolve_directory(Path(agent.config_dir)))


def test_codex_account_needs_its_auth_file(tmp_path: Path) -> None:
    agent = guest(tmp_path, "codex-g", "codex")
    assert _security.guest_folder(tmp_path, agent, settings_for(agent))


def test_only_a_container_account_can_supply_a_mount(tmp_path: Path) -> None:
    agent = guest(tmp_path).model_copy(update={"worker": None})
    with pytest.raises(SecurityError, match="not a container account"):
        _security.container_folder(tmp_path, agent, settings_for(agent))


def test_account_without_a_file_backed_login_is_refused(tmp_path: Path) -> None:
    agent = guest(tmp_path)
    folder = Path(agent.config_dir)
    (folder / ".credentials.json").unlink()
    assert _security.container_folder(tmp_path, agent, settings_for(agent)) == folder.resolve()
    with pytest.raises(SecurityError, match="file-backed login"):
        _security.guest_folder(tmp_path, agent, settings_for(agent))


def test_account_folder_may_not_be_the_host_tool_folder(tmp_path: Path) -> None:
    host = tmp_path / ".claude"
    host.mkdir()
    (host / ".credentials.json").write_text("{}", encoding="utf-8")
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(host), "worker": "container"})
    with pytest.raises(SecurityError, match="host"):
        _security.guest_folder(tmp_path, agent, settings_for(agent))


@pytest.mark.parametrize("folder", ["", ".legion", ".legion/state", ".legion/configuration", ".ssh", ".aws/profile"])
def test_account_folder_may_not_hold_or_sit_in_owner_data(tmp_path: Path, folder: str) -> None:
    path = tmp_path / folder
    path.mkdir(parents=True, exist_ok=True)
    (path / ".credentials.json").write_text("{}", encoding="utf-8")
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(path), "worker": "container"})
    with pytest.raises(SecurityError, match="owner"):
        _security.guest_folder(tmp_path, agent, settings_for(agent))


def test_account_folder_may_not_hold_the_home_above_it(tmp_path: Path) -> None:
    parent = tmp_path.parent
    (parent / ".credentials.json").write_text("{}", encoding="utf-8")
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(parent), "worker": "container"})
    try:
        with pytest.raises(SecurityError, match="owner"):
            _security.guest_folder(tmp_path, agent, settings_for(agent))
    finally:
        (parent / ".credentials.json").unlink()


@pytest.mark.parametrize("other", ["same", "inside", "above"])
def test_account_folder_may_not_overlap_another_account(tmp_path: Path, other: str) -> None:
    agent = guest(tmp_path)
    folder = Path(agent.config_dir)
    path = {"same": folder, "inside": folder / "nested", "above": folder.parent}[other]
    neighbour = Agent.model_validate({"id": "codex-a", "tool": "codex", "configDir": str(path)})
    with pytest.raises(SecurityError, match="codex-a"):
        _security.guest_folder(tmp_path, agent, settings_for(agent, neighbour))


def test_account_folder_may_not_be_linked(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / ".credentials.json").write_text("{}", encoding="utf-8")
    agents = tmp_path / ".legion" / "agents"
    agents.mkdir(parents=True)
    link(agents / "claude-g", real)
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(agents / "claude-g"), "worker": "container"})
    with pytest.raises(SecurityError, match="contains a link"):
        _security.guest_folder(tmp_path, agent, settings_for(agent))


def test_alias_of_another_accounts_folder_is_an_overlap(tmp_path: Path) -> None:
    agent = guest(tmp_path)
    alias = tmp_path / "alias"
    link(alias, Path(agent.config_dir))
    neighbour = Agent.model_validate({"id": "claude-b", "tool": "claude", "configDir": str(alias)})
    with pytest.raises(SecurityError, match="claude-b"):
        _security.guest_folder(tmp_path, agent, settings_for(agent, neighbour))


# --- Preflight --------------------------------------------------------------------------------------------------


def test_preflight_builds_and_reports_the_built_image_id_and_endpoint(containers: Containers) -> None:
    first = _contained.preflight()
    assert first.image == "sha256:" + "cd" * 32
    assert first.tag.startswith("legion-member:")
    assert first.endpoint == "unix:///var/run/docker.sock"
    (build,) = containers.builds()
    assert "--file" in build
    assert "--iidfile" in build
    # The image is checked by the ID the build returned, never by the tag.
    inspected = [call for call in containers.calls() if "inspect" in call and "image" in call]
    assert inspected[-1][-1] == first.image


def test_every_docker_call_uses_the_verified_endpoint(containers: Containers) -> None:
    _contained.preflight()
    docker_calls = [call for call in containers.calls() if call[0] == "docker" and "context" not in call]
    assert docker_calls
    assert all(call[1:3] == ["--host", "unix:///var/run/docker.sock"] for call in docker_calls)


def test_preflight_never_calls_up(containers: Containers) -> None:
    _contained.preflight()
    assert not [call for call in containers.calls() if call[0] == "devcontainer" and call[1] == "up"]
    assert not [call for call in containers.calls() if "run" in call[1:3]]


@pytest.mark.parametrize("name", ["docker", "devcontainer"])
def test_preflight_names_the_missing_tool(containers: Containers, name: str) -> None:
    containers.remove(name)
    with pytest.raises(SecurityError, match=name):
        _contained.preflight()
    assert not containers.builds()


@pytest.mark.parametrize(
    "endpoint",
    ["tcp://203.0.113.5:2375", "ssh://owner@host.invalid", "https://host.invalid", "npipe:////host.invalid/pipe/docker", "npipe://remote-host/pipe/docker_engine", "unix://relative.sock"],
)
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


@pytest.mark.usefixtures("containers")
def test_preflight_refuses_two_docker_selections_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    monkeypatch.setenv("DOCKER_CONTEXT", "remote")
    with pytest.raises(SecurityError, match="unambiguous"):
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
        ({"User": "other"}, "member"),
        ({"WorkingDir": "/unexpected"}, "working directory"),
        ({"Healthcheck": {"Test": ["CMD-SHELL", "id"]}}, "health check"),
        ({"Volumes": {"/data": {}}}, "volumes"),
        ({"Entrypoint": ["/bin/sh"]}, "entrypoint"),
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


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"runArgs": []}, "runArgs must hold"),
        ({"runArgs": ["--cap-drop=ALL"]}, "runArgs must hold"),
        ({"runArgs": None}, "runArgs must hold"),
        ({"containerUser": "root"}, "containerUser must name a non-root user"),
        ({"remoteUser": "0"}, "remoteUser must name a non-root user"),
        ({"remoteUser": None}, "remoteUser must name a non-root user"),
        ({"remoteUser": "someone-else"}, "remoteUser must name a non-root user (member)"),
        ({"updateRemoteUserUID": True}, "updateRemoteUserUID must be false"),
        ({"overrideCommand": False}, "overrideCommand must be true"),
    ],
)
def test_definition_missing_a_required_value_is_refused(tmp_path: Path, change: dict[str, object], reason: str) -> None:
    folder = copy_definition(tmp_path)
    path = folder / "devcontainer.json"
    config = {**json.loads(path.read_text(encoding="utf-8")), **change}
    path.write_text(json.dumps({key: value for key, value in config.items() if value is not None}), encoding="utf-8")
    assert any(reason in issue for issue in _contained.definition_issues(folder))


def test_packaged_base_digest_is_not_a_placeholder() -> None:
    assert "sha256:" + "0" * 64 not in (_contained.DEFINITION / "Dockerfile.legion").read_text(encoding="utf-8")


def test_image_carries_the_hooks_and_the_code_they_import() -> None:
    dockerfile = (_contained.DEFINITION / "Dockerfile").read_text(encoding="utf-8")
    for destination in ("/opt/legion/plugin/hooks", "/opt/legion/plugin/plugin.json", "/opt/legion/plugin/src/legion"):
        assert f" {destination}\n" in dockerfile.replace("\r\n", "\n") + "\n"
    # The hook entry resolves the package beside it exactly as the image lays it out.
    assert "src" in (PLUGIN_ROOT / "hooks" / "session_start.py").read_text(encoding="utf-8")
    assert (_contained.PACKAGE / "hook" / "__init__.py").is_file()
    assert (PLUGIN_ROOT / "hooks" / "hooks.json").is_file()


def test_rendered_keys_are_allowed_only_when_the_runner_names_them() -> None:
    config = {"workspaceMount": "x", "mounts": []}
    assert _contained.profile_issues(config)
    assert not _contained.profile_issues(config, rendered=frozenset({"workspaceMount", "mounts"}))


def test_base_image_without_a_digest_is_refused(tmp_path: Path) -> None:
    folder = copy_definition(tmp_path)
    dockerfile = folder / "Dockerfile.legion"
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


def configure_guest(bench: DispatchBench, *, tool: str = "claude") -> Agent:
    git(bench.repo, "config", "user.name", "Fixture")
    git(bench.repo, "config", "user.email", "fixture@example.invalid")
    settings = _home.settings_path(bench.home)
    data = json.loads(settings.read_text(encoding="utf-8"))
    agent = guest(bench.home, f"{tool}-g", tool)
    data["agents"].append(agent.model_dump(by_alias=True, exclude_none=True))
    settings.write_text(json.dumps(data), encoding="utf-8")
    return agent


def journal_rows(bench: DispatchBench) -> list[tuple[str, dict[str, object]]]:
    with sqlite3.connect(_home.dispatch_journal(bench.home)) as db:
        return [(id, json.loads(launch)) for id, launch in db.execute("SELECT id, launch FROM dispatches ORDER BY requested_at")]


def test_standard_dispatch_makes_no_docker_call_and_records_standard(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    containers.on_path(monkeypatch)
    (dispatch.repo / "Dockerfile.legion").write_text("unapproved", encoding="utf-8")
    dispatch.start("plain")
    assert dispatch.wait("plain").returncode == 0
    assert containers.calls() == []
    assert journal_rows(dispatch)[0][1]["worker"] == "local"


def test_one_repository_admits_local_container_and_qualified_ssh_accounts(dispatch: DispatchBench, containers: Containers, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = configure_guest(dispatch)
    path = _home.settings_path(dispatch.home)
    data = json.loads(path.read_text(encoding="utf-8"))
    identity = "a" * 32
    data["workers"] = [{"id": "container", "identity": identity}]
    data["agents"].append({"id": "codex-remote", "tool": "codex", "worker": "ssh:container"})
    path.write_text(json.dumps(data), encoding="utf-8")
    write_project(dispatch.repo, '{"schemaVersion": 1}')

    dispatch.start("local")
    assert dispatch.wait("local").returncode == 0
    assert containers.calls() == []

    receipt = dispatch.start("boxed", account="claude-g")
    assert receipt["tool"] == "claude"
    assert receipt["guest_check_pending"] is True
    launch = dict(journal_rows(dispatch))["boxed"]
    assert launch["worker"] == "container"
    assert launch["image"] == "sha256:" + "cd" * 32
    assert len(containers.builds()) == 1
    capture = json.loads((containers.state / "build.json").read_bytes())
    assert capture["dockerfile"].startswith("FROM python:3.12-slim-bookworm@sha256:")
    assert "COPY toolchain.sh" in capture["dockerfile"]
    assert "apt-get install" in capture["script"]
    assert Path(agent.config_dir).is_dir()
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0

    workers = Workers(tmp_path)
    hello = {"protocol": EXCHANGE_PROTOCOL, "os": "linux", "root": "/worker/run", "identity": identity}
    account = {"state": "ok", "tool": "codex"}
    # Admission succeeds. Refuse the later stage so this case needs no second worker-process fixture.
    worker_script = f"""import json, sys
verb = sys.argv[2]
if verb == "probe":
    raise SystemExit(1)
if verb == "stage":
    sys.stdin.buffer.read()
    raise SystemExit(1)
if verb == "discard":
    print("absent")
else:
    print(json.dumps({hello!r} if verb == "hello" else {account!r}))
"""
    workers.add("container", legion=worker_script)
    monkeypatch.setenv("PATH", os.pathsep.join([str(workers.bin), os.environ["PATH"]]))
    before = containers.calls()
    dispatch.start("remote", account="codex-remote", worktree=second_worktree(dispatch))
    records = dict(journal_rows(dispatch))
    assert records["local"]["worker"] == "local"
    assert records["remote"]["worker"] == "ssh:container"
    assert records["remote"]["identity"] == identity
    assert dispatch.wait("remote").returncode == 1
    remote = data["agents"][-1]
    remote.update(worker="container", configDir=str(dispatch.home / "elsewhere"))
    path.write_text(json.dumps(data), encoding="utf-8")
    collect_run(dispatch.home, "remote", codex_thread=SESSION)
    assert "remote" not in dict(journal_rows(dispatch))["remote"]
    assert containers.calls() == before


@pytest.mark.parametrize(("limit_id", "model"), [("codex", None), ("chosen-model", "chosen-model")])
def test_contained_checks_the_verified_guest_before_its_member_command(dispatch: DispatchBench, containers: Containers, limit_id: str, model: str | None) -> None:
    agent = configure_guest(dispatch, tool="codex")
    reset = datetime.now(UTC) + timedelta(hours=1)
    codex_metadata(containers.state / "probe.json", 100, reset, limit_id=limit_id)
    receipt = dispatch.start("boxed", account=agent.id, model=model)
    assert receipt["guest_check_pending"] is True
    assert "limits" not in receipt
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    line = limit_reached_line(agent.id, reset)
    assert result.returncode == 1, result.stdout
    assert line in result.stdout
    assert not (dispatch.temp / "boxed.md").exists()
    assert not (containers.state / "member.json").exists()
    assert not (dispatch.home.parent / "probe/calls").exists()
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        assert db.execute("SELECT state, exit_code, session_id, reason FROM dispatches WHERE id = 'boxed'").fetchone() == ("failed", None, None, line)
    calls = containers.calls()
    verify = next(i for i, call in enumerate(calls) if call[3:4] == ["inspect"])
    probe = next(i for i, call in enumerate(calls) if "probe" in call)
    assert verify < probe
    assert calls[probe][3:9] == ["exec", "--interactive", "--user", "member", "--workdir", "/"]
    assert calls[probe][10:12] == ["/usr/bin/env", "-i"]
    assert "CODEX_HOME=/member/account" in calls[probe]
    assert "/usr/local/bin/codex" in calls[probe]
    assert not any("bundle" in call for call in calls)
    assert not list(containers.state.glob("*.container"))
    assert not list(dispatch.temp.glob("contained-*"))
    assert dispatch.start("boxed", account=agent.id, model=model)["guest_check_pending"] is True
    assert not any("stage" in call for call in calls)
    # A reading taken before the member starts blocks only that run: the next dispatch probes the guest again.
    probes = sum("probe" in call for call in containers.calls())
    dispatch.start("again", account=agent.id, model=model)
    assert line in dispatch.wait("again", CONTAINED_WAIT).stdout
    assert sum("probe" in call for call in containers.calls()) == probes + 1


def test_explicit_guest_limits_do_not_use_a_busy_stopped_or_unverified_container(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch, tool="codex")
    assert_guest_check_unavailable(dispatch, containers, agent.id)
    hold = containers.state / "hold-member"
    hold.touch()
    try:
        dispatch.start("boxed", account=agent.id)
        wait_for_guest_file(containers.state / "member-entered")
        assert_guest_check_unavailable(dispatch, containers, agent.id)
    finally:
        hold.unlink(missing_ok=True)
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0
    (container,) = containers.state.glob("*.container")
    record = json.loads(container.read_text(encoding="utf-8"))
    assert record["State"]["Running"] is False
    assert_guest_check_unavailable(dispatch, containers, agent.id)
    record["State"]["Running"] = True
    record["Mounts"] = []
    container.write_text(json.dumps(record), encoding="utf-8")
    assert_guest_check_unavailable(dispatch, containers, agent.id)


def assert_guest_check_unavailable(dispatch: DispatchBench, containers: Containers, account: str) -> None:
    calls = containers.calls()
    result = CliRunner().invoke(main, ["--home", str(dispatch.home), "limits", "--id", account, "--json"])
    assert result.exit_code == 0, result.output
    (reading,) = json.loads(result.output)
    assert reading["reason"] == "container check unavailable"
    assert containers.calls() == calls
    assert not (dispatch.home.parent / "probe/calls").exists()


def test_contained_dispatch_checks_the_container_before_running_the_guest(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "lose-stop-reply").touch()
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    calls = containers.calls()
    endpoint = "unix:///var/run/docker.sock"
    assert all(call[1:3] == ["--host", endpoint] for call in calls if call[0] == "docker" and call[1] != "context")
    operations = [call[3] if call[0] == "docker" and call[1] == "--host" else call[1] for call in calls]
    assert operations.index("up") < operations.index("inspect") < operations.index("exec")
    verbs = [call[call.index("/opt/legion/guest.py") + 1] for call in calls if "/opt/legion/guest.py" in call]
    assert verbs.index("probe") < verbs.index("stage-inputs") < verbs.index("checkout") < verbs.index("start")
    assert verbs.count("start") == 1
    assert operations.count("stop") == 1
    assert operations.index("stop") < operations.index("cp")
    assert "inspect" in operations[operations.index("stop") + 1 : operations.index("cp")]
    assert "start" not in operations
    assert "discard" not in verbs
    member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    assert (containers.state / "up-endpoint").read_text(encoding="utf-8") == endpoint
    assert not (dispatch.temp / "starts").exists()
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "guest result"
    assert git(dispatch.repo, "log", "-1", "--format=%s") == "initial"
    report = (dispatch.temp / "boxed.md").read_text(encoding="utf-8")
    assert report == "guest report\n"
    assert "guest fallback" in (dispatch.temp / "boxed.md.stdout.md").read_text(encoding="utf-8")
    assert f"session: {SESSION}" in result.stdout
    assert member["stdin"] == member["brief"] == BRIEF_TEXT
    assert str(dispatch.worktree) not in " ".join(member["argv"])
    assert dispatch.start("boxed", account="claude-g")["skip"]
    assert sum(call[:2] == ["devcontainer", "up"] for call in containers.calls()) == 1
    assert len(list(containers.state.glob("*.container"))) == 1
    assert {mount["Destination"]: mount["RW"] for mount in member["mounts"]} == {"/member/account": True}
    assert list(dispatch.temp.glob("contained-*")) == []


def test_contained_build_with_no_commit_collects_report_without_import(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "no-commit").touch()
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    assert (dispatch.temp / "boxed.md").is_file()
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
    assert not any("bundle" in call for call in containers.calls())


@pytest.mark.parametrize(("level", "changed"), [("standard", False), ("standard", True), ("contained", False)])
@pytest.mark.usefixtures("containers")
def test_attachment_copy_allows_competing_admission(
    dispatch: DispatchBench,
    tmp_path: Path,
    level: str,
    changed: bool,
) -> None:
    account = configure_guest(dispatch).id if level == "contained" else "claude-a"
    source = tmp_path / "input.txt"
    source.write_bytes(b"original")
    winner_source = source
    if changed:
        winner_source = tmp_path / "different.txt"
        winner_source.touch()
    with ThreadPoolExecutor(max_workers=1) as executor:
        with hold_attachment_open(source) as copying:
            pending = executor.submit(dispatch.admit, "same", account=account, attachments=[source])
            assert copying.wait(20)
            # A new reservation on this repository needs both admission locks.
            winner = dispatch.admit("same", account=account, attachments=[winner_source])
            assert not winner.skip
        if changed:
            with pytest.raises(DispatchError, match="exists with other inputs"):
                pending.result(timeout=30)
        else:
            assert pending.result(timeout=30).skip
    (snapshot,) = dispatch.snapshots()
    assert [path.name for path in (snapshot / "inbox").iterdir()] == [winner_source.name]
    assert dispatch.wait("same", CONTAINED_WAIT).returncode == 0
    assert close_run(dispatch.home, "same", codex_thread=SESSION) == "closed: dispatch same"
    assert not dispatch.snapshots()


def test_contained_build_delivers_attachment_snapshot(
    dispatch: DispatchBench,
    containers: Containers,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_guest(dispatch)
    binary, note = tmp_path / "original.bin", tmp_path / "private note.txt"
    binary.write_bytes(b"\x00\xff")
    note.write_bytes(b"private attachment sentinel")
    monkeypatch.setattr(_attachments, "WARNING_BYTES", 4)
    before_start, during_stage = (containers.state / name for name in ("hold-before-create", "hold-stage"))
    before_start.touch()
    during_stage.touch()
    try:
        receipt = dispatch.admit("boxed", account="claude-g", attachments=[binary, note])
        assert receipt.warning == "Warning: attachments exceed 4 bytes in total."
        wait_for_guest_file(containers.state / "up-entered")
        binary.write_bytes(b"changed")
        note.unlink()
        before_start.unlink()
        wait_for_guest_file(containers.state / "stage-entered")
        assert not list(dispatch.temp.rglob("input.tar"))
        log = Path(receipt.log)
        deadline = time.monotonic() + 30
        while "Still sending attachments to the Contained member..." not in log.read_text(encoding="utf-8"):
            assert time.monotonic() < deadline
            time.sleep(0.05)
    finally:
        before_start.unlink(missing_ok=True)
        during_stage.unlink(missing_ok=True)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    guest_root = member["workdir"].removesuffix("/repo")
    assert member["inbox"] == f"{guest_root}/inbox"
    assert member["inbox_files"] == {binary.name: "00ff", note.name: b"private attachment sentinel".hex()}
    assert {mount["Destination"]: mount["RW"] for mount in member["mounts"]} == {"/member/account": True}
    entries = json.loads((containers.state / "stage.json").read_text(encoding="utf-8"))
    inbox_entries = [entry for entry in entries if entry["name"].startswith("inbox/")]
    assert sorted((entry["name"], entry["size"]) for entry in inbox_entries) == [("inbox/original.bin", 2), ("inbox/private note.txt", 27)]
    for entry in inbox_entries:
        assert (entry["mode"], entry["uid"], entry["gid"], entry["uname"], entry["gname"], entry["pax_headers"]) == (0o444, 0, 0, "", "", {})
    calls = containers.calls()
    for action, user in (("stage-inputs", "root"), ("checkout", "member"), ("start", "member")):
        assert any("/opt/legion/guest.py" in call and action in call and call[call.index("--user") + 1] == user for call in calls)
    output = "\n".join(" ".join(call) for call in calls) + log.read_text(encoding="utf-8") + receipt.model_dump_json()
    assert all(private not in output for private in (str(binary), str(note), binary.name, note.name, "private attachment sentinel"))
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "guest result"
    assert git(dispatch.worktree, "status", "--porcelain") == ""
    assert (dispatch.temp / "boxed.md").read_text(encoding="utf-8") == "guest report\n"
    assert dispatch.admit("boxed", account="claude-g", attachments=[note, binary]).warning == receipt.warning
    (snapshot,) = dispatch.snapshots()
    assert list(snapshot.iterdir()) == [snapshot / "inbox"]
    assert close_run(dispatch.home, "boxed", codex_thread=SESSION) == "closed: dispatch boxed"
    assert not snapshot.exists()


def test_contained_attachment_transfer_failure_is_sanitized_and_discards_the_archive(
    dispatch: DispatchBench,
    containers: Containers,
    tmp_path: Path,
) -> None:
    configure_guest(dispatch)
    source = tmp_path / "private-source.txt"
    source.write_text("private attachment sentinel", encoding="utf-8")
    (containers.state / "fail-stage").write_text(f"{source}: private attachment sentinel", encoding="utf-8")
    fail_remove = containers.state / "fail-remove"
    fail_remove.touch()
    receipt = dispatch.admit("boxed", account="claude-g", attachments=[source])
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 1, result.stdout
    assert "Could not send attachments to the Contained member." in result.stdout
    output = result.stdout + Path(receipt.log).read_text(encoding="utf-8")
    assert all(private not in output for private in (str(source), source.name, "private attachment sentinel"))
    assert not (containers.state / "member.json").exists()
    with pytest.raises(CollectError, match="Docker has not confirmed Contained cleanup"):
        collect_run(dispatch.home, "boxed", codex_thread=SESSION)
    assert len(list(containers.state.glob("*.container"))) == 1
    fail_remove.unlink()
    collect_run(dispatch.home, "boxed", codex_thread=SESSION)
    assert not list(containers.state.glob("*.container"))
    assert not list(dispatch.temp.rglob("input.tar"))
    (snapshot,) = dispatch.snapshots()
    assert list(snapshot.iterdir()) == [snapshot / "inbox"]
    assert close_run(dispatch.home, "boxed", codex_thread=SESSION) == "closed: dispatch boxed"
    assert not snapshot.exists()


def guest_input(*members: tuple[tarfile.TarInfo, bytes], objects: bytes = b"pack") -> bytes:
    output = io.BytesIO()
    launch = b'{"args":[],"stdin":false,"mode":"review","author":["Member","member@example.invalid"]}'
    with tarfile.open(fileobj=output, mode="w") as archive:
        for entry, data in ((tarfile.TarInfo("brief.md"), b"brief"), (tarfile.TarInfo(INPUT_PACK), objects), (tarfile.TarInfo(INPUT_LAUNCH), launch), *members):
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return output.getvalue()


def run_stock_helper(
    packaged_guest: Path,
    action: str,
    root: Path,
    *args: str,
    archive: bytes = b"",
    prefix: tuple[str, ...] = (),
    uid: int = 1000,
) -> subprocess.CompletedProcess[bytes]:
    # Substitute the image's run base and the UID reported by Docker on this test host.
    driver = """import os, runpy, subprocess, sys
from pathlib import Path

helper, base, uid, action, *args = sys.argv[1:]
base = Path(base)
os.getuid = lambda: int(uid)
main = runpy.run_path(helper)["main"]
if action == "start":
    def capture_supervisor(words, **kwargs):
        assert words[:4] == [sys.executable, "-I", "-B", helper]
        with (base / "supervisors").open("a", encoding="ascii") as out:
            out.write(" ".join(words[4:]) + "\\n")
    subprocess.Popen = capture_supervisor
elif action == "supervise":
    popen = subprocess.Popen
    def run_fixture(words, **kwargs):
        assert words == ["/usr/local/bin/codex"]
        assert kwargs["env"]["CODEX_HOME"] == "/member/account"
        kwargs["env"] = os.environ.copy() | {"CODEX_HOME": str(base / "account")}
        script = "from pathlib import Path; Path('../out/report.md').write_text('fixture report', encoding='utf-8')"
        return popen([sys.executable, "-I", "-B", "-c", script], **kwargs)
    subprocess.Popen = run_fixture

sys.argv = [helper, action, *args]
main(base)
"""
    return subprocess.run(
        [*prefix, sys.executable, "-I", "-B", "-c", driver, str(packaged_guest), str(root.parent), str(uid), action, root.name, *args],
        input=archive,
        capture_output=True,
        timeout=20,
        creationflags=hidden_creation_flags(),
        check=False,
    )


@pytest.mark.parametrize(
    ("name", "kind", "previous"),
    [
        ("inbox/../outside.txt", tarfile.REGTYPE, None),
        ("/inbox/outside.txt", tarfile.REGTYPE, None),
        ("inbox/subfolder/private.txt", tarfile.REGTYPE, None),
        ("inbox/CON.txt", tarfile.REGTYPE, None),
        ("inbox/private.txt", tarfile.SYMTYPE, None),
        ("inbox/private.txt", tarfile.LNKTYPE, None),
        ("inbox/private.txt", tarfile.FIFOTYPE, None),
        ("inbox/private.txt", tarfile.DIRTYPE, None),
        ("inbox/private.txt", tarfile.REGTYPE, "inbox/private.txt"),
        ("inbox/PRIVATE.txt", tarfile.REGTYPE, "inbox/private.txt"),
    ],
)
def test_stock_guest_refuses_invalid_attachment_archive(
    packaged_guest: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    kind: bytes,
    previous: str | None,
) -> None:
    only_on_path(monkeypatch, tmp_path)
    entry = tarfile.TarInfo(name)
    entry.type = kind
    if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
        entry.linkname = "private link target"
    members = [] if previous is None else [(tarfile.TarInfo(previous), b"prior bytes")]
    members.append((entry, b"private attachment sentinel" if kind == tarfile.REGTYPE else b""))
    root = tmp_path / GUEST_TOKEN
    result = run_stock_helper(packaged_guest, "stage-inputs", root, archive=guest_input(*members), uid=0)
    assert result.returncode != 0
    assert not result.stdout
    assert result.stderr.decode().splitlines()[-1].endswith(": could not stage the run")
    assert not (root / "repo").exists()
    assert not (root / "outside.txt").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the guest directory and file modes are POSIX")
def test_stock_guest_marks_inputs_read_only(packaged_guest: Path, tmp_path: Path) -> None:
    root = tmp_path / GUEST_TOKEN
    result = run_stock_helper(packaged_guest, "stage-inputs", root, archive=guest_input((tarfile.TarInfo("inbox/input.bin"), b"input")), uid=0)
    assert result.returncode == 0, result.stderr
    assert stat.S_IMODE(root.stat().st_mode) == 0o1777
    inbox = root / "inbox"
    assert stat.S_IMODE(inbox.stat().st_mode) == 0o555
    entries = list(inbox.iterdir())
    assert len(entries) == 1
    assert (inbox / "input.bin").read_bytes() == b"input"
    assert all(stat.S_IMODE(entry.stat().st_mode) == 0o444 and entry.stat().st_uid == root.stat().st_uid for entry in [root / "brief.md", root / INPUT_PACK, *entries])
    assert (root / INPUT_LAUNCH).stat().st_mode & 0o222 == 0
    inbox.chmod(0o700)
    shutil.rmtree(root)
    assert run_stock_helper(packaged_guest, "stage-inputs", root, archive=guest_input(), uid=0).returncode == 0
    assert not (root / "inbox").exists()
    shutil.rmtree(root)


@pytest.mark.skipif(sys.platform != "linux", reason="the stock member helper uses Linux process ownership")
def test_stock_guest_builds_as_member_with_root_owned_inputs(packaged_guest: Path, tmp_path: Path) -> None:
    sudo = shutil.which("sudo")
    member_uid = tmp_path.stat().st_uid
    if member_uid == 0 or sudo is None or subprocess.run([sudo, "-n", "true"], check=False, capture_output=True, timeout=5, creationflags=hidden_creation_flags()).returncode:
        pytest.skip("requires an unprivileged test user with passwordless sudo for the root-side helper")
    commit, objects = pack_guest_commit(tmp_path)
    root = tmp_path / GUEST_TOKEN
    privileged = (sudo, "-n")
    archive = guest_input((tarfile.TarInfo("inbox/input.bin"), b"input"), objects=objects)
    staged = run_stock_helper(packaged_guest, "stage-inputs", root, archive=archive, prefix=privileged, uid=0)
    assert staged.returncode == 0, staged.stderr
    try:
        for path in (root / "brief.md", root / INPUT_PACK, root / "inbox", root / "inbox/input.bin"):
            assert path.stat().st_uid == 0
            assert not os.access(path, os.W_OK)
        with pytest.raises(PermissionError):
            (root / INPUT_PACK).unlink()
        checkout = run_stock_helper(packaged_guest, "checkout", root, commit, uid=1000)
        assert checkout.returncode == 0, checkout.stderr
        (root / "out/report.md").write_text("report", encoding="utf-8")
        assert (root / "repo").stat().st_uid == (root / "out").stat().st_uid == member_uid
    finally:
        subprocess.run([*privileged, "rm", "-rf", str(root)], check=True, timeout=10, creationflags=hidden_creation_flags())


def pack_guest_commit(tmp_path: Path) -> tuple[str, bytes]:
    host = tmp_path / "host"
    host.mkdir()
    git(host, "init", "-q", "-b", "main")
    (host / "tracked.txt").write_text("code\n", encoding="utf-8")
    git(host, "add", ".")
    git(host, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "admitted")
    target = _target_git.capture(host)
    objects = tmp_path / INPUT_PACK
    _exchange.pack_objects(target, objects)
    return target.commit, objects.read_bytes()


def test_packaged_guest_stages_checks_out_and_starts_once(packaged_guest: Path, tmp_path: Path) -> None:
    check = subprocess.run([sys.executable, "-I", "-B", str(packaged_guest), "check"], capture_output=True, timeout=10, creationflags=hidden_creation_flags(), check=False)
    assert (check.returncode, check.stdout, check.stderr) == (0, b"", b"")
    commit, objects = pack_guest_commit(tmp_path)
    root = tmp_path / GUEST_TOKEN
    archive = guest_input(objects=objects)
    staged = run_stock_helper(packaged_guest, "stage-inputs", root, archive=archive, uid=0)
    assert staged.returncode == 0, staged.stderr
    assert not (root / "repo").exists()
    repeated = run_stock_helper(packaged_guest, "stage-inputs", root, archive=archive, uid=0)
    assert repeated.returncode != 0
    assert b"run folder already exists" in repeated.stderr
    checkout = run_stock_helper(packaged_guest, "checkout", root, commit)
    assert checkout.returncode == 0, checkout.stderr
    assert git(root / "repo", "config", "--local", "user.email") == "member@example.invalid"
    assert git(root / "repo", "rev-list", "HEAD") == commit
    assert (root / "repo/tracked.txt").read_text() == "code\n"
    assert (root / "out").is_dir()
    for action in ("start", "supervise"):
        result = run_stock_helper(packaged_guest, action, root, "copilot")
        assert result.returncode != 0
        assert b"unsupported Contained tool" in result.stderr
        assert not (root / "started").exists()
    started = run_stock_helper(packaged_guest, "start", root, "codex")
    assert (started.returncode, started.stdout) == (0, b"started\n"), started.stderr
    repeated = run_stock_helper(packaged_guest, "start", root, "codex")
    assert repeated.returncode != 0
    assert b"already started" in repeated.stderr
    assert (tmp_path / "supervisors").read_text().splitlines() == [f"supervise {GUEST_TOKEN} codex"]
    supervised = run_stock_helper(packaged_guest, "supervise", root, "codex")
    assert supervised.returncode == 0, supervised.stderr
    assert (root / "result/report.md").read_bytes() == b"fixture report"
    assert (root / "result/result.json").is_file()


@pytest.mark.parametrize(
    ("action", "uid", "args"),
    [
        ("stage-inputs", 1000, ()),
        ("checkout", 0, ("b" * 40,)),
        ("start", 0, ("codex",)),
        ("supervise", 1001, ("codex",)),
        ("stage-inputs", 1000, (GUEST_TOKEN,)),
    ],
)
def test_packaged_guest_refuses_the_wrong_uid(packaged_guest: Path, tmp_path: Path, action: str, uid: int, args: tuple[str, ...]) -> None:
    root = tmp_path / GUEST_TOKEN
    result = run_stock_helper(packaged_guest, action, root, *args, uid=uid)
    assert result.returncode != 0
    assert b"wrong UID for Contained run command" in result.stderr
    assert not root.exists()


@pytest.mark.parametrize(
    ("action", "args", "linked_base"),
    [
        ("stage-inputs", (), True),
        ("checkout", ("b" * 40,), False),
        ("start", ("codex",), True),
        ("supervise", ("codex",), False),
        ("state", (), True),
    ],
)
def test_packaged_guest_refuses_linked_run_paths(packaged_guest: Path, tmp_path: Path, action: str, args: tuple[str, ...], linked_base: bool) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    base = tmp_path / "runs"
    root = base / GUEST_TOKEN
    if linked_base:
        link(base, outside)
    else:
        base.mkdir()
        link(root, outside)
    result = run_stock_helper(packaged_guest, action, root, *args, uid=0 if action == "stage-inputs" else 1000)
    assert result.returncode != 0
    assert b"run path contains a link" in result.stderr
    assert not list(outside.iterdir())


def test_packaged_guest_reset_checks_the_previous_run_path(packaged_guest: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    marker = outside / "account-marker"
    marker.touch()
    base = tmp_path / "runs"
    base.mkdir()
    root = base / GUEST_TOKEN
    previous = base / ("f" * 32)
    link(previous, outside)

    staged = run_stock_helper(packaged_guest, "stage-inputs", root, previous.name, archive=guest_input(), uid=0)
    assert staged.returncode != 0
    assert b"run path contains a link" in staged.stderr
    assert not root.exists()
    assert marker.exists()


def test_packaged_guest_reset_removes_private_folders_before_restaging(packaged_guest: Path, tmp_path: Path) -> None:
    root = tmp_path / GUEST_TOKEN
    for name in ("repo", "inbox", "out", "home", "tmp", "result"):
        directory = root / name
        directory.mkdir(parents=True)
        (directory / "private").touch()
    account = tmp_path / "account"
    account.mkdir()
    marker = account / "account-marker"
    marker.touch()
    link(root / "home" / "account", account)

    staged = run_stock_helper(packaged_guest, "stage-inputs", root, root.name, archive=guest_input(), uid=0)
    assert staged.returncode == 0, staged.stderr
    assert {entry.name for entry in root.iterdir()} == {"brief.md", INPUT_LAUNCH, INPUT_PACK}
    assert marker.exists()
    repeated = run_stock_helper(packaged_guest, "stage-inputs", root, root.name, archive=guest_input(), uid=0)
    assert repeated.returncode != 0
    assert b"run folder already exists" in repeated.stderr


def test_stock_guest_accepts_large_and_many_attachments(packaged_guest: Path, tmp_path: Path) -> None:
    root = tmp_path / GUEST_TOKEN
    size = 9 * 1024**2
    members = [(tarfile.TarInfo("inbox/large.bin"), bytes(size))]
    members += [(tarfile.TarInfo(f"inbox/empty-{number}.txt"), b"") for number in range(33)]
    result = run_stock_helper(packaged_guest, "stage-inputs", root, archive=guest_input(*members), uid=0)
    assert result.returncode == 0, result.stderr
    inbox = root / "inbox"
    entries = list(inbox.iterdir())
    try:
        assert len(entries) == len(members)
        assert (inbox / "large.bin").stat().st_size == size
    finally:
        inbox.chmod(0o700)
        if sys.platform == "win32":
            for entry in [root / "brief.md", root / INPUT_LAUNCH, root / INPUT_PACK, *entries]:
                entry.chmod(0o700)
        shutil.rmtree(root)


def test_contained_second_build_reuses_its_account_container(dispatch: DispatchBench, containers: Containers, tmp_path: Path) -> None:
    agent = configure_guest(dispatch)
    (containers.state / "mark-private").touch()
    attachment = tmp_path / "attachment.txt"
    attachment.write_bytes(b"attachment")
    admitted_first = git(dispatch.worktree, "rev-parse", "HEAD")
    dispatch.start("first", account="claude-g", attachments=[str(attachment)])
    first = dispatch.wait("first", CONTAINED_WAIT)
    assert first.returncode == 0, first.stdout
    first_calls = len(containers.calls())
    first_member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    token = first_member["workdir"].split("/")[-2]
    private = containers.state / first_member["container"][:8] / token[:8]
    for folder in ("repo", "out", "home", "tmp"):
        assert (private / folder / "private-marker").is_file()
    assert (private / "inbox" / attachment.name).is_file()
    account_marker = Path(agent.config_dir) / "account-marker"
    account_marker.write_text("retained", encoding="utf-8")
    admitted_second = git(dispatch.worktree, "rev-parse", "HEAD")

    dispatch.start("second", account="claude-g")
    second = dispatch.wait("second", CONTAINED_WAIT)
    assert second.returncode == 0, second.stdout
    calls = containers.calls()[first_calls:]
    assert not any(call[:2] == ["devcontainer", "up"] for call in calls)
    operations = [call[3] for call in calls if call[:2] == ["docker", "--host"]]
    assert operations.count("start") == operations.count("stop") == 1
    assert operations.index("inspect") < operations.index("start") < operations.index("exec") < operations.index("stop")
    assert not containers.builds()[1:]
    second_member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    assert admitted_first != admitted_second
    assert first_member["commits"] == [admitted_first]
    assert second_member["commits"] == [admitted_second]
    assert second_member["writable_inputs"] == first_member["writable_inputs"] == []
    assert first_member["inbox_files"] == {attachment.name: b"attachment".hex()}
    assert not second_member["inbox_exists"]
    assert second_member["container"] == first_member["container"]
    assert second_member["workdir"] == first_member["workdir"]
    assert account_marker.read_text(encoding="utf-8") == "retained"
    assert not any("discard" in call for call in calls)
    assert sum("/opt/legion/guest.py" in call and "start" in call for call in calls) == 1
    assert not any("rm" in call for call in calls)
    assert git(dispatch.worktree, "log", "-2", "--format=%s") == "guest result\nguest result"
    assert (dispatch.temp / "second.md").read_text(encoding="utf-8") == "guest report\n"


def test_contained_collect_cannot_read_the_previous_run_before_reset(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    dispatch.start("first", account="claude-g")
    assert dispatch.wait("first", CONTAINED_WAIT).returncode == 0
    before = len(containers.calls())
    hold = containers.state / "hold-before-reset"
    hold.touch()
    try:
        dispatch.start("second", account="claude-g")
        wait_for_guest_file(containers.state / "reset-entered")
        row = _journal.get(dispatch.home, "second")
        assert row is not None
        with pytest.raises(CollectError, match="no verified container"):
            read_progress(dispatch.home, "second")
        runner = psutil.Process(row["runner_pid"])
        runner.kill()
        runner.wait(10)
        assert dispatch.wait("second", CONTAINED_WAIT).returncode == 4
        with pytest.raises(CollectError, match=r"outcome of dispatch second .* cannot be known"):
            collect_run(dispatch.home, "second", codex_thread=SESSION)
        assert not (dispatch.temp / "second.md").exists()
        assert not any(call[3:4] == ["cp"] for call in containers.calls()[before:])
    finally:
        hold.unlink(missing_ok=True)
    assert collect_run(dispatch.home, "second", abandon=True, codex_thread=SESSION) == "abandoned: dispatch second; Docker cleanup done"


def test_contained_cleanup_retry_leaves_a_claimed_container_alone(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    configure_guest(dispatch)
    hold_copy = containers.state / "hold-result"
    hold_copy.touch()
    try:
        dispatch.start("boxed", account="claude-g")
        wait_for_guest_file(containers.state / "result-entered")
        row = _journal.get(dispatch.home, "boxed")
        assert row is not None
        launch = json.loads(row["launch"])
        scratch = _home.run_folder(dispatch.home) / f"contained-{launch['run_token']}"
        runner = psutil.Process(row["runner_pid"])
        runner.kill()
        runner.wait(10)
        assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 4
    finally:
        hold_copy.unlink(missing_ok=True)

    remove = shutil.rmtree

    def interrupted(path: str | Path, *, onexc: Callable[..., None] | None = None) -> None:
        if Path(path) == scratch:
            raise OSError("fixture interrupted host cleanup after parking")
        remove(path, onexc=onexc)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", interrupted)
        with pytest.raises(CollectError, match="Docker has not confirmed Contained cleanup"):
            collect_run(dispatch.home, "boxed", codex_thread=SESSION)
    assert dict(journal_rows(dispatch))["boxed"]["container_idle"]
    assert scratch.exists()

    hold_member = containers.state / "hold-member"
    hold_member.touch()
    (containers.state / "member-entered").unlink()
    try:
        dispatch.start("next", worktree=second_worktree(dispatch), account="claude-g")
        wait_for_guest_file(containers.state / "member-entered")
        assert dict(journal_rows(dispatch))["next"]["container_id"] == launch["container_id"]
        before = len(containers.calls())
        assert collect_run(dispatch.home, "boxed", codex_thread=SESSION) == "skip: dispatch boxed (already collected)"
        assert not scratch.exists()
        assert not any(call[3:4] in (["start"], ["stop"], ["rm"]) for call in containers.calls()[before:])
    finally:
        hold_member.unlink(missing_ok=True)
    assert dispatch.wait("next", CONTAINED_WAIT).returncode == 0


@pytest.mark.parametrize("reason", ["new-image", "changed-mount", "extra-network", "changed-profile", "running", "missing", "new-account-folder"])
def test_contained_replaces_an_unusable_warm_container(dispatch: DispatchBench, containers: Containers, reason: str) -> None:
    agent = configure_guest(dispatch)
    dispatch.start("first", account="claude-g")
    assert dispatch.wait("first", CONTAINED_WAIT).returncode == 0
    (old,) = containers.state.glob("*.container")
    if reason == "new-image":
        image = containers.state / "image.json"
        data = json.loads(image.read_text(encoding="utf-8"))
        data["Id"] = "sha256:" + "ab" * 32
        image.write_text(json.dumps(data), encoding="utf-8")
    elif reason in {"changed-mount", "extra-network", "changed-profile", "running"}:
        data = json.loads(old.read_text(encoding="utf-8"))
        if reason == "changed-mount":
            data["Mounts"][0]["RW"] = False
        elif reason == "extra-network":
            data["NetworkSettings"]["Networks"]["sibling"] = {}
        elif reason == "changed-profile":
            data["HostConfig"]["CapDrop"] = []
        else:
            data["State"]["Running"] = True
        old.write_text(json.dumps(data), encoding="utf-8")
    elif reason == "missing":
        old.unlink()
    else:
        folder = Path(agent.config_dir)
        folder.rename(folder.with_name("former-folder"))
        guest(dispatch.home)
    first_calls = len(containers.calls())
    dispatch.start("second", account="claude-g")
    result = dispatch.wait("second", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    (new,) = containers.state.glob("*.container")
    assert old != new
    assert not old.exists()
    second_calls = containers.calls()[first_calls:]
    assert sum(call[:2] == ["devcontainer", "up"] for call in second_calls) == 1
    assert not any("exec" in call and old.stem in call for call in second_calls)


def second_worktree(bench: DispatchBench) -> Path:
    worktree = bench.worktree.parent / "second"
    git(bench.repo, "worktree", "add", "-qb", "second", str(worktree))
    temp = worktree / ".legion" / "temp"
    temp.mkdir(parents=True)
    (temp / "brief-é.md").write_text(BRIEF_TEXT, encoding="utf-8")
    return worktree


def test_contained_parallel_builds_share_a_codex_account_in_separate_containers(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch, tool="codex")
    (containers.state / "separate-sessions").touch()
    dispatch.start("seed", account=agent.id)
    assert dispatch.wait("seed", CONTAINED_WAIT).returncode == 0
    (parked,) = containers.state.glob("*.container")
    before = len(containers.calls())
    worktree = second_worktree(dispatch)
    hold = containers.state / "hold-member"
    (containers.state / "member-entered").unlink()
    hold.touch()
    try:
        dispatch.start("first", account=agent.id)
        wait_for_guest_file(containers.state / "member-entered")
        dispatch.refuse("same-target", "unsettled dispatch first", account=agent.id)
        (containers.state / "member-entered").unlink()
        dispatch.start("second", worktree=worktree, account=agent.id)
        wait_for_guest_file(containers.state / "member-entered")
        mounts = [json.loads(path.read_text(encoding="utf-8"))["Mounts"] for path in containers.state.glob("*.container")]
        assert len(mounts) == 2
        assert all([(item["Destination"], item["Source"]) for item in mount] == [("/member/account", agent.config_dir)] for mount in mounts)
    finally:
        hold.unlink(missing_ok=True)
    assert dispatch.wait("first", CONTAINED_WAIT).returncode == 0
    assert dispatch.wait("second", CONTAINED_WAIT).returncode == 0
    starts = [call for call in containers.calls()[before:] if call[3:4] == ["start"]]
    assert [call[-1] for call in starts] == [parked.stem]
    account = Path(agent.config_dir)
    assert (account / "auth.json").read_text(encoding="utf-8") == "{}"
    assert len(list((account / "sessions").glob("rollout-*.jsonl"))) == 2
    assert len(containers.builds()) == 1


def test_contained_replaces_a_warm_container_after_reboot(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    dispatch.start("boxed", account="claude-g")
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0
    (old,) = containers.state.glob("*.container")
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        db.execute("UPDATE dispatches SET launch = json_set(launch, '$.container_idle', 1) WHERE id = 'boxed'")
    dispatch.start("again", account="claude-g")
    assert dispatch.wait("again", CONTAINED_WAIT).returncode == 0
    assert not old.exists()
    assert len(containers.builds()) == 1


def test_contained_refuses_unsafe_image_and_does_not_trust_its_tag(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch)
    containers.set_image(Volumes={"/data": {}})
    dispatch.refuse("unsafe", "the image declares volumes", account=agent.id)
    assert not _home.dispatch_journal(dispatch.home).exists()
    assert not any(call[:2] == ["devcontainer", "up"] for call in containers.calls())
    containers.set_image()
    dispatch.start("safe", account=agent.id)
    assert dispatch.wait("safe", CONTAINED_WAIT).returncode == 0
    assert len(containers.builds()) == 2
    assert containers.builds()[0][5] == containers.builds()[1][5]


def test_contained_changed_legion_layer_replaces_parked_container(dispatch: DispatchBench, containers: Containers, tmp_path: Path) -> None:
    agent = configure_guest(dispatch)
    dispatch.start("first", account=agent.id)
    assert dispatch.wait("first", CONTAINED_WAIT).returncode == 0
    (parked,) = containers.state.glob("*.container")

    # Start the next MCP admission with the package and resources of a changed Legion build.
    source = tmp_path / "changed-legion"
    package = source / "legion"
    shutil.copytree(_contained.PACKAGE, package, ignore=shutil.ignore_patterns("__pycache__", "_plugin_data"))
    data = package / "_plugin_data"
    data.mkdir()
    for name in ("containment", "skills", "hooks"):
        shutil.copytree(PLUGIN_ROOT / name, data / name, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("plugin.json", "tools.json", "helpers.json"):
        shutil.copyfile(PLUGIN_ROOT / name, data / name)
    layer = data / "containment" / "Dockerfile"
    layer.write_bytes(layer.read_bytes() + b"\nENV LAYER_REVISION=2\n")
    run_mcp = "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module('legion.cli', run_name='__main__')"
    server = [sys.executable, "-c", run_mcp, str(source), "--home", str(dispatch.home), "mcp"]
    dispatch.start("second", account=agent.id, server=server)
    assert dispatch.wait("second", CONTAINED_WAIT).returncode == 0
    assert not parked.exists()
    launches = dict(journal_rows(dispatch))
    assert launches["first"]["image"] == launches["second"]["image"]
    assert launches["first"]["tag"] != launches["second"]["tag"]
    assert len(containers.builds()) == 2


@pytest.mark.parametrize("action", ["owner", "update", "uninstall"])
def test_contained_idle_container_stops_on_request(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    configure_guest(dispatch)
    sibling = _sibling(containers)
    dispatch.start("boxed", account="claude-g")
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0
    assert len(list(containers.state.glob("*.container"))) == 2
    if action == "owner":
        monkeypatch.delenv("LEGION_ROLE", raising=False)
        monkeypatch.delenv("LEGION_TASK", raising=False)
        command = ["--home", str(dispatch.home), "stop-container", "boxed"]
        stopped = CliRunner().invoke(main, command)
        assert stopped.exit_code == 0, stopped.output
        assert "stopped:" in stopped.output
        assert "already stopped" in CliRunner().invoke(main, command).output
    else:
        try:
            _uv_tool.stop_running(dispatch.home, updating=action == "update", removing=action == "uninstall")
        finally:
            _stop_event.clear_stop(dispatch.home)
    assert list(containers.state.glob("*.container")) == [sibling]


def test_contained_second_review_reuses_container_and_only_imports_report(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    git(dispatch.worktree, "switch", "--detach")
    commit = git(dispatch.worktree, "rev-parse", "HEAD")
    options = {"mode": "review", "commit": commit, "account": "claude-g"}
    (containers.state / "review-writes").touch()
    dispatch.start("first", **options)
    first = dispatch.wait("first", CONTAINED_WAIT)
    assert first.returncode == 0, first.stdout
    first_calls = len(containers.calls())
    first_member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))

    assert git(dispatch.worktree, "rev-parse", "HEAD") == commit
    assert git(dispatch.worktree, "status", "--porcelain") == ""
    git(dispatch.worktree, "commit", "--allow-empty", "-qm", "second review target")
    next_commit = git(dispatch.worktree, "rev-parse", "HEAD")
    dispatch.start("second", **(options | {"commit": next_commit}))
    second = dispatch.wait("second", CONTAINED_WAIT)
    assert second.returncode == 0, second.stdout
    calls = containers.calls()[first_calls:]
    assert not any(call[:2] == ["devcontainer", "up"] for call in calls)
    assert len(containers.builds()) == 1
    operations = [call[3] for call in calls if call[:2] == ["docker", "--host"]]
    assert operations.count("start") == operations.count("stop") == 1
    assert operations.index("inspect") < operations.index("start") < operations.index("exec") < operations.index("stop")
    second_member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    assert second_member["container"] == first_member["container"]
    assert second_member["workdir"] == first_member["workdir"]
    assert first_member["commit"] == commit
    assert second_member["commit"] == next_commit
    assert second_member["dirty_paths"] == []
    assert not any("result.bundle" in word for call in containers.calls() for word in call)
    assert git(dispatch.worktree, "rev-parse", "HEAD") == next_commit
    assert git(dispatch.worktree, "status", "--porcelain") == ""
    assert not (dispatch.worktree / "review-commit.txt").exists()
    assert not (dispatch.worktree / "review-untracked.txt").exists()
    assert not (dispatch.temp / "extra.txt").exists()
    for run in ("first", "second"):
        assert (dispatch.temp / f"{run}.md").read_text(encoding="utf-8") == "guest report\n"


def test_contained_codex_review_uses_guest_paths_and_can_resume(
    dispatch: DispatchBench,
    containers: Containers,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure_guest(dispatch, tool="codex")
    git(dispatch.worktree, "switch", "--detach")
    commit = git(dispatch.worktree, "rev-parse", "HEAD")
    options = {"mode": "review", "commit": commit, "account": "codex-g"}
    source, prior_only = tmp_path / "review.txt", tmp_path / "prior.txt"
    source.write_bytes(b"first turn")
    prior_only.touch()
    dispatch.admit("review", attachments=[source, prior_only], **options)
    result = dispatch.wait("review", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    assert "checkout: unchanged" in result.stdout
    assert (dispatch.temp / "review.md.last.md").read_text(encoding="utf-8") == "guest fallback\n"
    member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    root = member["workdir"].removesuffix("/repo")
    assert member["argv"][-6:] == ["--dangerously-bypass-approvals-and-sandbox", "-C", f"{root}/repo", "-o", f"{root}/out/report.md.last.md", "-"]
    assert member["inbox"] == f"{root}/inbox"
    assert member["inbox_files"] == {"review.txt": b"first turn".hex(), "prior.txt": ""}
    container = member["container"]
    assert {mount["Destination"]: mount["RW"] for mount in member["mounts"]} == {"/member/account": True}
    assert not (dispatch.home / ".legion/temp/limits").exists()
    source.write_bytes(b"next turn")
    second_brief = dispatch.temp / "second-brief.md"
    second_brief.write_bytes(b"Read review.txt in LEGION_INBOX.")
    dispatch.admit("again", brief=second_brief, resume="review", attachments=[source], **options)
    result = dispatch.wait("again", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    resumed_root = member["workdir"].removesuffix("/repo")
    assert resumed_root == root
    assert member["argv"][-7:] == ["exec", "resume", "--dangerously-bypass-approvals-and-sandbox", "-o", f"{resumed_root}/out/report.md.last.md", SESSION, "-"]
    assert member["inbox"] == f"{resumed_root}/inbox"
    assert member["inbox_files"] == {"review.txt": b"next turn".hex()}
    assert member["container"] == container
    assert member["stdin"] == member["brief"] == second_brief.read_text(encoding="utf-8")
    monkeypatch.setenv("LEGION_INBOX", member["inbox"])
    third_brief = dispatch.temp / "third-brief.md"
    third_brief.write_bytes(b"This turn uses the checkout only.")
    assert dispatch.admit("empty", brief=third_brief, resume="again", **options).warning is None
    result = dispatch.wait("empty", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    member = json.loads((containers.state / "member.json").read_text(encoding="utf-8"))
    assert member["container"] == container
    assert member["inbox"] is None
    assert not member["inbox_exists"]
    entries = json.loads((containers.state / "stage.json").read_text(encoding="utf-8"))
    assert [entry["name"] for entry in entries] == ["brief.md", INPUT_PACK, INPUT_LAUNCH]
    assert sum(call[:2] == ["devcontainer", "up"] for call in containers.calls()) == 1
    assert git(dispatch.worktree, "rev-parse", "HEAD") == commit
    for id in ("review", "again", "empty"):
        close_run(dispatch.home, id, codex_thread=SESSION)
    assert not dispatch.snapshots()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("Mounts.0.Source", "/wrong"),
        ("Mounts.0.RW", False),
        ("Mounts.0.Type", "volume"),
        ("Mounts.0.Destination", "/host"),
        ("Image", "sha256:" + "0" * 64),
        ("Config.User", "root"),
        ("HostConfig.CapAdd", ["SYS_ADMIN"]),
        ("HostConfig.CapAdd", ["DAC_OVERRIDE"]),
        ("HostConfig.RestartPolicy.Name", "always"),
        ("HostConfig.NetworkMode", "host"),
        ("HostConfig.Runtime", "nvidia"),
        ("NetworkSettings.Ports", {"22/tcp": [{"HostPort": "2222"}]}),
    ],
)
def test_contained_inspection_mismatch_removes_the_owned_container_without_exec(dispatch: DispatchBench, containers: Containers, field: str, value: object) -> None:
    configure_guest(dispatch)
    (containers.state / "inspect-overrides.json").write_text(json.dumps({field: value}), encoding="utf-8")
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 1, result.stdout
    assert "failed inspection" in result.stdout
    assert not any(call[0] == "docker" and call[3:4] == ["exec"] for call in containers.calls())
    assert list(containers.state.glob("*.container")) == []


def test_contained_checks_the_guest_tool_without_running_it(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "missing-guest-tool").touch()
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 1, result.stdout
    assert "cannot run claude" in result.stdout
    assert not (containers.state / "member-entered").exists()
    assert list(containers.state.glob("*.container")) == []


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_contained_does_not_record_an_invalid_guest_session(dispatch: DispatchBench, containers: Containers, tool: str) -> None:
    agent = configure_guest(dispatch, tool=tool)
    (containers.state / "invalid-session").write_text(f"{SESSION}-invalid", encoding="utf-8")
    dispatch.start("boxed", account=agent.id)
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0
    row = _journal.get(dispatch.home, "boxed")
    assert row is not None
    assert row["session_id"] is None
    dispatch.refuse("again", "cannot resume", account=agent.id, resume="boxed")


def test_contained_records_the_first_codex_session(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch, tool="codex")
    (containers.state / "later-session").write_text("14141414-1414-1414-1414-141414141414", encoding="utf-8")
    dispatch.start("boxed", account=agent.id)
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0
    row = _journal.get(dispatch.home, "boxed")
    assert row is not None
    assert row["session_id"] == SESSION


@pytest.mark.parametrize("mode", ["build", "review"])
def test_contained_preserves_tool_failure_and_does_not_import(dispatch: DispatchBench, containers: Containers, mode: str) -> None:
    configure_guest(dispatch)
    options = {"account": "claude-g", "mode": mode}
    if mode == "review":
        git(dispatch.worktree, "switch", "--detach")
        options["commit"] = git(dispatch.worktree, "rev-parse", "HEAD")
    (containers.state / "fail-member").touch()
    dispatch.start("boxed", **options)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 1, result.stdout
    assert "exit 7" in result.stdout
    assert f"session: {SESSION}" in result.stdout
    assert (dispatch.temp / "boxed.md").is_file()
    assert not any("git" in call for call in containers.calls())
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
    assert sum(call[3:4] == ["stop"] for call in containers.calls()) == 1
    assert len(list(containers.state.glob("*.container"))) == 1
    (containers.state / "fail-member").unlink()
    dispatch.start("again", **options)
    assert dispatch.wait("again", CONTAINED_WAIT).returncode == 0
    assert sum(call[:2] == ["devcontainer", "up"] for call in containers.calls()) == 1


def test_contained_stop_failure_prevents_host_collection(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "fail-stop").touch()
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 4, result.stdout
    assert "could not stop" in result.stdout
    assert "legion collect boxed" in result.stdout
    assert not (dispatch.temp / "boxed.md").exists()
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
    assert len(list(containers.state.glob("*.container"))) == 1
    (containers.state / "fail-stop").unlink()
    assert collect_run(dispatch.home, "boxed", codex_thread=SESSION) == "collected: dispatch boxed"
    assert (dispatch.temp / "boxed.md").read_text(encoding="utf-8") == "guest report\n"


@pytest.mark.parametrize("pause", ["result", "stop", "after-stop", "absent"])
def test_contained_collect_recovers_after_host_runner_dies(dispatch: DispatchBench, containers: Containers, pause: str) -> None:
    configure_guest(dispatch)
    copying = pause in {"result", "absent"}
    hold = containers.state / ("hold-result" if copying else f"hold-{pause}")
    hold.touch()
    try:
        dispatch.start("boxed", account="claude-g")
        mark = "result-entered" if copying else "stop-completed" if pause == "after-stop" else "stop-entered"
        wait_for_guest_file(containers.state / mark)
        row = _journal.get(dispatch.home, "boxed")
        assert row is not None
        token = json.loads(row["launch"])["run_token"]
        spool = _home.run_folder(dispatch.home) / f"contained-{token}" / "result.tar"
        assert not spool.exists()
        assert not (dispatch.temp / "boxed.md").exists()
        assert sum(call[3:4] == ["cp"] for call in containers.calls()) == int(copying)
        runner = psutil.Process(row["runner_pid"])
        runner.kill()
        runner.wait(10)
        assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 4
        assert "still has a result to settle" in dispatch.close_dispatch("boxed")["content"][0]["text"]
        (container,) = containers.state.glob("*.container")
        if pause == "absent":
            container.unlink()
    finally:
        hold.unlink(missing_ok=True)
    if pause == "stop":
        wait_for_guest_file(containers.state / "stop-completed")
    if pause == "absent":
        with pytest.raises(CollectError, match="the Contained run has no verified container"):
            collect_run(dispatch.home, "boxed", codex_thread=SESSION)
        assert not (dispatch.temp / "boxed.md").exists()
        assert not spool.exists()
        assert collect_run(dispatch.home, "boxed", abandon=True, codex_thread=SESSION) == "abandoned: dispatch boxed; Docker cleanup done"
        return
    assert collect_run(dispatch.home, "boxed", codex_thread=SESSION) == "collected: dispatch boxed"
    assert (dispatch.temp / "boxed.md").read_text(encoding="utf-8") == "guest report\n"
    row = _journal.get(dispatch.home, "boxed")
    assert row is not None
    assert row["session_id"] is None
    assert sum(call[3:4] == ["cp"] for call in containers.calls()) == (2 if pause == "result" else 1)
    assert sum(call[3:4] == ["stop"] for call in containers.calls()) == 1
    assert not spool.exists()


def test_contained_forged_seal_waits_for_docker_even_with_a_detached_writer(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "forge-seal").touch()
    hold = containers.state / "hold-stop"
    hold.touch()
    try:
        dispatch.start("boxed", account="claude-g")
        wait_for_guest_file(containers.state / "stop-entered")
        (writer,) = containers.state.glob("*.writer")
        pid = int(writer.read_text(encoding="ascii"))
        assert psutil.pid_exists(pid)
        assert not (dispatch.temp / "boxed.md").exists()
        assert not any(call[3:4] == ["cp"] or "result" in call for call in containers.calls())
    finally:
        hold.unlink(missing_ok=True)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    assert not psutil.pid_exists(pid)
    assert (dispatch.temp / "boxed.md").read_text(encoding="utf-8") == "forged report\n"
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"


def test_contained_supervisor_ends_descendants_before_docker_collection(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "detached-writer").touch()
    hold = containers.state / "hold-stop"
    hold.touch()
    try:
        dispatch.start("boxed", account="claude-g")
        wait_for_guest_file(containers.state / "stop-entered")
        (writer,) = containers.state.glob("*.writer")
        pid = int(writer.read_text(encoding="ascii"))
        assert not psutil.pid_exists(pid)
    finally:
        hold.unlink(missing_ok=True)
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0


def test_contained_engine_loss_preserves_result_and_recovery(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "fail-stop").touch()
    dispatch.start("boxed", account="claude-g")
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 4
    offline = containers.state / "offline"
    offline.touch()
    try:
        with pytest.raises(CollectError, match="engine is unavailable") as unreachable:
            collect_run(dispatch.home, "boxed", codex_thread=SESSION)
        assert unreachable.value.exit_code == 4
        assert not (dispatch.temp / "boxed.md").exists()
    finally:
        offline.unlink()
    replacement = containers.state / "engine-replaced"
    replacement.touch()
    try:
        with pytest.raises(CollectError, match="engine has changed"):
            collect_run(dispatch.home, "boxed", codex_thread=SESSION)
        assert not any(call[3:4] == ["cp"] for call in containers.calls())
    finally:
        replacement.unlink()
        (containers.state / "fail-stop").unlink()
    assert collect_run(dispatch.home, "boxed", codex_thread=SESSION) == "collected: dispatch boxed"
    assert sum(call[3:4] == ["cp"] for call in containers.calls()) == 1


def test_contained_stop_wins_over_a_successful_seal(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    member = containers.state / "hold-member"
    docker_stop = containers.state / "hold-stop"
    member.touch()
    docker_stop.touch()
    try:
        dispatch.start("boxed", account="claude-g")
        wait_for_guest_file(containers.state / "member-entered")
        assert "guest fallback" in read_progress(dispatch.home, "boxed")
        member.unlink()
        wait_for_guest_file(containers.state / "stop-entered")
        _stop_event.raise_stop(dispatch.home)
        docker_stop.unlink()
        result = dispatch.wait("boxed", CONTAINED_WAIT)
        assert result.returncode == 3, result.stdout
        assert "stopped for an update" in result.stdout
        assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
        assert (dispatch.temp / "boxed.md").read_text(encoding="utf-8") == "guest report\n"
        assert "guest fallback" in (dispatch.temp / "boxed.md.log.member-stdout").read_text(encoding="utf-8")
    finally:
        member.unlink(missing_ok=True)
        docker_stop.unlink(missing_ok=True)
        _stop_event.clear_stop(dispatch.home)


def test_contained_terminal_limit_prevents_import_on_zero_exit(dispatch: DispatchBench, containers: Containers) -> None:
    agent = configure_guest(dispatch)
    reset = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=1)
    event = {"type": "result", "is_error": True, "result": f"Claude AI usage limit reached|{int(reset.timestamp())}"}
    (containers.state / "emit-out").write_text(json.dumps(event) + "\n", encoding="utf-8")
    dispatch.start("boxed", account=agent.id)
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 1, result.stdout
    assert limit_reached_line(agent.id, reset) in result.stdout
    assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
    assert (dispatch.temp / "boxed.md").is_file()
    (containers.state / "emit-out").unlink()
    assert dispatch.start("again", account=agent.id)["guest_check_pending"]
    assert dispatch.wait("again", CONTAINED_WAIT).returncode == 0


def test_contained_omits_hardlinked_guest_report(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    (containers.state / "hardlink-report").touch()
    dispatch.start("boxed", account="claude-g")
    result = dispatch.wait("boxed", CONTAINED_WAIT)
    assert result.returncode == 0, result.stdout
    assert not (dispatch.temp / "boxed.md").exists()
    assert "guest fallback" in (dispatch.temp / "boxed.md.stdout.md").read_text(encoding="utf-8")


def _sibling(containers: Containers) -> Path:
    id = "a" * 64
    path = containers.state / f"{id}.container"
    path.write_text(json.dumps({"Id": id, "Config": {"Labels": {"org.legion.dispatch": "b" * 32}}}), encoding="utf-8")
    return path


def test_contained_startup_times_out_and_releases_its_cleanup_lock(tmp_path: Path, containers: Containers, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    checked = _contained.preflight()
    token = "d" * 32
    root = _home.run_folder(home) / f"contained-{token}"
    root.mkdir(parents=True)
    launch: dict[str, object] = {
        "container_owner": token,
        "run_token": token,
        "docker": str(checked.docker),
        "devcontainer": str(checked.devcontainer),
        "endpoint": checked.endpoint,
        "engine": checked.engine,
        "launch_id": "",
        "warm_key": "a" * 64,
    }
    assert reserve(home, "boxed", launch=launch)
    pid = os.getpid()
    assert _journal.claim(home, "boxed", pid, psutil.Process(pid).create_time())
    (containers.state / "hang-up").touch()
    monkeypatch.setattr(_contained_up, "UP_SECONDS", 2)
    _contained_up.up(home, "boxed")
    assert "up timed out" in (root / "up.json").read_text(encoding="utf-8")
    assert list(containers.state.glob("*.container"))
    assert _journal.pending_containers(home)
    assert _journal.finish(home, "boxed", pid, "failed", exit_code=None)
    _journal.reconcile(home)
    assert not _journal.pending_containers(home)
    assert not list(containers.state.glob("*.container"))


def test_contained_refuses_a_siblings_id_and_removes_only_its_own_container(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    sibling = _sibling(containers)
    (containers.state / "up-return-id").write_text(sibling.stem, encoding="utf-8")
    dispatch.start("boxed", account="claude-g")
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 1
    assert not any(call[0] == "docker" and call[3:4] == ["exec"] for call in containers.calls())
    assert list(containers.state.glob("*.container")) == [sibling]


@pytest.mark.parametrize("phase", ["before-create", "after-create"])
def test_contained_runner_loss_during_up_keeps_the_cleanup_obligation(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch, phase: str) -> None:
    configure_guest(dispatch)
    sibling = _sibling(containers)
    hold = containers.state / f"hold-{phase}"
    hold.touch()
    try:
        dispatch.start("boxed", account="claude-g")
        wait_for_guest_file(containers.state / ("up-entered" if phase == "before-create" else "up-created"))
        row = _journal.get(dispatch.home, "boxed")
        assert row is not None
        runner = psutil.Process(row["runner_pid"])
        runner.kill()
        runner.wait(10)
        assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 4
        close = dispatch.close_dispatch("boxed")
        assert "still has a result to settle" in close["content"][0]["text"]
        with monkeypatch.context() as owner:
            owner.delenv("LEGION_ROLE", raising=False)
            owner.delenv("LEGION_TASK", raising=False)
            clear = CliRunner().invoke(main, ["--home", str(dispatch.home), "forget-container", "boxed", "--engine-gone"])
        assert clear.exit_code != 0
        assert "startup or cleanup is still in progress" in clear.output
        assert len(list(containers.state.glob("*.container"))) == (1 if phase == "before-create" else 2)
        next_worktree = second_worktree(dispatch)
        before = containers.calls()
        dispatch.start("standard", worktree=next_worktree)
        assert dispatch.wait("standard", CONTAINED_WAIT).returncode == 0
        assert containers.calls() == before
    finally:
        hold.unlink(missing_ok=True)
    wait_for_guest_file(containers.state / "up-created")
    deadline = time.monotonic() + 15
    while not list(_home.run_folder(dispatch.home).glob("*/up.json")):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert "abandoned:" in collect_run(dispatch.home, "boxed", abandon=True, codex_thread=SESSION)
    while True:
        _journal.reconcile(dispatch.home)
        if not _journal.pending_containers(dispatch.home):
            break
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert not dispatch.close_dispatch("boxed")["isError"]
    assert list(containers.state.glob("*.container")) == [sibling]
    assert not any(call[0] == "docker" and call[3:4] == ["exec"] for call in containers.calls())


@pytest.mark.parametrize("engine_gone", [False, True])
def test_contained_update_stops_the_guest_and_requires_daemon_confirmation(dispatch: DispatchBench, containers: Containers, monkeypatch: pytest.MonkeyPatch, engine_gone: bool) -> None:
    configure_guest(dispatch)
    sibling = _sibling(containers)
    hold = containers.state / "hold-member"
    offline = containers.state / "offline"
    hold.touch()
    cli = ["--home", str(dispatch.home), "forget-container", "boxed"]
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    monkeypatch.delenv("LEGION_TASK", raising=False)
    try:
        dispatch.start("boxed", account="claude-g")
        wait_for_guest_file(containers.state / "member-entered")
        if engine_gone:
            active = CliRunner().invoke(main, [*cli, "--engine-gone"])
            assert active.exit_code != 0
            assert "runner has stopped" in active.output
        offline.touch()
        monkeypatch.setattr(_stop_event, "WAIT_SECONDS", 2)
        with pytest.raises(_uv_tool.UvToolError, match=r"container cleanup is pending.*startup.*forget-container"):
            _uv_tool.stop_running(dispatch.home, updating=True)
        assert len(list(containers.state.glob("*.container"))) == 2
        assert _journal.pending_containers(dispatch.home)
        offline.unlink()
        if engine_gone:
            (containers.state / "engine-replaced").touch()
            next(path for path in containers.state.glob("*.container") if path != sibling).unlink()
            close = dispatch.close_dispatch("boxed")
            assert "run legion collect boxed" in close["content"][0]["text"]
            calls = containers.calls()
            unconfirmed = CliRunner().invoke(main, cli)
            assert unconfirmed.exit_code != 0
            assert "Missing option '--engine-gone'" in unconfirmed.output
            with monkeypatch.context() as member:
                member.setenv("LEGION_ROLE", "member")
                refused = CliRunner().invoke(main, [*cli, "--engine-gone"])
            assert refused.exit_code != 0
            assert "owner must clear" in refused.output
            assert _journal.pending_containers(dispatch.home)
            cleared = CliRunner().invoke(main, [*cli, "--engine-gone"])
            assert cleared.exit_code == 0, cleared.output
            assert "cleared: container cleanup for dispatch boxed" in cleared.output
            assert "already cleared" in CliRunner().invoke(main, [*cli, "--engine-gone"]).output
            assert containers.calls() == calls
        assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 3
        if engine_gone:
            assert "abandoned:" in collect_run(dispatch.home, "boxed", abandon=True, codex_thread=SESSION)
        else:
            with pytest.raises(CollectError, match="has a result ready"):
                collect_run(dispatch.home, "boxed", abandon=True, codex_thread=SESSION)
            assert collect_run(dispatch.home, "boxed", codex_thread=SESSION) == "collected: dispatch boxed"
            assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 3
            assert git(dispatch.worktree, "log", "-1", "--format=%s") == "initial"
        _uv_tool.stop_running(dispatch.home, updating=True)
        assert not _journal.pending_containers(dispatch.home)
        assert list(containers.state.glob("*.container")) == [sibling]
        assert not dispatch.close_dispatch("boxed")["isError"]
    finally:
        _stop_event.clear_stop(dispatch.home)
        hold.unlink(missing_ok=True)
        offline.unlink(missing_ok=True)


def test_contained_dispatch_refuses_when_docker_is_missing_before_reserving(dispatch: DispatchBench, containers: Containers) -> None:
    configure_guest(dispatch)
    containers.remove("docker")
    dispatch.refuse("boxed", "docker", account="claude-g")
    assert not _home.dispatch_journal(dispatch.home).exists()


def test_invalid_project_file_refuses_admission(dispatch: DispatchBench, containers: Containers) -> None:
    write_project(dispatch.repo, '{"schemaVersion": 1, "securityLevel": "sentinel"}')
    dispatch.refuse("plain", "project.json is not valid")
    assert containers.calls() == []


def test_dispatch_without_a_recorded_worker_refuses_repeat_and_resume(dispatch: DispatchBench) -> None:
    dispatch.start("old")
    assert dispatch.wait("old").returncode == 0
    with sqlite3.connect(_home.dispatch_journal(dispatch.home)) as db:
        db.execute("UPDATE dispatches SET launch = json_remove(launch, '$.worker'), session_id = ?", (SESSION,))
    message = "dispatch old has no recorded worker. Start a fresh dispatch with a new id."
    with pytest.raises(DispatchError) as repeated:
        dispatch.admit("old")
    assert str(repeated.value) == message
    with pytest.raises(DispatchError) as resumed:
        dispatch.admit("next", resume="old")
    assert str(resumed.value) == message


def test_rejected_and_repeated_requests_build_nothing(containers: Containers, dispatch: DispatchBench) -> None:
    configure_guest(dispatch)
    dispatch.refuse("other-thread", "overseer lease", account="claude-g", thread="another-thread")
    assert containers.builds() == []
    dispatch.start("boxed", account="claude-g")
    assert len(containers.builds()) == 1
    assert dispatch.start("boxed", account="claude-g")["skip"]
    assert len(containers.builds()) == 1
    assert dispatch.wait("boxed", CONTAINED_WAIT).returncode == 0


def test_invalid_project_file_stops_a_repeat_too(dispatch: DispatchBench) -> None:
    dispatch.start("plain")
    write_project(dispatch.repo, '{"schemaVersion": 1, "securityLevel": "sentinel"}')
    dispatch.refuse("plain", "project.json is not valid")


@pytest.mark.usefixtures("containers")
def test_contained_allows_separate_targets_after_an_account_rename(dispatch: DispatchBench) -> None:
    agent = configure_guest(dispatch)
    bound = [agent.tool, None, os.path.normcase(str(_home.resolve_directory(Path(agent.config_dir))))]
    assert reserve(dispatch.home, "held", account="old-name", repo=dispatch.repo, launch={"fingerprint": bound})
    worktree = second_worktree(dispatch)
    dispatch.start("second", worktree=worktree, account="claude-g")
    assert dispatch.wait("second", CONTAINED_WAIT).returncode == 0


def test_guest_folder_may_not_overlap_the_repository_or_worktree(dispatch: DispatchBench, containers: Containers) -> None:
    for number, folder in enumerate((dispatch.repo / "account", dispatch.worktree / "account", dispatch.repo)):
        settings = _home.settings_path(dispatch.home)
        data = json.loads(settings.read_text(encoding="utf-8"))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".credentials.json").write_text("{}", encoding="utf-8")
        data["agents"] = [row for row in data["agents"] if row["id"] != "claude-g"] + [{"id": "claude-g", "tool": "claude", "configDir": str(folder), "worker": "container"}]
        settings.write_text(json.dumps(data), encoding="utf-8")
        dispatch.refuse(f"over-{number}", "overlaps the repository or worktree", account="claude-g")
    assert containers.builds() == []


def test_guest_folder_below_a_linked_parent_outside_the_home_is_refused(tmp_path: Path) -> None:
    real, outside = tmp_path / "real", tmp_path / "outside"
    (real / "acct").mkdir(parents=True)
    (real / "acct" / ".credentials.json").write_text("{}", encoding="utf-8")
    outside.mkdir()
    link(outside / "linked", real)
    home = tmp_path / "home"
    home.mkdir()
    agent = Agent.model_validate({"id": "claude-g", "tool": "claude", "configDir": str(outside / "linked" / "acct"), "worker": "container"})
    with pytest.raises(SecurityError, match="contains a link"):
        _security.guest_folder(home, agent, settings_for(agent))


def test_guest_folder_below_a_linked_home_is_refused(tmp_path: Path) -> None:
    real, redirected = tmp_path / "real", tmp_path / "redirected"
    real.mkdir()
    link(redirected, real)
    agent = guest(redirected)
    with pytest.raises(SecurityError, match="contains a link"):
        _security.guest_folder(redirected, agent, settings_for(agent))


def test_setup_and_install_never_run_the_host_cli_on_a_guest_folder(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    guest_folder = lifecycle.home / ".legion" / "agents" / "claude-g"
    guest_folder.mkdir(parents=True)
    data = json.loads(lifecycle.settings.read_text(encoding="utf-8"))
    data["agents"].append({"id": "claude-g", "tool": "claude", "configDir": str(guest_folder), "worker": "container"})
    lifecycle.settings.write_text(json.dumps(data), encoding="utf-8")
    lifecycle.invoke("setup")
    lifecycle.install()
    assert sorted(path.name for path in guest_folder.iterdir()) == []
    assert (lifecycle.account("claude") / "fake-cli.log").exists()


def test_explicit_setup_refuses_a_guest_account(lifecycle: Lifecycle) -> None:
    lifecycle.enable("claude")
    lifecycle.add("claude")
    folder = lifecycle.home / ".legion" / "agents" / "claude-g"
    data = json.loads(lifecycle.settings.read_text(encoding="utf-8"))
    data["agents"].append({"id": "claude-g", "tool": "claude", "configDir": str(folder), "guest": True})
    settings = json.dumps(data)
    lifecycle.settings.write_text(settings, encoding="utf-8")
    result = lifecycle.invoke("add", "claude", "--id", "claude-g", "--source", str(lifecycle.source), "--yes", code=1)
    assert "Account claude-g uses the removed guest setting." in result.output
    assert "legion add claude --id claude-g --worker container. Keep its folder." in result.output
    assert lifecycle.settings.read_text(encoding="utf-8") == settings
    assert not folder.exists()


def test_host_launch_of_a_guest_account_is_refused(dispatch: DispatchBench) -> None:
    configure_guest(dispatch)
    with pytest.raises(LauncherError, match="runs in a local container"):
        run_account_result("claude-g", [], dispatch.home)


@pytest.fixture(scope="module")
def packaged_guest(tmp_path_factory: pytest.TempPathFactory) -> Path:
    image = tmp_path_factory.mktemp("guest-image")
    _, files = _contained._image_inputs(PLUGIN_ROOT / "containment", None)
    for bundled_tool in ("claude", "codex", "copilot"):
        assert f"skills/legion-{bundled_tool}/limits.py" in files
    for name, content in files.items():
        if name == "guest.py":
            path = image / name
        elif name.startswith("legion/"):
            path = image / "plugin/src" / name
        elif name.startswith("skills/") and name.endswith("/limits.py"):
            path = image / "plugin" / name
        else:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return image / "guest.py"


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_contained_guest_runs_its_packaged_reader(packaged_guest: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    account = tmp_path / "account"
    account.mkdir()
    (account / ".credentials.json").write_text('{"claudeAiOauth":{"accessToken":"guest-fixture","expiresAt":1}}', encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(account))
    driver = """import json, os, runpy, sys, subprocess
from time import time

def check_argv(event, args):
    if event in ("subprocess.Popen", "os.exec"):
        assert "guest-fixture" not in repr(args[1])

sys.addaudithook(check_argv)
if sys.platform == "darwin":
    def keychain_miss(words, **kwargs):
        assert "guest-fixture" not in repr(words)
        return subprocess.CompletedProcess(words, 44)
    subprocess.run = keychain_miss

def exec_probe(program, words):
    assert program == "/usr/bin/timeout"
    assert words[:2] == ["timeout", "--signal=KILL"]
    assert 0 < float(words[2].removesuffix("s")) <= 5
    if words[3] == sys.executable:
        assert words[4] == "-I"
        runpy.run_path(words[5], run_name="__main__")
    else:
        print(json.dumps(words[3:]))

os.execv = exec_probe
os.getuid = lambda: 1000

sys.argv = [sys.argv[1], "probe", "a" * 32, str(time() + 5), "/usr/local/bin/" + sys.argv[2]]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", driver, str(packaged_guest), tool], capture_output=True, timeout=10, creationflags=hidden_creation_flags(), check=False)
    assert result.returncode == 0, result.stderr
    reply = json.loads(result.stdout)
    if tool == "claude":
        assert reply == {"error": "account login expired"}
    else:
        assert reply == ["/usr/local/bin/codex", "app-server", "--listen", "stdio://"]
    assert result.stderr == b""
