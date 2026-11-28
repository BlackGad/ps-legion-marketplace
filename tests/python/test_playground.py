import importlib.util
import io
import json
import subprocess
import sys
import tarfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest


PLAY = Path(__file__).resolve().parents[1] / "playground" / "play.py"
SPEC = importlib.util.spec_from_file_location("playground_play", PLAY)
assert SPEC
assert SPEC.loader
play = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(play)

INTENT = """---
covers: plugins/legion/src/legion/services/lifecycle/*, install.sh
os: linux
budget: 15
---
Goal: install.
"""


def write(folder: Path, name: str, text: str) -> None:
    (folder / name).write_text(text, encoding="utf-8")


def test_parse_intent_reads_front_matter_and_body() -> None:
    intent = play.parse_intent("install", INTENT)
    assert intent.name == "install"
    assert intent.covers == ["plugins/legion/src/legion/services/lifecycle/*", "install.sh"]
    assert intent.os == "linux"
    assert intent.budget == 15
    assert intent.text.strip() == "Goal: install."


def test_parse_intent_rejects_missing_front_matter() -> None:
    with pytest.raises(ValueError, match="front matter"):
        play.parse_intent("bad", "Goal only.")


def test_parse_intent_rejects_unknown_os() -> None:
    with pytest.raises(ValueError, match="os"):
        play.parse_intent("bad", INTENT.replace("os: linux", "os: beos"))


def test_select_lists_only_playgrounds_whose_paths_changed(tmp_path: Path) -> None:
    write(tmp_path, "a.md", INTENT)
    write(tmp_path, "b.md", INTENT.replace("covers: plugins/legion/src/legion/services/lifecycle/*, install.sh", "covers: install.ps1"))
    names = [intent.name for intent in play.select(["plugins/legion/src/legion/services/lifecycle/apply.py"], tmp_path)]
    assert names == ["a"]
    assert play.select(["README.md"], tmp_path) == []


def test_shipped_intents_parse_and_cover_something() -> None:
    intents = play.load_intents(PLAY.parent / "intents")
    assert len(intents) >= 3
    assert all(intent.covers and intent.budget > 0 for intent in intents)


