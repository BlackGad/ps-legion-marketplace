import json
from pathlib import Path

import pytest

from legion.core import _knowledge_index
from legion.core._knowledge_index import hub_block, knowledge_hub


def knowledge_text(home: Path) -> str:
    hub = knowledge_hub(str(home))
    return hub_block(hub).text if hub is not None else ""


def make_hub(home: Path, topics: dict[str, list[str]], *, enabled: bool = True) -> Path:
    settings = home / ".legion" / "configuration" / "personalisation.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"knowledgeEnabled": enabled}), encoding="utf-8")
    hub = home / ".legion" / "knowledge"
    for name, articles in topics.items():
        wiki = hub / "topics" / name / "wiki" / "topics"
        wiki.mkdir(parents=True)
        (hub / "topics" / name / "_index.md").write_text(f"# Title of {name}\n", encoding="utf-8")
        rows = "".join(f"| [{title}]({title}.md) | summary | 2026-11-27 |\n" for title in articles)
        (wiki / "_index.md").write_text(f"# Topics\n\n| Article | Summary | Updated |\n| --- | --- | --- |\n{rows}", encoding="utf-8")
    (hub / "topics" / ".archive" / "old").mkdir(parents=True)
    (hub / "_index.md").write_text("# Knowledge hub\n", encoding="utf-8")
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


def test_pending_baseline_is_flagged_and_hidden_without_a_completion_record(tmp_path: Path, no_baseline_bundle: Path) -> None:
    ship_baseline(no_baseline_bundle, SHIPPED_ID)
    home = tmp_path / "home"
    make_hub(home, {"alpha": ["One"], SHIPPED_TOPIC: ["Unfinished"]})
    lines = knowledge_text(home).splitlines()
    assert lines[1:] == ["- Title of alpha: One", _knowledge_index.OVERSEER_KNOWLEDGE, BASELINE_LINE]


def test_completed_baseline_is_listed_without_a_notice(tmp_path: Path, no_baseline_bundle: Path) -> None:
    ship_baseline(no_baseline_bundle, SHIPPED_ID)
    home = tmp_path / "home"
    hub = make_hub(home, {SHIPPED_TOPIC: ["Completed"]})
    record_baseline(hub, json.dumps({"checkpointId": SHIPPED_ID, "topic": SHIPPED_TOPIC}))
    lines = knowledge_text(home).splitlines()
    assert lines[1:] == [f"- Title of {SHIPPED_TOPIC}: Completed", _knowledge_index.OVERSEER_KNOWLEDGE]


def test_previous_baseline_stays_visible_during_a_pending_import(tmp_path: Path, no_baseline_bundle: Path) -> None:
    ship_baseline(no_baseline_bundle, SHIPPED_ID)
    home = tmp_path / "home"
    hub = make_hub(home, {OLD_TOPIC: ["Previous"], SHIPPED_TOPIC: ["Unfinished"]})
    record_baseline(hub, json.dumps({"checkpointId": OLD_ID, "topic": OLD_TOPIC}))
    lines = knowledge_text(home).splitlines()
    assert lines[1:] == [f"- Title of {OLD_TOPIC}: Previous", _knowledge_index.OVERSEER_KNOWLEDGE, BASELINE_LINE]


@pytest.mark.parametrize(
    "record",
    ["{broken", "[]", "{}", json.dumps({"checkpointId": SHIPPED_ID, "topic": OLD_TOPIC}), json.dumps({"checkpointId": SHIPPED_ID, "topic": "../owner"})],
)
def test_invalid_completion_record_hides_the_baseline(tmp_path: Path, no_baseline_bundle: Path, record: str) -> None:
    ship_baseline(no_baseline_bundle, SHIPPED_ID)
    home = tmp_path / "home"
    hub = make_hub(home, {SHIPPED_TOPIC: ["Hidden"], OLD_TOPIC: ["Also hidden"]})
    record_baseline(hub, record)
    text = knowledge_text(home)
    assert text.splitlines() == [f"Knowledge hub: {hub}", _knowledge_index.OVERSEER_KNOWLEDGE, BASELINE_LINE]


