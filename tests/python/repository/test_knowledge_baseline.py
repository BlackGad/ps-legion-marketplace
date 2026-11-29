import json
import re
from pathlib import Path

import pytest
from conftest import REPO

SKILLS = REPO / "plugins/legion/skills"
BUNDLE = SKILLS / "legion-knowledge/baseline/docs/knowledge/legion-baseline"
METHODS = REPO / "docs/knowledge-sources/legion-baseline/methods"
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


def test_checkpoint_carries_the_method_index_and_full_methods_verbatim() -> None:
    sources = {item["id"]: item["path"] for item in read_json("checkpoint.json")["inputs"]}
    sections = re.split(rb"\n(?=# )", (BUNDLE / "project-knowledge.md").read_bytes())
    assert (METHODS / "index.md").is_file()
    for source in METHODS.glob("*.md"):
        assert sources.get(f"lb-method-{source.stem}") == source.relative_to(REPO).as_posix()
        assert source.read_bytes() in sections, source.name


@pytest.mark.parametrize(
    ("file", "section", "method", "minimum_rules"),
    [
        ("legion-member/SKILL.md", "Repository layout", "Repository Topology", 1),
        ("legion-overseer/references/reviews.md", "Repository layout", "Repository Topology", 1),
        ("legion-member/SKILL.md", "Documentation", "Documentation Stratification", 2),
    ],
)
def test_every_baked_rule_names_its_source(file: str, section: str, method: str, minimum_rules: int) -> None:
    content = (SKILLS / file).read_text(encoding="utf-8")
    _, heading, rest = content.partition(f"**{section}**\n\n")
    assert heading, file
    rules = rest.split("\n\n", 1)[0].splitlines()
    assert len(rules) >= minimum_rules, file
    for rule in rules:
        assert rule.startswith("- "), rule
        assert f"({method})" in rule, rule
