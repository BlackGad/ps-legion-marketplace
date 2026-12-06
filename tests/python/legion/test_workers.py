import json
import re
import shlex
import sys
from pathlib import Path

import pytest
from dispatch_fakes import reserve
from settings_fakes import save_settings
from ssh_fake import Workers, windows_executable

from legion.core import _settings_io
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.services.accounts import _accounts
from legion.services.workers import WorkerError, _setup

IDENTITY = "5b1e" * 8
OTHER = "9c2d" * 8
MARKER = "synthetic-secret-value"
PROTOCOL_LINE = "exchange protocol 1 expected, worker speaks 2; update Legion on the side that is older."
ADMIN = "Legion does not run as an administrator on a worker; use a dedicated login."
# One scripted answer per verb: the worker's own words and exit code. Each call is also logged by the fake ssh.
SCRIPT = (
    "import json, pathlib, sys\n"
    "here = pathlib.Path(__file__).parent\n"
    "replies = json.loads((here / 'replies.json').read_text())\n"
    "code, text = replies.get(sys.argv[2], [2, 'worker verb is unavailable'])\n"
    "print(text)\n"
    "sys.exit(code)\n"
)


# A worker whose account is absent until account-add has run.
STATEFUL = (
    "import json, pathlib, sys\n"
    "added = pathlib.Path(__file__).parent / 'added'\n"
    "verb = sys.argv[2]\n"
    "if verb == 'account-add':\n"
    "    added.write_text('x')\n"
    "    print('added')\n"
    "elif verb == 'account':\n"
    "    print(json.dumps({'state': 'ok' if added.exists() else 'absent', 'tool': 'claude' if added.exists() else None}))\n"
    "else:\n"
    "    sys.exit(2)\n"
)


def hello(identity: str | None, os: str = "linux") -> list[object]:
    return [0, json.dumps({"protocol": 1, "os": os, "root": "/run/remote", "identity": identity})]


def account(state: str, tool: str | None = "claude") -> list[object]:
    return [0, json.dumps({"state": state, "tool": tool})]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


@pytest.fixture
def workers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workers:
    fake = Workers(tmp_path)
    fake.on_path(monkeypatch)
    fake.add("build-box", legion=SCRIPT)
    return fake


def reply(workers: Workers, **verbs: list[object]) -> None:
    folder = workers.state / "workers" / "build-box"
    path = folder / "replies.json"
    known = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    known.update({verb.replace("_", "-"): answer for verb, answer in verbs.items()})
    path.write_text(json.dumps(known), encoding="utf-8")


def verbs(workers: Workers) -> list[str]:
    return [call[call.index("_remote") + 1] for call in workers.remote_calls()]


def stored(home: Path) -> PersonalisationSettings:
    return _settings_io.load(home)


def record(home: Path, *, accounts: tuple[tuple[str, str], ...] = (), identity: str = IDENTITY) -> None:
    settings = {
        "schemaVersion": 1,
        "agents": [{"id": name, "tool": "claude", "worker": worker} for name, worker in accounts],
        "channels": [],
        "workers": [{"id": "build-box", "identity": identity}],
    }
    save_settings(home, PersonalisationSettings.model_validate(settings))


def test_setup_plans_without_yes_and_changes_nothing(home: Path, workers: Workers) -> None:
    reply(workers, hello=hello(None))
    assert _setup.setup(home, "build-box", False) == ["enroll worker build-box", "record worker build-box", "Nothing changed. Run again with --yes to apply."]
    assert verbs(workers) == ["hello"]
    assert not (home / ".legion").exists()


def test_setup_enrolls_records_and_a_repeat_skips(home: Path, workers: Workers) -> None:
    reply(workers, hello=hello(None), enroll=[0, IDENTITY])
    assert _setup.setup(home, "build-box", True) == ["enrolled: worker build-box", "wrote: worker build-box in the settings"]
    assert [(entry.id, entry.identity) for entry in stored(home).workers or []] == [("build-box", IDENTITY)]
    reply(workers, hello=hello(IDENTITY))
    assert _setup.setup(home, "build-box", True) == ["skip: worker build-box (already done)"]
    assert verbs(workers) == ["hello", "enroll", "hello"]


