import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import REPO


def member_schemas() -> Iterator[Path]:
    for folder in ["plugins/legion/skills", "tests/fixtures/tools"]:
        for descriptor in sorted((REPO / folder).glob("*/tool.json")):
            member = json.loads(descriptor.read_bytes()).get("member")
            if member is not None:
                yield descriptor.with_name(member["options"])


@pytest.mark.parametrize("schema", list(member_schemas()), ids=lambda path: path.parent.name)
def test_every_member_tool_has_the_two_modes(schema: Path) -> None:
    mode = json.loads(schema.read_bytes())["properties"]["mode"]
    assert mode["enum"] == ["Full access", "Limited"]
    assert mode["default"] == "Full access"
    assert "platforms" not in mode
