import json
import sys
from pathlib import Path

import pytest
from container_fakes import _script
from launcher_fakes import only_on_path

from legion.core import _settings_io
from legion.core._run import RunResult
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.services.dispatch import _contained
from legion.services.dispatch._security import SecurityError
from legion.services.workers import _container

if sys.platform == "win32":
    import _winapi


@pytest.fixture(autouse=True)
def outside_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A real working directory outside the checkout that contains the fenced test data.
    monkeypatch.chdir(tmp_path.anchor)


def account(home: Path, tool: str = "codex", folder: Path | None = None) -> Agent:
    return Agent.model_validate({"id": f"{tool}-box", "tool": tool, "worker": "container", "configDir": str(folder or home / ".legion/agents" / f"{tool}-box")})


def bind(home: Path, agent: Agent) -> None:
    with _settings_io.writer(home, require_existing=False):
        settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [agent], "channels": []})
        _settings_io.save_locked(home, settings)


def result(output: str = "", code: int = 0) -> RunResult:
    return RunResult(exit_code=code, output=output, error="", timed_out=False)


@pytest.mark.parametrize("initial", [None, b"", b'model = "example"\ncli_auth_credentials_store = "file"\n'])
def test_prepares_codex_file_store(tmp_path: Path, initial: bytes | None) -> None:
    agent = account(tmp_path)
    config = Path(agent.config_dir) / "config.toml"
    if initial is not None:
        config.parent.mkdir(parents=True)
        config.write_bytes(initial)
    _container.prepare_container_profile(tmp_path, agent)
    assert config.read_bytes() == (initial or b'cli_auth_credentials_store = "file"\n')