def test_setup_refuses_a_worker_that_is_now_another_machine(home: Path, workers: Workers) -> None:
    record(home)
    reply(workers, hello=hello(OTHER))
    with pytest.raises(WorkerError) as refusal:
        _setup.setup(home, "build-box", True)
    assert str(refusal.value) == "worker build-box now reaches a different machine or login; settle its runs, then legion worker remove build-box and set it up again."
    reply(workers, hello=hello(None))
    with pytest.raises(WorkerError, match="different machine or login"):
        _setup.setup(home, "build-box", True)
    assert verbs(workers) == ["hello", "hello"]


def test_setup_refuses_an_identity_that_the_worker_made_invalid(home: Path, workers: Workers) -> None:
    reply(workers, hello=hello(None), enroll=[0, "not-an-identity"])
    with pytest.raises(WorkerError, match="does not understand"):
        _setup.setup(home, "build-box", True)
    assert not (home / ".legion").exists()


@pytest.mark.parametrize(
    ("marker", "line"),
    [
        ("untrusted-build-box", "worker build-box: the host key is not trusted; check it yourself with ssh build-box, then run this again."),
        ("down-build-box", "worker build-box: cannot connect over ssh; check Host build-box in your SSH config."),
    ],
)
def test_setup_names_each_connection_failure_without_ssh_text(home: Path, workers: Workers, marker: str, line: str) -> None:
    workers.mark(marker)
    workers.mark("stderr-build-box.txt", MARKER)
    with pytest.raises(WorkerError) as refusal:
        _setup.setup(home, "build-box", True)
    assert str(refusal.value) == line
    assert MARKER not in str(refusal.value)


