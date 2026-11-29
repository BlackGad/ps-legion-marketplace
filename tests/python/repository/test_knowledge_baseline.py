import json
import re
from pathlib import Path

import pytest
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


@pytest.mark.parametrize("slug", ["milestone-finalisation", "repository-topology"])
def test_checkpoint_carries_the_full_method(slug: str) -> None:
    source_path = f"docs/knowledge-sources/legion-baseline/methods/{slug}.md"
    sources = {item["id"]: item["path"] for item in read_json("checkpoint.json")["inputs"]}
    assert sources.get(f"lb-method-{slug}") == source_path

    method = (REPO / source_path).read_text(encoding="utf-8")
    knowledge = (BUNDLE / "project-knowledge.md").read_text(encoding="utf-8")
    sections = re.split(r"\n(?=# )", knowledge)
    assert method.rstrip("\n") in [section.rstrip("\n") for section in sections]