def test_signin_leaves_nonempty_config_for_owner(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    agent = account(tmp_path)
    bind(tmp_path, agent)
    config = Path(agent.config_dir) / "config.toml"
    config.parent.mkdir(parents=True)
    contents = b"[features]\r\nexample = true\r\n"
    config.write_bytes(contents)
    with pytest.raises(SecurityError, match="top level"):
        _container.prepare_container_profile(tmp_path, agent)
    assert _container.container_signin(tmp_path, agent.id) == 1
    error = capsys.readouterr().err
    assert 'cli_auth_credentials_store = "file"' in error
    assert f"account signin {agent.id}" in error
    assert config.read_bytes() == contents


def test_signin_with_a_missing_named_profile_keeps_the_environment_in_the_retry(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    agent = account(tmp_path).model_copy(update={"worker": "container:analysis"})
    bind(tmp_path, agent)

    assert _container.container_signin(tmp_path, agent.id) == 1

    error = capsys.readouterr().err
    assert f"legion account add codex {agent.id} --container analysis" in error
    assert f"account signin {agent.id}" in error


@pytest.mark.parametrize("contents", ['cli_auth_credentials_store = "keyring"\n', "credential_setting_must_not_be_printed = \n"])
def test_refuses_unsafe_codex_config(tmp_path: Path, contents: str) -> None:
    agent = account(tmp_path)
    folder = Path(agent.config_dir)
    folder.mkdir(parents=True)
    config = folder / "config.toml"
    config.write_text(contents, encoding="utf-8")
    with pytest.raises(SecurityError, match=r"config\.toml") as error:
        _container.prepare_container_profile(tmp_path, agent)
    assert "credential_setting_must_not_be_printed" not in str(error.value)
    assert config.read_text(encoding="utf-8") == contents


def test_refuses_checking_out_an_account_in_the_current_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.chdir(repo)
    agent = account(tmp_path, folder=repo / "profile")
    with pytest.raises(SecurityError, match="overlaps the repository"):
        _container.prepare_container_profile(tmp_path, agent)
    assert not Path(agent.config_dir).exists()


@pytest.mark.parametrize("tool", ["codex", "claude"])
@pytest.mark.parametrize("login", ["present", "missing", "failed", "interrupted", "remapped"])
def test_signin_checks_the_login_metadata_and_reports_a_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str, login: str) -> None:
    monkeypatch.setenv("DOCKER_HOST", "unix:///fixture.sock")
    if login == "remapped":
        monkeypatch.setattr(_container, "current_platform", lambda: "linux")
    agent = account(tmp_path, tool)
    bind(tmp_path, agent)
    folder = Path(agent.config_dir)
    folder.mkdir(parents=True)
    calls: list[list[str]] = []
    image_id = "sha256:" + "ab" * 32
    image = {"Id": image_id, "Config": {"User": "member", "WorkingDir": "/work", "Labels": {"devcontainer.metadata": '[{"remoteUser":"member"}]'}}}

    def fake_command(program: str, args: list[str], *_rest: object, **_options: object) -> RunResult:
        if args == ["--version"]:
            return result()
        assert args[:2] == ["--host", "unix:///fixture.sock"]
        match args[2]:
            case "info":
                if args[-1] == "{{.ID}}":
                    return result("fixture-engine")
                return result("native\nname=userns" if login == "remapped" else "desktop")
            case "build":
                Path(args[args.index("--iidfile") + 1]).write_text(image_id, encoding="utf-8")
                return result()
            case "image":
                assert args[-1] == image_id
                return result(json.dumps([image]))
        pytest.fail(f"unexpected command: {program} {args}")

    def fake_terminal(args: list[str], **options: object) -> object:
        calls.append(args)
        assert options["check"] is False
        if login == "present":
            (folder / ("auth.json" if tool == "codex" else ".credentials.json")).touch()
        if login == "interrupted":
            raise KeyboardInterrupt
        return _container.subprocess.CompletedProcess(args, 7 if login == "failed" else 0)

    monkeypatch.setattr(_contained, "find_command", lambda name: tmp_path / name)
    monkeypatch.setattr(_contained, "run_command", fake_command)
    monkeypatch.setattr(_container.subprocess, "run", fake_terminal)
    assert _container.container_signin(tmp_path, agent.id) == (0 if login == "present" else 1)
    output = capsys.readouterr()
    if login == "remapped":
        assert not calls
        assert "Select Docker Desktop or a local Docker engine without user namespace remapping" in output.err
        return
    (command,) = calls
    assert command.count("--mount") == 1
    assert command[command.index("--mount") + 1] == f"type=bind,source={folder},target=/member/account,bind-recursive=disabled"
    assert command[command.index("--user") + 1] == "member"
    assert all(flag in command for flag in ["--interactive", "--tty", "--rm", image_id])
    expected = ["/usr/local/bin/codex", "login", "--device-auth"] if tool == "codex" else ["/usr/local/bin/claude"]
    assert command[-len(expected) :] == expected
    if login == "present":
        assert "Login file present" in output.out
    else:
        assert "legion --home " in output.err
        assert str(tmp_path) in output.err
        assert f"account signin {agent.id}" in output.err


@pytest.mark.parametrize(
    ("host", "managers", "distribution", "candidate", "expected"),
    [
        ("windows", ["winget"], "", "", ["winget", "install", "--id", "Docker.DockerDesktop", "--exact"]),
        ("macos", ["brew"], "", "", ["brew", "install", "--cask", "docker-desktop"]),
        ("linux", ["apt-get", "apt-cache"], "ubuntu", "1", ["sudo", "apt-get", "install", "docker.io"]),
        ("linux", ["apt-get", "apt-cache"], "ubuntu", "(none)", None),
        ("linux", ["apt-get", "apt-cache"], "debian", "1", None),
        ("windows", [], "", "", None),
        ("macos", [], "", "", None),
        ("linux", [], "ubuntu", "", None),
    ],
)
def test_platform_install_hints_require_the_owner_and_the_matching_manager(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host: str, managers: list[str], distribution: str, candidate: str, expected: list[str] | None
) -> None:
    monkeypatch.setattr(_container, "current_platform", lambda: host)
    monkeypatch.setattr(_container.platform, "freedesktop_os_release", lambda: {"ID": distribution})
    monkeypatch.setattr(_container, "find_command", lambda name: tmp_path / name if name in managers else None)

    def fake_probe(program: str, args: list[str], *_rest: object) -> RunResult:
        assert Path(program).name == "apt-cache"
        assert args == ["policy", "docker.io"]
        return result(f"  Candidate: {candidate}\n")

    monkeypatch.setattr(_container, "run_command", fake_probe)
    steps = _container.container_prerequisites()
    docker, devcontainer = steps
    assert docker.tool == "docker"
    assert docker.command == expected
    assert docker.owner_only
    assert devcontainer.command is None
    assert devcontainer.owner_only
    assert "Node.js" in devcontainer.hint
    with pytest.raises(SecurityError) as error:
        _container.apply_prerequisites(steps)
    assert str(error.value) == docker.hint


@pytest.fixture
def tools_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    commands = {"docker", "npm"}
    monkeypatch.setenv("DOCKER_HOST", "unix:///fixture.sock")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setattr(_container, "find_command", lambda name: tmp_path / name if name in commands else None)
    return commands


@pytest.mark.parametrize("status", ["installed", "failed", "still missing"])
def test_apply_runs_the_approved_installer_and_checks_the_result(tools_on_path: set[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], status: str) -> None:
    docker_calls: list[list[str]] = []

    def fake_check(_program: str, args: list[str], *_rest: object) -> RunResult:
        docker_calls.append(args)
        return result("fixture-engine")

    def fake_install(program: str, args: list[str], *_rest: object) -> RunResult:
        assert Path(program).name == "npm"
        assert args == ["install", "-g", "@devcontainers/cli"]
        if status == "installed":
            tools_on_path.add("devcontainer")
        return RunResult(exit_code=7 if status == "failed" else 0, output="", error="fixture detail that must stay private", timed_out=False)

    monkeypatch.setattr(_contained, "run_command", fake_check)
    monkeypatch.setattr(_container, "run_command", fake_install)
    steps = _container.container_prerequisites()
    assert [step.command for step in steps] == [["npm", "install", "-g", "@devcontainers/cli"]]
    assert len(docker_calls) == 1
    if status == "installed":
        _container.apply_prerequisites(steps)
        assert docker_calls[-2:] == [["--host", "unix:///fixture.sock", "info", "--format", "{{.ID}}"], ["--version"]]
        _container.apply_prerequisites(steps)
        assert "skip: devcontainer (already done)" in capsys.readouterr().out
    else:
        reason = "Could not install" if status == "failed" else "devcontainer is still missing"
        with pytest.raises(SecurityError, match=reason) as error:
            _container.apply_prerequisites(steps)
        assert "fixture detail" not in str(error.value)


@pytest.mark.parametrize("problem", ["remote", "ambiguous", "stopped", "bad-cli", "changed"])
def test_existing_tools_are_never_offered_for_reinstall(tools_on_path: set[str], monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    tools_on_path.add("devcontainer")

    def fake_check(_program: str, args: list[str], *_rest: object) -> RunResult:
        if args == ["--version"]:
            return result(code=int(problem == "bad-cli"))
        return result("fixture-engine", code=int(problem == "stopped"))

    monkeypatch.setattr(_contained, "run_command", fake_check)
    if problem == "changed":
        assert _container.container_prerequisites() == []
        tools_on_path.remove("devcontainer")
        with pytest.raises(SecurityError, match="preview add again"):
            _container.apply_prerequisites([])
        return
    if problem == "remote":
        monkeypatch.setenv("DOCKER_HOST", "ssh://worker.invalid")
    elif problem == "ambiguous":
        monkeypatch.setenv("DOCKER_CONTEXT", "other")
    messages = {"remote": "select a local Docker context", "ambiguous": "unambiguous", "stopped": "start Docker", "bad-cli": "repair it"}
    with pytest.raises(SecurityError, match=messages[problem]):
        _container.container_prerequisites()


def test_profile_refuses_another_accounts_folder(tmp_path: Path) -> None:
    recorded = account(tmp_path, "claude")
    bind(tmp_path, recorded)
    agent = account(tmp_path, folder=Path(recorded.config_dir))
    with pytest.raises(SecurityError, match="shares its folder with account"):
        _container.prepare_container_profile(tmp_path, agent)


@pytest.mark.parametrize("target", ["config.toml", "auth.json"])
def test_refuses_links_before_preparing_or_mounting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], target: str) -> None:
    agent = account(tmp_path)
    folder = Path(agent.config_dir)
    folder.mkdir(parents=True)
    source = tmp_path / "outside"
    source.mkdir()
    try:
        (folder / target).symlink_to(source, target_is_directory=True)
    except OSError:
        if sys.platform != "win32":
            raise
        _winapi.CreateJunction(str(source), str(folder / target))
    if target == "config.toml":
        with pytest.raises(SecurityError, match=r"linked Codex config\.toml"):
            _container.prepare_container_profile(tmp_path, agent)

    def no_docker(_name: str) -> Path:
        pytest.fail("sign-in looked for Docker despite the unsafe profile")

    bind(tmp_path, agent)
    monkeypatch.setattr(_contained, "find_command", no_docker)
    assert _container.container_signin(tmp_path, agent.id) == 1
    assert "linked" in capsys.readouterr().err


