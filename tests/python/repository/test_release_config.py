import json
import re

from conftest import REPO
from test_workflows import WORKFLOWS, job_blocks


def test_release_please_versions_all_three_manifests() -> None:
    config = json.loads((REPO / "release-please-config.json").read_text(encoding="utf-8"))
    manifest = json.loads((REPO / ".release-please-manifest.json").read_text(encoding="utf-8"))
    package = config["packages"]["."]
    assert re.fullmatch(r"\d+\.\d+\.\d+", manifest["."])
    assert package["release-type"] == "simple"
    assert package["include-component-in-tag"] is False
    files = package["extra-files"]
    assert sorted(file["path"] for file in files) == [
        "plugins/legion/.claude-plugin/plugin.json",
        "plugins/legion/.codex-plugin/plugin.json",
        "plugins/legion/plugin.json",
    ]
    for file in files:
        assert file["type"] == "json"
        assert file["jsonpath"] == "$.version"
        plugin = json.loads((REPO / file["path"]).read_text(encoding="utf-8"))
        assert plugin["version"] == manifest["."]


def test_stable_moves_to_the_released_commit_only_after_its_tests() -> None:
    assert "stable" not in job_blocks((WORKFLOWS / "release.yml").read_text(encoding="utf-8"))
    workflow = (WORKFLOWS / "stable.yml").read_text(encoding="utf-8")
    assert "workflows: [tests, integration, release]" in workflow
    move = job_blocks(workflow)["move"]
    assert "github.event.workflow_run.event == 'push'" in move
    assert re.search(r"(?m)^    permissions:\n      actions: read\n      contents: write\n(?!      )", move)
    assert re.search(r"(?m)^    timeout-minutes:", move)
    assert "actions/checkout" not in move
    assert "foreach ($name in 'tests', 'integration')" in move
    assert move.index("$run.conclusion -ne 'success'") < move.index("-X PATCH")
    assert "force=false" in move
    assert not re.search(r"--force|force=true", move)
