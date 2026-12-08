import subprocess
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from legion.core import _home
from legion.core._settings_models import Channel
from legion.services.channels import _teams


def write_teams_binding(home: Path, channel: Channel) -> Path:
    binding = _teams.TeamsBinding.model_validate(
        {"schemaVersion": 1, "key": channel.target, "clientId": "fixture-client", "tenantId": "fixture-tenant", "senderId": "fixture-sender", "conversationId": "fixture-conversation"}
    )
    _teams.write_binding(home, channel.id, binding)
    return _home.channel_folder("channels/teams", channel.id, home)


def patch_probe(monkeypatch: pytest.MonkeyPatch, run: Callable[..., object]) -> None:
    monkeypatch.setattr(_teams, "subprocess", SimpleNamespace(run=run, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired))
