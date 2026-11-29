import json
from pathlib import Path

from conftest import REPO

BUNDLE = REPO / "plugins/legion/skills/legion-knowledge/baseline/docs/knowledge/legion-baseline"
FILES = {"checkpoint.json", "index.md", "privacy-report.json", "project-knowledge.md", "sources.md"}


def read_json(name: str) -> dict:
    return json.loads((BUNDLE / name).read_text(encoding="utf-8"))


def test_bundle_has_exactly_the_five_files() -> None:
    assert {path.name for path in BUNDLE.iterdir()} == FILES


def test_checkpoint_is_public_with_a_hash_id() -> None:
    checkpoint = read_json("checkpoint.json")
    assert checkpoint["audience"] == "public"
    assert checkpoint["checkpoint_id"].startswith("sha256:")


def test_privacy_report_passed_clean() -> None:
    report = read_json("privacy-report.json")
    assert report["status"] == "passed"
    assert report["findings"] == []
    assert report["overrides"] == []


def test_inputs_are_relative_paths_that_exist_in_the_repository() -> None:
    for item in read_json("checkpoint.json")["inputs"]:
        path = Path(item["path"])
        assert not path.is_absolute(), path
        assert (REPO / path).is_file(), path
