import sys
from pathlib import Path

import pytest

from legion.services.dispatch._brief_paths import unseen_path

if sys.platform == "win32":
    import _winapi


@pytest.mark.parametrize(
    ("brief", "expected"),
    [
        ("Read private/notes.md.", "private/notes.md"),
        (r"Read private\notes.md.", "private/notes.md"),
        ('Read "private/field notes.md".', "private/field notes.md"),
        ("Read [notes](<private/field notes.md>).", "private/field notes.md"),
        ("Run `show private/notes.md`.", "private/notes.md"),
        ('Run `show "private/field notes.md"`.', "private/field notes.md"),
        ("Read [notes](public/notes.md).", None),
        ("Read [notes](loose.md).", "loose.md"),
        ("Read `notes.md` from LEGION_INBOX.", None),
        ("Read {repo}/private/notes.md and <repo>/private/notes.md.", None),
        ("Read https://example.invalid/private/notes.md.", None),
        ("Read $ROOT/private/notes.md.", None),
        ("Inspect private/*.md and [contact](mailto:help@example.invalid).", None),
        ("Write private/future.md. Use input/output as prose.", None),
        ("Read ../loose.md outside the checkouts.", None),
        ("Read public/../private/notes.md.", "private/notes.md"),
    ],
)
def test_unseen_path_classifies_literal_checkout_references(tmp_path: Path, brief: str, expected: str | None) -> None:
    repo, lane = tmp_path / "repo", tmp_path / "lane"
    for name in ("private/notes.md", "private/field notes.md", "public/notes.md", "loose.md"):
        path = lane / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    (tmp_path / "loose.md").touch()
    assert unseen_path(brief, lane, repo, {Path("public/notes.md")}) == expected


def test_unseen_path_checks_absolute_references_under_either_root(tmp_path: Path) -> None:
    repo, lane = tmp_path / "repo", tmp_path / "lane"
    for root in (repo, lane, tmp_path / "elsewhere"):
        root.mkdir()
        path = root / "field notes.md"
        path.touch()
        expected = "field notes.md" if root in (repo, lane) else None
        assert unseen_path(f'Read "{path}".', lane, repo, set()) == expected


def test_unseen_path_does_not_treat_a_link_as_a_tracked_input(tmp_path: Path) -> None:
    lane, outside = tmp_path / "lane", tmp_path / "outside"
    lane.mkdir()
    outside.mkdir()
    (outside / "notes.md").touch()
    link = lane / "linked"
    if sys.platform == "win32":
        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)
    assert unseen_path("Read linked/notes.md.", lane, lane, {Path("linked/notes.md")}) == "linked/notes.md"
    (lane / "notes.md").touch()
    assert unseen_path("Read linked/../notes.md.", lane, lane, {Path("notes.md")}) == "linked/../notes.md"