@pytest.mark.integration
def test_approved_npm_process_puts_devcontainer_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binaries = tmp_path / "bin"
    binaries.mkdir()
    script = tmp_path / "prerequisite.py"
    script.write_text(
        """import json
import os
import shutil
import sys
from pathlib import Path

tool, *args = sys.argv[1:]
root = Path(os.environ["FAKE_STATE"])
if tool == "npm":
    (root / "install.json").write_text(json.dumps(args), encoding="utf-8")
    program = next((root / "bin").glob("docker*"))
    shutil.copy2(program, program.with_stem("devcontainer"))
elif args == ["--version"]:
    print("fixture-version")
else:
    assert args == ["--host", "unix:///fixture.sock", "info", "--format", "{{.ID}}"]
    print("fixture-engine")
""",
        encoding="utf-8",
    )
    for name in ["docker", "npm"]:
        _script(binaries, name, script, tmp_path)
    only_on_path(monkeypatch, binaries)
    monkeypatch.setenv("DOCKER_HOST", "unix:///fixture.sock")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)

    steps = _container.container_prerequisites()
    assert not (tmp_path / "install.json").exists()
    _container.apply_prerequisites(steps)
    assert json.loads((tmp_path / "install.json").read_text(encoding="utf-8")) == ["install", "-g", "@devcontainers/cli"]
    assert _container.container_prerequisites() == []


