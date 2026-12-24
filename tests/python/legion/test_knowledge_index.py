import json
from pathlib import Path

import pytest
from launch_fakes import register_launch, seed_guardian
from legion.core import _knowledge_index
from legion.core._knowledge_index import baseline_notice, knowledge_hub
from legion.core._launch_record import read_guardian_launch
from legion.services.context._context import overseer_pack, required_reads
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore


def make_hub(home: Path) -> Path:
    settings = home / ".legion" / "configuration" / "personalisation.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"knowledgeEnabled": True}), encoding="utf-8")
    hub = home / ".legion" / "knowledge"
    hub.mkdir()
    return hub


# The plugin bundle stays absent unless a test installs one, so hub tests see no baseline line.
@pytest.fixture(autouse=True)
def no_baseline_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    plugin = tmp_path / "bundle-plugin"
    plugin.mkdir()
    monkeypatch.setattr(_knowledge_index, "PLUGIN_ROOT", plugin)
    return plugin


def ship_baseline(plugin: Path, checkpoint_id: str) -> None:
    bundle = plugin / _knowledge_index.BASELINE_BUNDLE
    bundle.parent.mkdir(parents=True)
    bundle.write_text(json.dumps({"checkpoint_id": checkpoint_id}), encoding="utf-8")


def record_baseline(hub: Path, text: str) -> None:
    (hub / ".legion-baseline.json").write_text(text, encoding="utf-8")


SHIPPED_ID = "sha256:" + "0123456789abcdef" * 4
SHIPPED_TOPIC = "legion-baseline-0123456789ab"
OLD_ID = "sha256:" + "f" * 64
OLD_TOPIC = "legion-baseline-ffffffffffff"
BASELINE_LINE = 'Legion baseline 0123456789ab (shipped lessons and methods) is not imported; follow legion-knowledge "Baseline".'


@pytest.mark.parametrize(
    "record",
    [None, "{broken", "[]", "{}", json.dumps({"checkpointId": SHIPPED_ID, "topic": OLD_TOPIC}), json.dumps({"checkpointId": SHIPPED_ID, "topic": "../owner"})],
)
def test_missing_or_invalid_baseline_record_is_flagged(tmp_path: Path, no_baseline_bundle: Path, record: str | None) -> None:
    ship_baseline(no_baseline_bundle, SHIPPED_ID)
    hub = make_hub(tmp_path / "home")
    (hub / "topics" / SHIPPED_TOPIC).mkdir(parents=True)
    if record is not None:
        record_baseline(hub, record)
    assert baseline_notice(hub) == BASELINE_LINE


def test_baseline_notice_clears_only_when_shipped_topic_is_imported(tmp_path: Path, no_baseline_bundle: Path) -> None:
    ship_baseline(no_baseline_bundle, SHIPPED_ID)
    hub = make_hub(tmp_path / "home")
    (hub / "topics" / OLD_TOPIC).mkdir(parents=True)
    record_baseline(hub, json.dumps({"checkpointId": OLD_ID, "topic": OLD_TOPIC}))
    assert baseline_notice(hub) == BASELINE_LINE
    record_baseline(hub, json.dumps({"checkpointId": SHIPPED_ID, "topic": SHIPPED_TOPIC}))
    assert baseline_notice(hub) == BASELINE_LINE
    (hub / "topics" / SHIPPED_TOPIC).mkdir()
    assert baseline_notice(hub) is None


@pytest.mark.parametrize("contents", ["{broken", json.dumps({"checkpoint_id": "not a checkpoint ID"})])
def test_invalid_bundle_prints_no_baseline_line(tmp_path: Path, no_baseline_bundle: Path, contents: str) -> None:
    bundle = no_baseline_bundle / _knowledge_index.BASELINE_BUNDLE
    bundle.parent.mkdir(parents=True)
    bundle.write_text(contents, encoding="utf-8")
    assert baseline_notice(make_hub(tmp_path / "home")) is None


@pytest.mark.parametrize("settings", ["{}", "{broken"])
def test_disabled_or_unreadable_knowledge_settings_add_nothing(tmp_path: Path, settings: str) -> None:
    home = tmp_path / "home"
    make_hub(home)
    (home / ".legion/configuration/personalisation.json").write_text(settings, encoding="utf-8")
    assert knowledge_hub(str(home)) is None


def test_knowledge_on_without_a_hub_adds_nothing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    make_hub(home)
    (home / ".config" / "llm-wiki").mkdir(parents=True)
    (home / ".config" / "llm-wiki" / "config.json").write_text(json.dumps({"hub_path": str(tmp_path / "missing")}), encoding="utf-8")
    assert knowledge_hub(str(home)) is None


def test_hub_changes_leave_the_base_read_current(tmp_path: Path, no_baseline_bundle: Path) -> None:
    ship_baseline(no_baseline_bundle, SHIPPED_ID)
    home = tmp_path / "home"
    seed_guardian(home, "river", "Review the work.")
    hub = make_hub(home)
    index = hub / "topics/alpha/wiki/topics/_index.md"
    index.parent.mkdir(parents=True)
    index.write_text("| [One](one.md) | summary | 2026-11-27 |\n", encoding="utf-8")
    (hub / "topics/alpha/_index.md").write_text("# Title of alpha\n", encoding="utf-8")
    launch = read_guardian_launch(home, register_launch(home, repo=tmp_path, guardian="river", session=True))
    assert launch is not None
    base = overseer_pack(home, launch, guardian_store=GuardianStore(home), session_store=SessionStore(home))
    assert f"Knowledge hub index: {hub / '_index.md'}" in base.text
    assert BASELINE_LINE in base.text
    assert "Title of alpha" not in base.text
    reads = Reads(home, launch, session_store=SessionStore(home))
    reads.record("", base.read_tag, reads.generation)

    index.write_text(index.read_text(encoding="utf-8") + "| [Two](two.md) | summary | 2026-11-27 |\n", encoding="utf-8")
    assert required_reads(home, launch, [], guardian_store=GuardianStore(home), session_store=SessionStore(home)) == []
    (hub / "topics" / SHIPPED_TOPIC).mkdir()
    record_baseline(hub, json.dumps({"checkpointId": SHIPPED_ID, "topic": SHIPPED_TOPIC}))
    assert BASELINE_LINE not in overseer_pack(home, launch, guardian_store=GuardianStore(home), session_store=SessionStore(home)).text
    assert required_reads(home, launch, [], guardian_store=GuardianStore(home), session_store=SessionStore(home)) == []

    GuardianStore(home).guardian_notes("river").write_text("Keep notes short.", encoding="utf-8")
    assert required_reads(home, launch, [], guardian_store=GuardianStore(home), session_store=SessionStore(home)) == ["`context({})` or `legion mcp context`"]