@pytest.mark.parametrize("name", ["other-app-windows-1", "legion-play-windows-2", "legion-play-linux-04"])
def test_stop_rejects_names_outside_the_allocated_slots(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_docker(command: list[str], **_options: object) -> None:
        pytest.fail(f"Stop reached Docker with {command}")

    monkeypatch.setattr("subprocess.run", fake_docker)
    monkeypatch.setattr(sys, "argv", [str(PLAY), "stop", name])
    with pytest.raises(SystemExit, match="not a playground container name"):
        play.main()


@pytest.mark.parametrize(("os_name", "count", "message"), [("windows", 1, "one Windows playground container"), ("linux", 3, "three Linux playground containers")])
def test_start_refuses_when_the_container_limit_is_reached(os_name: str, count: int, message: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def docker(*args: str, **_options: bool) -> str:
        if args[0] == "version":
            return os_name
        if args[0] == "ps":
            return "\n".join(f"legion-play-{os_name}-{index}" for index in range(1, count + 1))
        pytest.fail(f"start tried to {args[0]} a container at the limit")

    monkeypatch.setattr(play, "docker", docker)
    monkeypatch.setattr(sys, "argv", [str(PLAY), "start", os_name])
    with pytest.raises(SystemExit, match=message):
        play.main()


USAGE_INTENT = INTENT.replace("budget: 15", "budget: 15\nsecrets: claude-token, codex-auth")


def test_usage_requires_explicit_selection(tmp_path: Path) -> None:
    write(tmp_path, "usage-loop.md", USAGE_INTENT)
    assert play.load_intents(tmp_path)[0].secrets == ["claude-token", "codex-auth"]
    assert play.select(["install.sh"], tmp_path) == []
    with pytest.raises(ValueError, match="unknown secret"):
        play.parse_intent("bad", USAGE_INTENT.replace("codex-auth", "codex-key"))


def test_usage_container_arguments(tmp_path: Path) -> None:
    secrets = {"claude-token": tmp_path / "claude-token", "codex-auth": tmp_path / "codex" / "auth.json"}
    args = play.usage_create_args(secrets, 30)
    assert args.count("--mount") == 2
    assert all(f"type=bind,source={path},target=/run/secrets/{name},readonly" in args for name, path in secrets.items())
    assert args[:4] == ["--memory", "4g", "--cpus", "2"]
    assert args[-2:] == ["sleep", "1920"]


@pytest.mark.parametrize("overseer", ["claude", "codex"])
def test_usage_start_mounts_only_selected_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overseer: str) -> None:
    root = tmp_path / "fake-login"
    (root / "codex").mkdir(parents=True)
    write(root / "codex", "auth.json", "{}")
    # An invalid Claude token makes even an accidental validation fail.
    write(root, "claude-token", "fake claude" if overseer == "codex" else "fake-claude")
    monkeypatch.setattr(play, "project_root", lambda: tmp_path / "repo")
    monkeypatch.setattr(play, "ROOT", tmp_path / "checkout")
    monkeypatch.setattr(play, "copy_branch", lambda *_args: None)
    commands: list[tuple[str, ...]] = []
    secrets = {"codex-auth"} if overseer == "codex" else {"codex-auth", "claude-token"}

    def docker(*args: str, **_options: bool) -> str:
        commands.append(args)
        if args[0] == "version":
            return "linux"
        if args[:2] == ("image", "inspect"):
            return "fake-image"
        if args[0] == "inspect":
            return json.dumps([{"Mounts": [{"Destination": f"/run/secrets/{key}", "Type": "bind", "RW": False} for key in secrets]}])
        return ""

    monkeypatch.setattr(play, "docker", docker)
    argv = [str(PLAY), "start", "linux", "--intent", "usage-loop", "--secrets", str(root)]
    if overseer == "codex":
        argv.extend(("--overseer", overseer))
    monkeypatch.setattr(sys, "argv", argv)
    play.main()
    create = next(command for command in commands if command[0] == "create")
    assert f"{play.SOURCE_LABEL}={root}" in create
    assert create.count("--mount") == len(secrets)
    for key in secrets:
        assert any(arg.endswith(f"target=/run/secrets/{key},readonly") for arg in create)
    assert all(not {"-e", "--env", "--env-file"}.intersection(command) for command in commands)
    if overseer == "codex":
        assert all("/run/secrets/claude-token" not in arg for command in commands for arg in command)


def test_overseer_option_requires_usage_intent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(play, "docker", lambda *_args, **_options: pytest.fail("Docker reached without a usage intent"))
    monkeypatch.setattr(sys, "argv", [str(PLAY), "start", "linux", "--overseer", "codex"])
    with pytest.raises(SystemExit, match="--overseer requires"):
        play.main()


@pytest.mark.parametrize("bad", ["inside", "missing", "json"])
def test_usage_rejects_invalid_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    repo = tmp_path / "repo"
    root = tmp_path / "external" if bad != "inside" else repo / "private"
    (root / "codex").mkdir(parents=True)
    write(root / "codex", "auth.json", "{}")
    if bad != "missing":
        write(root, "claude-token", '{"unexpected":"json"}' if bad == "json" else "test-claude")
    monkeypatch.setattr(play, "ROOT", repo)
    monkeypatch.setattr(play, "project_root", lambda: repo)
    with pytest.raises(SystemExit, match={"inside": "repository", "missing": "claude-token", "json": "one line"}[bad]):
        play.usage_sources(root)


def test_leak_report_names_locations_only(capsys: pytest.CaptureFixture[str]) -> None:
    token = b"fake-token-do-not-print"
    assert play.report_leaks([("docker logs", token), ("report.md", token), ("path/" + token.decode(), token)], {"claude-token": [token]})
    output = capsys.readouterr().out
    assert "leak: docker logs (claude-token)" in output
    assert "leak: report.md (claude-token)" in output
    assert "leak: path/" in output
    assert token.decode() not in output


def test_codex_overseer_copy_is_exempt_only_in_codex_mode() -> None:
    token = b"fake-overseer-access-token"
    entries = [(f"{play.AGENTS}/overseer-a/auth.json", token)]
    secrets = {play.CODEX_LOGIN: [token]}
    assert not play.report_leaks(entries, secrets, overseer="codex")
    assert play.report_leaks(entries, secrets)


def test_usage_watchdog_exit_fails_even_with_clean_scan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    commands = []

    def docker(*args: str, **_options: bool) -> str:
        commands.append(args)
        if args[0] == "inspect":
            return '[{"Config":{"Labels":{"legion.playground.usage":"1"}},"State":{"Running":false,"ExitCode":0}}]'
        return ""

    monkeypatch.setattr(play, "ensure_mode", lambda *_args: None)
    monkeypatch.setattr(play, "docker", docker)
    monkeypatch.setattr(play, "scan_usage", lambda *_args: True, raising=False)
    with pytest.raises(SystemExit, match="watchdog"):
        play.stop("legion-play-linux-1", False, report=tmp_path / "report.md")
    assert any(command[0] == "rm" for command in commands)


def test_docker_commands_never_set_environment() -> None:
    for path in PLAY.parent.glob("*.py"):
        words = path.read_text(encoding="utf-8")
        assert all(f'"{flag}"' not in words and f"'{flag}'" not in words for flag in ("-e", "--env", "--env-file"))


@pytest.mark.skipif(sys.platform != "linux", reason="usage stages run on Linux")
def test_codex_usage_stages_call_the_fake_accounts(tmp_path: Path) -> None:
    local_bin = tmp_path / ".local" / "bin"
    local_bin.mkdir(parents=True)
    (tmp_path / "demo").mkdir()
    (tmp_path / "tools").mkdir()
    write(tmp_path / "tools", "deadline", str(int(time.time()) + 1800))
    script = (PLAY.parent / "usage-loop.sh").read_text(encoding="utf-8").replace("/work/", f"{tmp_path}/").replace("/opt/usage/", f"{tmp_path}/tools/")
    write(tmp_path, "usage-loop.sh", script)
    write(local_bin, "legion", '#!/bin/sh\nprintf "%s\\n" "$@" >>"$HOME/calls"\nprintf "%s\\n" USAGE_OK\n')
    write(local_bin, "timeout", '#!/bin/sh\nset -eu\ntest "$1" = --signal=KILL\ntest "$2" -gt 0 && test "$2" -le 1800\nshift 2\nexec "$@"\n')
    for command in ("legion", "timeout"):
        (local_bin / command).chmod(0o700)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    for stage in ("ping", "oversee"):
        result = subprocess.run(["/bin/sh", str(tmp_path / "usage-loop.sh"), stage], env=env, capture_output=True, text=True, check=True)
        assert result.stdout.startswith(f"{stage}: ")
    calls = (tmp_path / "calls").read_text(encoding="utf-8")
    assert calls.count("run\n--account\noverseer-a\n--\nexec\n") == 2
    assert calls.count("run\n--account\nmember-a\n--\nexec\n") == 1
    assert "--sandbox\nread-only\n" in calls
    assert "--dangerously-bypass-approvals-and-sandbox\n" in calls
    assert "--json\n" in calls
    assert "--max-budget-usd" not in calls

    write(tmp_path / "tools", "deadline", "0")
    result = subprocess.run(["/bin/sh", str(tmp_path / "usage-loop.sh"), "oversee"], env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 124
    assert (tmp_path / "calls").read_text(encoding="utf-8") == calls


@pytest.mark.parametrize("location", ["docker logs", "report", "container", "clean", "codex-clean", "codex-report", "codex-member-log"])
def test_usage_stop_scans_stopped_container_and_retains_leaks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], location: str) -> None:
    codex_only = location.startswith("codex-")
    planted = "planted-fake-codex-overseer-refresh" if codex_only else "planted-fake-claude-value"
    auth = json.dumps({"tokens": {"access_token": "fake-codex-access", "refresh_token": "fake-codex-refresh", "id_token": "fake-codex-id"}})
    overseer_auth = auth.replace("fake-codex-refresh", "planted-fake-codex-overseer-refresh")
    member_auth = auth.replace("fake-codex-refresh", "planted-fake-codex-member-refresh")
    report = tmp_path / "report.md"
    root = tmp_path / "secrets"
    (root / "codex").mkdir(parents=True)
    if not codex_only:
        write(root, "claude-token", planted)
    write(root / "codex", "auth.json", auth)
    write(tmp_path, report.name, planted if location in ("report", "codex-report") else "clean")
    monkeypatch.setattr(play, "project_root", lambda: tmp_path / "repo")
    monkeypatch.setattr(play, "ROOT", tmp_path / "checkout")
    monkeypatch.setattr(play, "ensure_mode", lambda *_args: None)
    commands: list[str] = []
    labels = {play.USAGE_LABEL: "1", play.SOURCE_LABEL: str(root)}
    if codex_only:
        labels["legion.playground.overseer"] = "codex"
    info = {
        "Config": {"Labels": labels},
        "State": {"Running": True, "ExitCode": 0},
        "Mounts": [{"Destination": f"/run/secrets/{name}", "Type": "bind", "RW": False} for name in (["codex-auth"] if codex_only else play.SECRET_FILES)],
    }

    def docker(command: str, *_args: str) -> str:
        commands.append(command)
        if command == "stop":
            info["State"] = {"Running": False, "ExitCode": 137}
        return json.dumps([info])

    def tar(*files: tuple[str, str]) -> bytes:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            for filename, content in files:
                entry = tarfile.TarInfo(filename)
                data = content.encode()
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
        return buffer.getvalue()

    @contextmanager
    def docker_output(command: str, *_args: str, **_options: bool) -> Iterator[io.BytesIO]:
        assert commands.count("stop") == 1
        copies = [("agents/member-a/auth.json", member_auth)]
        if codex_only:
            copies.insert(0, ("agents/overseer-a/auth.json", overseer_auth))
        log = {"docker logs": planted, "codex-member-log": "planted-fake-codex-member-refresh"}.get(location, "")
        data = {
            "cp": tar(*copies),
            "logs": log.encode(),
            "export": tar(
                *[(f"{play.AGENTS.lstrip('/')}/{path.removeprefix('agents/')}", content) for path, content in copies], ("work/demo/evidence.log", planted if location == "container" else "clean")
            ),
        }
        yield io.BytesIO(data[command])

    monkeypatch.setattr(play, "docker", docker)
    monkeypatch.setattr(play, "docker_output", docker_output)
    if location in ("clean", "codex-clean"):
        play.stop("legion-play-linux-1", False, report=report)
        assert commands[-1] == "rm"
        assert "safety: ok" in capsys.readouterr().out
    else:
        with pytest.raises(SystemExit, match="kept stopped"):
            play.stop("legion-play-linux-1", False, report=report)
        assert "rm" not in commands
        output = capsys.readouterr().out
        assert planted not in output
        assert "planted-fake-codex-member-refresh" not in output
        assert "leak:" in output
        assert ("(codex-auth)" if codex_only else "(claude-token)") in output


