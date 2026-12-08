from __future__ import annotations


import asyncio
import inspect
import json
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from click.testing import CliRunner
from teams_fakes import write_teams_binding

from legion.cli import main
from legion.core import _home, _settings_io, _stop_event
from legion.core._launch_record import launch_path, publish_launch
from legion.core._settings_models import Channel, PersonalisationSettings
from legion.services.channels import _bridge, _teams
from legion.services.lifecycle._self_update import failure_recipients

LAUNCH = "a" * 32
VAULT_VALUE = "fixture-secret"


@pytest.fixture
def channel(tmp_path: Path) -> Channel:
    _home.guardian_profile(tmp_path, "keeper").parent.mkdir(parents=True)
    _home.guardian_profile(tmp_path, "keeper").write_text("Fixture", encoding="utf-8")
    settings = PersonalisationSettings.model_validate(
        {
            "schemaVersion": 1,
            "agents": [{"id": "codex-a", "tool": "codex", "configDir": "~/codex"}],
            "channels": [{"id": "chat", "kind": "teams", "target": "fixture-key", "guardian": "keeper"}],
        }
    )
    with _settings_io.writer(tmp_path, require_existing=False):
        _settings_io.save_locked(tmp_path, settings)
    row = settings.channels[0]
    write_teams_binding(tmp_path, row)
    publish_launch(launch_path(tmp_path, LAUNCH), "codex", "codex-a", guardian=row.guardian, repo=tmp_path, channel=row.id)
    return row


class FakeApp:
    def __init__(self, **options: Any) -> None:
        self.options = options
        self.handlers: dict[str, Callable[[Any], None]] = {}
        self.socket_mode = SimpleNamespace(events=SimpleNamespace(on=self.handlers.__setitem__))
        self.message: Callable[[Any], Awaitable[None]]
        self.calls: list[tuple[Any, ...]] = []
        self.serve: Callable[[FakeApp], Awaitable[None]] | None = None
        self.response: object = SimpleNamespace(id="confirmation")
        self.send_error = False

    def on_message(self, callback: Callable[[Any], Awaitable[None]]) -> None:
        self.message = callback

    async def start(self, *, port: int) -> None:
        self.calls.append(("start", port))
        assert self.serve is not None
        await self.serve(self)

    async def initialize(self) -> None:
        self.calls.append(("initialize",))

    async def send(self, conversation_id: str, text: Any) -> object:
        self.calls.append(("send", conversation_id, text))
        if self.send_error:
            logging.getLogger("microsoft_teams.apps").error("fixture data %s", VAULT_VALUE)
            raise RuntimeError(VAULT_VALUE)
        return self.response

    async def stop(self) -> None:
        self.calls.append(("stop",))


@pytest.fixture
def sdk(monkeypatch: pytest.MonkeyPatch) -> FakeApp:
    app = FakeApp()
    module = ModuleType("microsoft_teams.apps")
    monkeypatch.setattr(module, "App", lambda **options: _configure(app, options), raising=False)
    monkeypatch.setattr(module, "SocketModeOptions", lambda: SimpleNamespace(geos=("amer", "emea", "apac")), raising=False)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    cloud = ModuleType("microsoft_teams.api.auth.cloud_environment")
    monkeypatch.setattr(cloud, "PUBLIC", "public", raising=False)
    monkeypatch.setitem(sys.modules, cloud.__name__, cloud)
    monkeypatch.setattr(_teams, "read_secret", lambda _home, _channel: VAULT_VALUE)
    return app


def _configure(app: FakeApp, options: dict[str, Any]) -> FakeApp:
    app.options = options
    return app


def activity(**overrides: Any) -> SimpleNamespace:
    return SimpleNamespace(
        activity=SimpleNamespace(
            **(
                {
                    "type": "message",
                    "id": "activity-id",
                    "channel_id": "msteams",
                    "conversation": SimpleNamespace(id="fixture-conversation", tenant_id="fixture-tenant", conversation_type="personal", is_group=False),
                    "from_": SimpleNamespace(aad_object_id="fixture-sender"),
                    "channel_data": None,
                    "text": "  hello\r\nthere  ",
                }
                | overrides
            )
        )
    )