@pytest.mark.integration
def test_stock_signin_process_uses_one_mount_and_leaves_a_login_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binaries = tmp_path / "bin"
    binaries.mkdir()
    script = tmp_path / "signin.py"
    script.write_text(
        """import json
import os
import sys
from pathlib import Path

image_id = "sha256:" + "ab" * 32
name, *args = sys.argv[1:]
if name == "devcontainer":
    assert args == ["--version"]
    raise SystemExit(0)
assert args[:2] == ["--host", "unix:///fixture.sock"]
if args[2] == "info":
    print("fixture-engine" if args[-1] == "{{.ID}}" else "desktop")
elif args[2] == "build":
    recipe = Path(args[args.index("--file") + 1])
    assert recipe.read_text(encoding="utf-8").startswith("FROM python:3.12-slim-bookworm@sha256:")
    Path(args[args.index("--iidfile") + 1]).write_text(image_id, encoding="utf-8")
elif args[2:4] == ["image", "inspect"]:
    assert args[-1] == image_id
    print(json.dumps([{"Id": image_id, "Config": {
        "User": "member", "WorkingDir": "/work",
        "Labels": {"devcontainer.metadata": '[{"remoteUser":"member"}]'},
    }}]))
else:
    assert args[2] == "run"
    (Path(os.environ["FAKE_STATE"]) / "docker-run.json").write_text(json.dumps(args), encoding="utf-8")
    assert args.count("--mount") == 1
    source = args[args.index("--mount") + 1].split(",")[1].removeprefix("source=")
    (Path(source) / "auth.json").write_text("{}", encoding="utf-8")
""",
        encoding="utf-8",
    )
    for name in ["docker", "devcontainer"]:
        _script(binaries, name, script, tmp_path)
    only_on_path(monkeypatch, binaries)
    monkeypatch.setenv("DOCKER_HOST", "unix:///fixture.sock")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    agent = account(tmp_path)
    folder = _container.prepare_container_profile(tmp_path, agent)
    bind(tmp_path, agent)

    assert _container.container_signin(tmp_path, agent.id) == 0
    args = json.loads((tmp_path / "docker-run.json").read_text(encoding="utf-8"))
    assert args[:3] == ["--host", "unix:///fixture.sock", "run"]
    assert args.count("--mount") == 1
    assert args[args.index("--mount") + 1] == f"type=bind,source={folder},target=/member/account,bind-recursive=disabled"
    assert args[args.index("--user") + 1] == "member"
    assert all(flag in args for flag in ["--rm", "--interactive", "--tty", "CODEX_HOME=/member/account", "sha256:" + "ab" * 32])
    assert (folder / "auth.json").is_file()