@pytest.mark.skipif(sys.platform == "win32", reason="the usage shims run on Linux")
@pytest.mark.parametrize(("shim", "command"), [("claude-token", "claude"), ("codex-auth", "codex")])
def test_usage_shim_sanitizes_child_environment(tmp_path: Path, shim: str, command: str) -> None:
    token = tmp_path / "mounted-claude-token"
    write(tmp_path, token.name, "fake-claude-oauth\r\n")
    write(tmp_path, "auth.json", "{}")
    script = (PLAY.parent / "shims" / shim).read_text(encoding="utf-8").replace("/run/secrets/claude-token", str(token))
    write(tmp_path, shim, script)
    fake = tmp_path / command
    write(tmp_path, command, '#!/bin/sh\nprintf "%s\\n" "${CLAUDE_CODE_OAUTH_TOKEN-unset}" "${CODEX_HOME-unset}" "${OPENAI_API_KEY-unset}" "$*"\n')
    fake.chmod(0o700)
    env = {"PATH": f"{tmp_path}:/usr/bin", "CODEX_HOME": str(tmp_path), "CLAUDE_CODE_OAUTH_TOKEN": "inherited", "OPENAI_API_KEY": "inherited"}
    result = subprocess.run(["/bin/sh", str(tmp_path / shim), "two words"], env=env, capture_output=True, text=True, check=True)
    expected = ["fake-claude-oauth", "unset", "unset", "two words"]
    if command == "codex":
        expected = ["unset", str(tmp_path), "unset", "-c cli_auth_credentials_store=file two words"]
    assert result.stdout.splitlines() == expected