def run_receiver(home: Path, row: Channel, callback: _teams.OnText) -> int:
    with _stop_event.registered(home, account=("codex", "codex-a"), launch_id=LAUNCH, guardian=row.guardian, repo=str(home)):
        return asyncio.run(_teams.run(row.id, home, LAUNCH, callback, home=home))


def test_teams_socket_delivers_once_and_keeps_replies_in_the_bound_chat(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    received = []

    async def deliver(text: str, reply: _teams.Reply) -> None:
        received.append(text)
        await reply("reply")

    async def serve(app: FakeApp) -> None:
        for geo in app.options["socket_mode"].geos:
            app.handlers["ready"](SimpleNamespace(geo=geo))
        await app.message(activity())
        await app.message(activity())

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, deliver) == 0
    assert received == ["hello\nthere"]
    assert sdk.calls[1] == ("send", "fixture-conversation", "reply")


@pytest.mark.parametrize(
    "case",
    [
        {"channel_id": "other"},
        {"type": "event"},
        {"conversation": SimpleNamespace(id="fixture-conversation", tenant_id="other", conversation_type="personal", is_group=False)},
        {"conversation": SimpleNamespace(id="other", tenant_id="fixture-tenant", conversation_type="personal", is_group=False)},
        {"conversation": SimpleNamespace(id="fixture-conversation", tenant_id="fixture-tenant", conversation_type="groupChat", is_group=False)},
        {"conversation": SimpleNamespace(id="fixture-conversation", tenant_id="fixture-tenant", conversation_type="personal", is_group=True)},
        {"conversation": SimpleNamespace(id="fixture-conversation", tenant_id=None, conversation_type="personal", is_group=False)},
        {"channel_data": SimpleNamespace(tenant=SimpleNamespace(id="other"))},
        {"from_": SimpleNamespace(aad_object_id="other")},
        {"from_": SimpleNamespace(aad_object_id=None)},
        {"id": None},
        {"text": " \t\r\n "},
    ],
)
def test_teams_socket_refuses_unbound_activities(tmp_path: Path, channel: Channel, sdk: FakeApp, case: dict[str, Any]) -> None:
    async def serve(app: FakeApp) -> None:
        await app.message(activity(**case))

    async def unexpected(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("unbound activity reached the delivery callback")

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, unexpected) == 0
    assert all(call[0] != "send" for call in sdk.calls)


