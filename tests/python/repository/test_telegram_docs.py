import json
import re
import shlex
import struct

import pytest
from conftest import REPO
from legion.services.channels._telegram import _MENU_COMMANDS

SKILL = REPO / "plugins/legion/skills/legion-telegram"


@pytest.mark.parametrize("name", ["legion-telegram", "legion-voice"])
def test_channel_skills_stop_members_before_owner_work(name: str) -> None:
    skill = (SKILL.parent / name / "SKILL.md").read_text(encoding="utf-8")
    _, heading, body = skill.partition("\n## Identity and hard rules\n")
    assert heading
    gate = body.strip().split("\n\n", 1)[0]
    assert "`LEGION_ROLE=member` is set, or `LEGION_TASK` is set" in gate
    assert "stop before" in gate.lower()
    assert "overseer" in gate


@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_telegram_adapters_drain_the_owner_queue(tool: str) -> None:
    adapter = (SKILL / f"references/tools/{tool}.md").read_text(encoding="utf-8")
    assert "while `more` is true" in adapter
    if tool == "codex":
        assert "end of each wait cycle" in adapter


def test_bundled_connection_test_image_is_a_96_by_96_png() -> None:
    image = (SKILL / "assets/test.png").read_bytes()
    assert image[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack_from(">II", image, 16) == (96, 96)


def test_send_examples_name_no_target_and_keep_explicit_formats() -> None:
    send = (SKILL / "references/send.md").read_text(encoding="utf-8")
    payloads = [json.loads(payload) for payload in re.findall(r"(?s)```json\s*(.*?)\s*```", send)]
    assert [payload["format"] for payload in payloads] == ["markdown", "text"]
    assert all(not {"chat_id", "chat", "channel"} & payload.keys() for payload in payloads)
    assert payloads[0]["text"] == r"Connection test\."
    usage = re.search(r"(?m)^legion mcp channel_write -p action send .+$", send)
    assert usage
    assert shlex.split(usage[0]) == ["legion", "mcp", "channel_write", "-p", "action", "send", "-p", "text", "Tests pass.", "-p", "format", "text"]
    assert "legion mcp channel_write --input message.json" in send
    assert "[formats.md](formats.md)" in send
    formats = (SKILL / "references/formats.md").read_text(encoding="utf-8").lower()
    assert "default each independently" in formats
    assert "format the profile names stays" in formats


def test_menu_commands_match_the_code_and_menu_check_is_in_connection_steps() -> None:
    communication = (REPO / "plugins/legion/skills/legion-overseer/references/communication.md").read_text(encoding="utf-8")
    line = re.search(r"(?m)^A channel message that is exactly one menu command.*$", communication)
    assert line
    assert re.findall(r"`/(\w+)`", line[0]) == [item["command"] for item in _MENU_COMMANDS]
    assert "Legion checks the command menu on connected launches" in (SKILL / "references/connect.md").read_text(encoding="utf-8")