def test_setup_names_a_missing_legion_on_the_worker(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Workers(tmp_path)
    fake.on_path(monkeypatch)
    fake.add("build-box", legion=None)
    # The worker's shell reports the missing program; the host reads only its class.
    fake.mark("stderr-build-box.txt", f"legion: command not found {MARKER}\n")
    with pytest.raises(WorkerError) as refusal:
        _setup.setup(home, "build-box", True)
    assert str(refusal.value) == "worker build-box: Legion is not on the PATH of SSH sessions there; install it for this login and run this again."


def test_setup_refuses_an_alias_with_a_refused_ssh_setting_before_any_call(home: Path, workers: Workers) -> None:
    workers.configure("build-box", f"setenv TOKEN={MARKER}")
    with pytest.raises(WorkerError) as refusal:
        _setup.setup(home, "build-box", True)
    assert str(refusal.value) == "worker build-box: your SSH config sets SetEnv for this host; remove it for Host build-box."
    assert MARKER not in str(refusal.value)
    assert workers.remote_calls() == []


@pytest.mark.parametrize(
    ("text", "line"),
    [
        (ADMIN, f"worker build-box: {ADMIN}"),
        (PROTOCOL_LINE, f"worker build-box: {PROTOCOL_LINE}"),
        ("this worker operating system is not supported", "worker build-box: Legion workers on this operating system are not supported yet."),
        (f"unrecognised {MARKER}", "worker build-box: the worker refused the request."),
    ],
)
def test_setup_shows_only_the_workers_known_refusals(home: Path, workers: Workers, text: str, line: str) -> None:
    reply(workers, hello=[2, text])
    with pytest.raises(WorkerError) as refusal:
        _setup.setup(home, "build-box", True)
    assert str(refusal.value) == line


def test_setup_refuses_a_system_outside_windows_linux_and_macos(home: Path, workers: Workers) -> None:
    reply(workers, hello=hello(None, os="freebsd"))
    with pytest.raises(WorkerError, match="Legion workers on this operating system are not supported yet"):
        _setup.setup(home, "build-box", True)


def test_setup_refuses_an_answer_it_cannot_read(home: Path, workers: Workers) -> None:
    reply(workers, hello=[0, "[1, 2]"])
    with pytest.raises(WorkerError, match="does not understand"):
        _setup.setup(home, "build-box", True)
    reply(workers, hello=[0, "plain words"])
    with pytest.raises(WorkerError, match="does not understand"):
        _setup.setup(home, "build-box", True)


def test_remove_changes_the_record_only_and_repeats_as_a_skip(home: Path, workers: Workers) -> None:
    assert _setup.remove(home, "build-box") == ["skip: worker build-box (already done)"]
    record(home)
    assert _setup.remove(home, "build-box") == ["removed: worker build-box (nothing was changed on the worker)"]
    assert stored(home).workers is None
    assert _setup.remove(home, "build-box") == ["skip: worker build-box (already done)"]
    assert workers.calls() == []


def test_remove_is_refused_while_accounts_are_placed_there(home: Path) -> None:
    record(home, accounts=(("claude-remote", "build-box"), ("claude-other", "build-box")))
    with pytest.raises(WorkerError) as refusal:
        _setup.remove(home, "build-box")
    assert str(refusal.value) == "worker build-box still has accounts: claude-remote, claude-other; remove them first."
    assert [entry.id for entry in stored(home).workers or []] == ["build-box"]


def test_add_remote_plans_adopts_and_repeats(home: Path, workers: Workers) -> None:
    record(home)
    reply(workers, account=account("ok"))
    sign_in = "Sign in on build-box: legion worker signin build-box --account claude-remote"
    plan = _accounts.add_remote(home, "claude-remote", "claude", "build-box", False)
    assert plan == ["record account claude-remote on worker build-box", "Nothing changed. Run again with --yes to apply."]
    assert _settings_io.load(home).agents == []
    assert _accounts.add_remote(home, "claude-remote", "claude", "build-box", True) == ["wrote: account claude-remote on worker build-box", sign_in]
    assert [(agent.id, agent.worker, agent.config_dir) for agent in stored(home).agents] == [("claude-remote", "build-box", None)]
    assert _accounts.add_remote(home, "claude-remote", "claude", "build-box", True) == ["skip: account claude-remote (already done)", sign_in]
    assert verbs(workers) == ["account", "account"]


def test_add_remote_adds_on_the_worker_only_with_yes(home: Path, workers: Workers) -> None:
    record(home)
    # A stateful worker: the account is absent until account-add has run.
    (workers.state / "workers" / "build-box" / "legion.py").write_text(STATEFUL, encoding="utf-8")
    plan = _accounts.add_remote(home, "claude-remote", "claude", "build-box", False)
    assert plan == ["add account claude-remote on worker build-box", "record account claude-remote on worker build-box", "Nothing changed. Run again with --yes to apply."]
    assert verbs(workers) == ["account"]
    lines = _accounts.add_remote(home, "claude-remote", "claude", "build-box", True)
    assert lines[0] == "wrote: account claude-remote on worker build-box"
    assert verbs(workers) == ["account", "account", "account-add", "account"]
    added = next(call for call in workers.remote_calls() if "account-add" in call)
    assert added[added.index("_remote") + 1 :] == ["account-add", "1", IDENTITY, "claude-remote", "claude"]
    assert [(agent.id, agent.worker) for agent in stored(home).agents] == [("claude-remote", "build-box")]


@pytest.mark.parametrize("answer", [account("ok", "codex"), account("mismatch", "claude"), account("mismatch", None)])
def test_add_remote_refuses_an_account_that_is_not_a_stock_account_of_the_tool(home: Path, workers: Workers, answer: list[object]) -> None:
    record(home)
    reply(workers, account=answer)
    with pytest.raises(_accounts.AccountError) as refusal:
        _accounts.add_remote(home, "claude-remote", "claude", "build-box", True)
    assert str(refusal.value) == "account claude-remote on build-box is not a stock claude account in its own folder; choose another id."
    assert stored(home).agents == []
    assert "account-add" not in verbs(workers)


def test_add_remote_refusals_call_nothing(home: Path, workers: Workers) -> None:
    record(home)
    save_settings(home, stored(home).model_copy(update={"agents": [Agent.model_validate({"id": "claude-a", "tool": "claude", "configDir": str(home / "a")})]}))
    with pytest.raises(_accounts.AccountError, match=re.escape("Copilot runs on this machine only for now.")):
        _accounts.add_remote(home, "copilot-remote", "copilot", "build-box", True)
    with pytest.raises(_accounts.AccountError, match=re.escape("unknown worker 'other-box'; run legion worker setup other-box first.")):
        _accounts.add_remote(home, "claude-remote", "claude", "other-box", True)
    with pytest.raises(_accounts.AccountError, match="account 'claude-a' already exists"):
        _accounts.add_remote(home, "claude-a", "claude", "build-box", True)
    assert workers.calls() == []


def test_add_remote_reports_a_worker_that_cannot_be_reached(home: Path, workers: Workers) -> None:
    record(home)
    workers.mark("down-build-box")
    with pytest.raises(_accounts.AccountError, match="cannot connect over ssh"):
        _accounts.add_remote(home, "claude-remote", "claude", "build-box", True)
    assert stored(home).agents == []


def test_signin_refuses_a_changed_identity_before_the_program_opens(home: Path, workers: Workers) -> None:
    record(home, accounts=(("claude-remote", "build-box"),))
    reply(workers, account=[2, "worker identity does not match"], signin=[0, "program opened"])
    with pytest.raises(WorkerError, match="now reaches a different machine or login"):
        _setup.signin(home, "build-box", "claude-remote")
    assert verbs(workers) == ["account"]


def test_signin_refuses_accounts_that_are_not_remote_or_not_ready(home: Path, workers: Workers) -> None:
    record(home, accounts=(("claude-remote", "build-box"),))
    save_settings(home, stored(home).model_copy(update={"agents": [*stored(home).agents, Agent.model_validate({"id": "claude-a", "tool": "claude", "configDir": str(home / "a")})]}))
    with pytest.raises(WorkerError, match=re.escape("account claude-a runs on this machine; sign in with the tool's own login.")):
        _setup.signin(home, "build-box", "claude-a")
    with pytest.raises(WorkerError, match="unknown account 'nobody'"):
        _setup.signin(home, "build-box", "nobody")
    with pytest.raises(WorkerError, match="unknown worker 'other-box'"):
        _setup.signin(home, "other-box", "claude-remote")
    reply(workers, account=account("absent", None))
    with pytest.raises(WorkerError, match=re.escape("account claude-remote on build-box is not ready; run legion add claude --id claude-remote --worker build-box.")):
        _setup.signin(home, "build-box", "claude-remote")
    assert verbs(workers) == ["account"]


def test_signin_runs_the_interactive_pipe_after_the_checks(home: Path, workers: Workers) -> None:
    record(home, accounts=(("claude-remote", "build-box"),))
    reply(workers, account=account("ok"), signin=[0, "signed in"])
    assert _setup.signin(home, "build-box", "claude-remote") == 0
    assert verbs(workers) == ["account", "signin"]
    interactive = workers.remote_calls()[-1]
    assert interactive[0] == "-t"
    assert "RequestTTY=force" in interactive
    reply(workers, signin=[3, "closed"])
    assert _setup.signin(home, "build-box", "claude-remote") == 3


def test_removing_a_remote_account_asks_the_worker_then_forgets_it(home: Path, workers: Workers) -> None:
    record(home, accounts=(("claude-remote", "build-box"),))
    reply(workers, account_remove=[0, "removed"])
    assert _accounts.remove(home, "claude-remote") == ["Config folder kept on worker build-box."]
    assert stored(home).agents == []
    assert verbs(workers) == ["account-remove"]
    assert _accounts.remove(home, "claude-remote") == ["skip: account remove claude-remote (already done)"]
    assert verbs(workers) == ["account-remove"]


@pytest.mark.parametrize("marker", ["down-build-box", "untrusted-build-box"])
def test_removing_a_remote_account_on_an_unreachable_worker_keeps_the_worker_side(home: Path, workers: Workers, marker: str) -> None:
    record(home, accounts=(("claude-remote", "build-box"),))
    workers.mark(marker)
    assert _accounts.remove(home, "claude-remote") == ["account claude-remote is still set up on build-box; remove it there yourself if you no longer need it."]
    assert stored(home).agents == []


def test_removing_a_remote_account_is_refused_while_runs_are_unsettled(home: Path, workers: Workers) -> None:
    record(home, accounts=(("claude-remote", "build-box"),))
    assert reserve(home, "first", account="claude-remote", launch={"worker": "build-box", "remote": "pending"})
    assert reserve(home, "second", account="claude-remote", launch={"worker": "build-box", "remote": "cleanup"})
    with pytest.raises(_accounts.AccountError) as refusal:
        _accounts.remove(home, "claude-remote")
    assert str(refusal.value) == "account claude-remote has runs to settle on build-box: first, second."
    assert [agent.id for agent in stored(home).agents] == ["claude-remote"]
    assert workers.calls() == []


def test_a_remote_account_cannot_be_renamed_or_taken_over_by_a_local_add(home: Path) -> None:
    record(home, accounts=(("claude-remote", "build-box"),))
    with pytest.raises(_accounts.AccountError, match=re.escape("remote accounts cannot be renamed yet; remove and add it again.")):
        _accounts.rename(home, "claude-remote", "claude-renamed")
    with pytest.raises(_accounts.AccountError, match="account 'claude-remote' already exists"):
        _accounts.add_subscription(home, "claude-remote", "claude")
    with pytest.raises(_accounts.AccountError, match="already exists with other values"):
        _accounts.configure_subscription(home, "claude-remote", "claude", None)
    assert [(agent.id, agent.worker) for agent in stored(home).agents] == [("claude-remote", "build-box")]


@pytest.mark.integration
def test_setup_add_signin_and_remove_through_the_real_worker_entry(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workers = Workers(tmp_path)
    folder = workers.add(
        "build-box",
        legion=("import sys\nsys.path.pop(0)\nfrom legion.cli import main\nfrom legion.services.workers import _lifetime\n_lifetime.administrator = lambda: False\nmain()\n"),
    )
    fake = folder.parent / "stock.py"
    fake.write_text("import os, sys\nprint('stock', os.environ['CODEX_HOME'], sys.stdin.read())\n", encoding="utf-8")
    if sys.platform == "win32":
        windows_executable(folder.parent / "bin" / "codex.exe", [sys.executable, str(fake)])
    else:
        executable = folder.parent / "bin" / "codex"
        executable.write_text(f'#!/bin/sh\nexec {shlex.join([sys.executable, str(fake)])} "$@"\n', encoding="utf-8")
        executable.chmod(0o700)
    workers.on_path(monkeypatch)
    assert _setup.setup(home, "build-box", False)[-1] == "Nothing changed. Run again with --yes to apply."
    assert _setup.setup(home, "build-box", True)[0] == "enrolled: worker build-box"
    assert _setup.setup(home, "build-box", True) == ["skip: worker build-box (already done)"]
    sign_in = "Sign in on build-box: legion worker signin build-box --account codex-remote"
    assert _accounts.add_remote(home, "codex-remote", "codex", "build-box", False)[-1] == "Nothing changed. Run again with --yes to apply."
    assert not (folder / ".legion/agents/codex-remote").exists()
    assert _accounts.add_remote(home, "codex-remote", "codex", "build-box", True) == ["wrote: account codex-remote on worker build-box", sign_in]
    assert (folder / ".legion/agents/codex-remote").is_dir()
    assert _accounts.add_remote(home, "codex-remote", "codex", "build-box", True) == ["skip: account codex-remote (already done)", sign_in]
    with pytest.raises(_accounts.AccountError, match="account 'codex-remote' already exists"):
        _accounts.add_remote(home, "codex-remote", "claude", "build-box", True)
    assert _setup.signin(home, "build-box", "codex-remote") == 0
    with pytest.raises(WorkerError, match="still has accounts: codex-remote"):
        _setup.remove(home, "build-box")
    assert _accounts.remove(home, "codex-remote") == ["Config folder kept on worker build-box."]
    assert (folder / ".legion/agents/codex-remote").is_dir()
    assert _setup.remove(home, "build-box") == ["removed: worker build-box (nothing was changed on the worker)"]
    # The worker is enrolled again with the same identity once it is set up again.
    assert _setup.setup(home, "build-box", True)[0] == "enrolled: worker build-box"