def test_teams_socket_tracks_health_and_releases_claim_on_cancel(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    folder = _teams.folder(tmp_path, channel.id)
    record = folder / "health.json"

    async def serve(app: FakeApp) -> None:
        assert _teams.health(tmp_path, channel.id, LAUNCH) == "starting"
        geos = app.options["socket_mode"].geos
        for geo in geos:
            app.handlers["ready"](SimpleNamespace(geo=geo))
        assert _teams.health(tmp_path, channel.id, LAUNCH) == "ready"
        first = json.loads(record.read_bytes())
        assert first == {"launch": LAUNCH, "pid": os.getpid(), "since": first["since"], "state": "ready"}
        assert _teams.health(tmp_path, channel.id, "b" * 32) == "stale"
        event = SimpleNamespace(geo=geos[0])
        app.handlers["disconnected"](event)
        assert _teams.health(tmp_path, channel.id, LAUNCH) == "disconnected"
        app.handlers["ready"](event)
        app.handlers["reconnected"](event)
        assert _teams.health(tmp_path, channel.id, LAUNCH) == "ready"
        raise asyncio.CancelledError

    async def unexpected(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("unexpected activity")

    sdk.serve = serve
    with pytest.raises(asyncio.CancelledError):
        run_receiver(tmp_path, channel, unexpected)
    assert sdk.calls[-1] == ("stop",)
    assert not (folder / "bridge.pid").exists()
    assert _teams.health(tmp_path, channel.id, LAUNCH) == "stopped"


def test_teams_socket_checks_claim_before_vault_and_again_before_delivery(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch) -> None:
    pid_file = _teams.folder(tmp_path, channel.id) / "bridge.pid"
    reads = []

    def secret(_home: Path, channel_id: str) -> str:
        reads.append(channel_id)
        return VAULT_VALUE

    monkeypatch.setattr(_teams, "read_secret", secret)

    async def unexpected(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("claim was lost before delivery")

    pid_file.write_text(str(os.getpid()), encoding="ascii")
    assert run_receiver(tmp_path, channel, unexpected) == _bridge.CONFLICT
    assert reads == []
    pid_file.unlink()

    async def serve(app: FakeApp) -> None:
        pid_file.unlink()
        await app.message(activity())

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, unexpected) == 0
    assert reads == [channel.id]


def test_teams_socket_sanitizes_start_failure_and_releases_claim(tmp_path: Path, channel: Channel, sdk: FakeApp, capsys: pytest.CaptureFixture[str]) -> None:
    async def serve(_app: FakeApp) -> None:
        raise ValueError(VAULT_VALUE)

    def callback(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("failed socket delivered a message")

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, callback) == 1
    assert _teams.health(tmp_path, channel.id, LAUNCH) == "stopped"
    assert capsys.readouterr().err == "Teams receiver failed during socket delivery\n"


@pytest.mark.parametrize("change", ["missing", "wrong-account", "wrong-tool", "wrong-repo", "console-only", "foreign-owner"])
def test_teams_socket_checks_the_launch_before_opening_the_vault(tmp_path: Path, channel: Channel, sdk: FakeApp, monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    monkeypatch.setattr(_teams, "read_secret", lambda *_: pytest.fail("refused launch tried opening the vault"))
    publish_launch(
        launch_path(tmp_path, LAUNCH),
        "claude" if change == "wrong-tool" else "codex",
        "other" if change == "wrong-account" else "codex-a",
        guardian="other" if change == "foreign-owner" else channel.guardian,
        repo=tmp_path / "other" if change == "wrong-repo" else tmp_path,
        channel="" if change == "console-only" else channel.id,
    )

    def callback(_text: str, _reply: _teams.Reply) -> None:
        pytest.fail("refused launch delivered a message")

    if change == "missing":
        assert asyncio.run(_teams.run(channel.id, tmp_path, LAUNCH, callback, home=tmp_path)) == _bridge.REFUSED
    else:
        assert run_receiver(tmp_path, channel, callback) == _bridge.REFUSED
    assert not sdk.calls


def test_teams_socket_rechecks_ownership_for_delayed_delivery_and_reply(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    received = []

    async def deliver(text: str, reply: _teams.Reply) -> None:
        received.append(text)
        publish_launch(launch_path(tmp_path, LAUNCH), "codex", "codex-a", guardian=channel.guardian, repo=tmp_path, channel="")
        with pytest.raises(_teams.TeamsError, match="active launch"):
            await reply("reply")

    async def serve(app: FakeApp) -> None:
        await app.message(activity())
        await app.message(activity(id="next"))

    sdk.serve = serve
    assert run_receiver(tmp_path, channel, deliver) == 0
    assert received == ["hello\nthere"]
    assert all(call[0] != "send" for call in sdk.calls)


def test_teams_send_cli_authorizes_and_requires_confirmation(tmp_path: Path, channel: Channel, sdk: FakeApp, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    reads = []

    def secret(_home: Path, channel_id: str) -> str:
        reads.append(channel_id)
        return VAULT_VALUE

    monkeypatch.setattr(_teams, "read_secret", secret)
    words = ["--home", str(tmp_path), "teams", "send", "--channel", channel.id]
    assert runner.invoke(main, words, input="hello").exit_code == 2
    assert "Internal" in runner.invoke(main, [*words, "--help"]).output
    assert runner.invoke(main, [*words, "--target", "wrong"], input="hello").exit_code == 1
    assert not sdk.calls
    authorized = [*words, "--target", channel.target]
    assert runner.invoke(main, authorized, input=b"\xff").exit_code == 1
    assert not reads
    assert not sdk.calls
    assert runner.invoke(main, authorized, input="snowman \u2603\n".encode()).exit_code == 0
    assert reads == [channel.id]
    assert sdk.calls == [("initialize",), ("send", "fixture-conversation", "snowman \u2603\n")]
    assert sdk.options["service_url"] == "https://smba.trafficmanager.net/teams"
    assert sdk.options["client_secret"] == VAULT_VALUE
    sdk.response = SimpleNamespace(id="")
    assert runner.invoke(main, authorized, input="hello").exit_code == 1
    sdk.send_error = True
    with caplog.at_level(logging.DEBUG, logger="microsoft_teams.apps"):
        refused = runner.invoke(main, authorized, input="hello")
    assert refused.exit_code == 1
    assert "Teams send" in refused.output
    assert VAULT_VALUE not in refused.output
    assert VAULT_VALUE not in caplog.text


def test_teams_failure_notice_uses_the_current_owner_and_binding(tmp_path: Path, channel: Channel, sdk: FakeApp) -> None:
    assert failure_recipients([channel], [channel.id], "other") == []
    assert failure_recipients([channel], [], channel.guardian) == []
    assert failure_recipients([channel], [channel.id], channel.guardian) == [channel]
    assert _teams.send(channel.id, channel.target, "update failed", home=tmp_path, guardian="other", quiet=True) == 1
    assert not sdk.calls
    assert _teams.send(channel.id, channel.target, "update failed", home=tmp_path, guardian=channel.guardian, quiet=True) == 0
    assert sdk.calls == [("initialize",), ("send", "fixture-conversation", "update failed")]


@pytest.mark.integration
def test_teams_sdk_socket_contract(tmp_path: Path, channel: Channel, monkeypatch: pytest.MonkeyPatch) -> None:
    # The App is real. The test substitutes only the adapter's network start.
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    sdk = import_module("microsoft_teams.apps")
    api = import_module("microsoft_teams.api")

    assert version("microsoft-teams-apps") == "2.2.1"
    monkeypatch.setenv("CLIENT_ID", "other")
    monkeypatch.setenv("CLIENT_SECRET", "other")
    monkeypatch.setenv("TENANT_ID", "other")
    monkeypatch.setenv("SERVICE_URL", "https://wrong.invalid")
    monkeypatch.setenv("CLOUD", "wrong")
    monkeypatch.setattr(_teams, "read_secret", lambda *_: VAULT_VALUE)
    received = []

    async def start(adapter: Any, _port: int) -> None:
        for geo in adapter.options.geos:
            adapter.events.emit("ready", SimpleNamespace(geo=geo))
        assert _teams.health(tmp_path, channel.id, LAUNCH) == "ready"
        event = SimpleNamespace(geo=adapter.options.geos[0])
        adapter.events.emit("disconnected", event)
        assert _teams.health(tmp_path, channel.id, LAUNCH) == "disconnected"
        adapter.events.emit("reconnected", event)
        assert _teams.health(tmp_path, channel.id, LAUNCH) == "ready"

    async def example_send(app: Any, conversation_id: str, text: Any) -> SimpleNamespace:
        assert app.id == "fixture-client"
        assert app.options.tenant_id == "fixture-tenant"
        assert app.options.client_secret == VAULT_VALUE
        assert app.api.service_url == "https://smba.trafficmanager.net/teams"
        assert conversation_id == "fixture-conversation"
        assert text.text == '<quoted messageId="123"/> reply'
        return SimpleNamespace(id="sent")

    original = sdk.App.on_message
    handlers = []

    def on_message(app: Any, handler: Callable[[Any], Awaitable[None]]) -> None:
        handlers.append(handler)
        original(app, handler)

    async def start_app(app: Any, *, port: int) -> None:
        await original_start(app, port=port)
        message = api.MessageActivity.model_validate(
            {
                "type": "message",
                "id": "123",
                "channelId": "msteams",
                "serviceUrl": "https://wrong.invalid",
                "from": {"id": "teams-user", "aadObjectId": "fixture-sender"},
                "recipient": {"id": "fixture-client"},
                "conversation": {"id": "fixture-conversation", "tenantId": "fixture-tenant", "conversationType": "personal", "isGroup": False},
                "text": "hello",
            }
        )
        await handlers[0](SimpleNamespace(activity=message))

    async def deliver(text: str, reply: _teams.Reply) -> None:
        received.append(text)
        await reply("reply")

    original_start = sdk.App.start
    inspect.signature(sdk.App.send).bind(None, "fixture-conversation", "hello")
    monkeypatch.setattr(sdk.App, "on_message", on_message)
    monkeypatch.setattr(sdk.App, "start", start_app)
    monkeypatch.setattr(sdk.App, "send", example_send)
    monkeypatch.setattr(sdk.SocketModeAdapter, "start", start)
    assert run_receiver(tmp_path, channel, deliver) == 0
    assert received == ["hello"]
