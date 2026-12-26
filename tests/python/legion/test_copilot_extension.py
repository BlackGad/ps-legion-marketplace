import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import REPO


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["guardian", "unlaunched", "member", "task", "pairing", "direct"])
def test_copilot_letter_extension(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("Node is missing, so nothing tests the Copilot extension")
        pytest.skip("Node is needed to run the Copilot extension")
    sdk = tmp_path / "node_modules/@microsoft/copilot-sdk"
    sdk.mkdir(parents=True)
    (sdk / "package.json").write_text('{"exports":{"./extension":"./extension.mjs"}}', encoding="utf-8")
    (sdk / "extension.mjs").write_text("export const joinSession = globalThis.joinFixtureSession;\n", encoding="utf-8")
    shutil.copyfile(REPO / "plugins/legion/extensions/legion-letters/extension.mjs", tmp_path / "extension.mjs")
    driver = tmp_path / "driver.mjs"
    shutil.copyfile(REPO / "tests/fixtures/copilot-letters.mjs", driver)
    monkeypatch.delenv("NODE_OPTIONS", raising=False)
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path))
    for name in ("LEGION_LAUNCH_ID", "LEGION_OVERSEER_WINDOW", "LEGION_ROLE", "LEGION_TASK", "LEGION_PAIRING"):
        monkeypatch.delenv(name, raising=False)
    if mode != "unlaunched":
        monkeypatch.setenv("LEGION_LAUNCH_ID", "a" * 32)
    if mode not in {"unlaunched", "direct"}:
        monkeypatch.setenv("LEGION_OVERSEER_WINDOW", "a" * 32)
    if mode == "pairing":
        monkeypatch.setenv("LEGION_PAIRING", "fixture")
    if mode == "member":
        monkeypatch.setenv("LEGION_ROLE", "MEMBER")
    if mode == "task":
        monkeypatch.setenv("LEGION_TASK", "fixture")

    result = subprocess.run([node, str(driver), mode], cwd=tmp_path, capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode == 0, result.stderr
    assert (result.stdout, result.stderr) == ("", "")
    assert not list(tmp_path.glob(".legion-wake-*"))