def test_completion_record_pointing_at_an_archived_topic_counts_as_pending(tmp_path: Path, no_baseline_bundle: Path) -> None:
    ship_baseline(no_baseline_bundle, SHIPPED_ID)
    home = tmp_path / "home"
    hub = make_hub(home, {SHIPPED_TOPIC: ["Archived"]})
    (hub / "topics" / SHIPPED_TOPIC).rename(hub / "topics" / ".archive" / SHIPPED_TOPIC)
    record_baseline(hub, json.dumps({"checkpointId": SHIPPED_ID, "topic": SHIPPED_TOPIC}))
    assert knowledge_text(home).splitlines() == [f"Knowledge hub: {hub}", _knowledge_index.OVERSEER_KNOWLEDGE, BASELINE_LINE]


@pytest.mark.parametrize("contents", ["{broken", json.dumps({"checkpoint_id": "not a checkpoint ID"})])
def test_invalid_bundle_prints_no_baseline_line(tmp_path: Path, no_baseline_bundle: Path, contents: str) -> None:
    bundle = no_baseline_bundle / _knowledge_index.BASELINE_BUNDLE
    bundle.parent.mkdir(parents=True)
    bundle.write_text(contents, encoding="utf-8")
    home = tmp_path / "home"
    make_hub(home, {})
    assert "is not imported" not in knowledge_text(home)


def test_knowledge_off_adds_nothing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    make_hub(home, {"alpha": ["One"]}, enabled=False)
    assert knowledge_text(home) == ""


def test_knowledge_on_without_a_hub_adds_nothing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    make_hub(home, {})
    (home / ".config" / "llm-wiki").mkdir(parents=True)
    (home / ".config" / "llm-wiki" / "config.json").write_text(json.dumps({"hub_path": str(tmp_path / "missing")}), encoding="utf-8")
    assert knowledge_text(home) == ""


def test_overseer_gets_the_hub_block_with_titles(tmp_path: Path) -> None:
    home = tmp_path / "home"
    hub = make_hub(home, {"alpha": ["One", "Two"], "beta": []})
    text = knowledge_text(home)
    assert text.splitlines() == [
        f"Knowledge hub: {hub}",
        "- Title of alpha: One; Two",
        "- Title of beta",
        _knowledge_index.OVERSEER_KNOWLEDGE,
    ]


def test_hub_over_the_cap_lists_topic_names_only(tmp_path: Path) -> None:
    home = tmp_path / "home"
    hub = make_hub(home, {f"topic{number:02}": ["One"] for number in range(41)})
    lines = knowledge_text(home).splitlines()
    assert lines[1] == "- Title of topic00"
    assert len(lines) == 1 + 40 + 1 + 1
    assert lines[-2] == f"more in {hub / '_index.md'}"
    assert "One" not in "".join(lines)


def test_malformed_hub_files_are_skipped(tmp_path: Path) -> None:
    home = tmp_path / "home"
    hub = make_hub(home, {"alpha": ["One"], "beta": ["Two"]})
    (hub / "topics" / "alpha" / "wiki" / "topics" / "_index.md").write_bytes(b"\x80\xff| [x](y) |\n")
    (hub / "topics" / "beta" / "_index.md").write_bytes(b"\x80\xff")
    (hub / "topics" / "beta" / "wiki" / "concepts").mkdir()
    (hub / "topics" / "beta" / "wiki" / "concepts" / "_index.md").mkdir()
    text = knowledge_text(home)
    assert f"Knowledge hub: {hub}" in text
    assert "- beta: Two" in text
    (home / ".legion" / "configuration" / "personalisation.json").write_text("{bad", encoding="utf-8")
    assert knowledge_text(home) == ""


def test_one_huge_topic_is_bounded_and_points_to_the_index(tmp_path: Path) -> None:
    home = tmp_path / "home"
    hub = make_hub(home, {"alpha": [f"Article number {number}" for number in range(5000)], "beta": ["Two"]})
    text = knowledge_text(home)
    topic_lines = [line for line in text.splitlines() if line.startswith("- ")]
    assert len("\n".join(topic_lines)) <= _knowledge_index.MAX_BLOCK_CHARS
    assert "Article number 0" in text
    assert "Article number 4999" not in text
    assert f"more in {hub / '_index.md'}" in text.splitlines()


def test_over_the_cap_reads_no_article_indexes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    hub = make_hub(home, {f"topic{number:02}": ["One"] for number in range(41)})
    read_text = Path.read_text

    def read_index(path: Path, encoding: str | None = None, errors: str | None = None) -> str:
        if path.is_relative_to(hub):
            assert "wiki" not in path.relative_to(hub).parts, "article index read"
        return read_text(path, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", read_index)
    assert "more in" in knowledge_text(home)
