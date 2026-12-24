# Shared Foundry fixtures use fake agents and fake Azure CLI calls.
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Optional

import pytest
from launcher_fakes import WINDOWS, write_executable

from legion.core._home import settings_path
from legion.services.accounts import _accounts

ACCESS_CALL = "account get-access-token --resource https://cognitiveservices.azure.com -o json"
TOKEN_ANSWER = {"stdout": '{"accessToken":"fake-token","expiresOn":"2026-11-18T18:30:00+00:00"}'}
ENDPOINT = "https://res-a.cognitiveservices.azure.com"


def foundry(account: str, tool: str, default: str, deployments: list[dict[str, str]]) -> dict[str, object]:
    provider = {"kind": "foundry", "endpoint": ENDPOINT, "default": default, "deployments": deployments}
    return {"id": account, "tool": tool, "configDir": f"~/.legion/agents/{account}", "provider": provider}


class Bench:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch, *, with_agents: bool = True) -> None:
        self.monkeypatch = monkeypatch
        self.home = root / "owner with spaces"
        self.bin = root / "bin"
        self.logs = root / "logs"
        for folder in (self.home / ".legion", self.bin, self.logs):
            folder.mkdir(parents=True)
        for name in [name for name in os.environ if name.startswith("LEGION_FAKE_")]:
            monkeypatch.delenv(name)
        for name in [name for name in os.environ if name.startswith("ANTHROPIC_FOUNDRY")]:
            monkeypatch.delenv(name)
        monkeypatch.setenv("PATH", str(self.bin))
        monkeypatch.setenv("LEGION_FAKE_LOG", str(self.logs))
        monkeypatch.setenv("LEGION_FAKE_HOME", str(self.home))
        if WINDOWS:
            monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
        agents = [
            foundry("claude-dev", "claude", "claude-opus-x", [{"name": "claude-opus-x", "model": "claude-opus-x", "alias": "opus"}, {"name": "claude-sonnet-x"}]),
            foundry("copilot-dev", "copilot", "claude-opus-x", [{"name": "claude-opus-x", "model": "claude-opus-x"}, {"name": "claude-sonnet-x"}]),
            foundry("codex-dev", "codex", "gpt-x", [{"name": "gpt-x"}]),
            {"id": "subscription", "tool": "claude", "configDir": "~/.legion/agents/subscription"},
        ]
        settings_path(self.home).parent.mkdir(parents=True)
        settings_path(self.home).write_text(json.dumps({"schemaVersion": 1, "agents": agents if with_agents else [], "channels": []}), encoding="utf-8")
        self.answers({ACCESS_CALL: TOKEN_ANSWER})
        write_executable(self.bin, "az", {})
        for tool in ("claude", "codex", "copilot"):
            write_executable(self.bin, tool, {})

    def answers(self, answers: Mapping[str, Mapping[str, object]]) -> None:
        path = self.logs / "answers.json"
        path.write_text(json.dumps(answers), encoding="utf-8")
        self.monkeypatch.setenv("LEGION_FAKE_AZ_ANSWERS", str(path))

    def calls(self, name: str) -> list[dict[str, object]]:
        log = self.logs / f"{name}.jsonl"
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    def environment(self, name: str) -> dict[str, str]:
        [call] = self.calls(name)
        environment = call["environment"]
        assert isinstance(environment, dict)
        return environment

    def temp_files(self) -> list[Path]:
        folder = self.home / ".legion" / "temp"
        return list(folder.glob("*providers*")) if folder.is_dir() else []


def add_foundry(home: Path, account: str, tool_id: str, endpoint: str, names: list[str], default: Optional[str], aliases: Optional[list[str]], use_standard: bool, list_only: bool) -> list[str]:
    change = _accounts.prepare_foundry(home, account, tool_id, endpoint, names, default, aliases, use_standard, list_only)
    return change if isinstance(change, list) else change()
