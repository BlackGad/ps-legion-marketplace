import re
import sys
from pathlib import Path

import pytest
from legion.core._home import repository_notes_path
from legion.core._place import Place
from legion.services.context._pack import (
    ContextPack,
    build_base_pack,
    build_member_pack,
    build_place_pack,
)
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_store import GuardianStore

if sys.platform == "win32":
    import _winapi


@pytest.fixture
def sources(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    notes = home / ".legion/configuration/notes.md"
    workflow = repo / ".legion/configuration/workflow.md"
    profile = home / ".legion/guardians/example/profile.md"
    for path in (notes, workflow, profile):
        path.parent.mkdir(parents=True, exist_ok=True)
    return home, repo, notes, workflow, profile


def test_private_pack_precedence(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    home, repo, notes, workflow, profile = sources
    workflow.write_text("## Overrides\nRepo override\n## Repository choices\nRepo choice\n- Rules file: `AGENTS.md`\n", encoding="utf-8")
    notes.write_text("## Overrides\nGlobal override\n## Preferences\nGlobal preference\n", encoding="utf-8")
    profile.write_text("Profile tone\n", encoding="utf-8")
    profile.with_name("notes.md").write_text("Guardian preference\n", encoding="utf-8")
    (repo / "AGENTS.md").write_text("Read me separately\n", encoding="utf-8")
    (repo / ".legion/.git").mkdir()
    place = Place(repo, repo)
    base = build_base_pack(home, "example", tool="codex", guardian_store=GuardianStore(home))
    local = build_place_pack(home, place, launch_place=place, auto_rules="AGENTS.md")
    assert "repository Overrides, global Overrides, safety defaults" in base.text
    assert "personal repository notes, Guardian notes, global notes, repository rules" in base.text
    assert all(part in base.text for part in ("Global override", "Global preference", "Profile tone", "Guardian preference"))
    assert "Repo override" not in base.text
    assert "Repo choice" not in base.text
    assert all(part in local.text for part in ("Repo override", "Repo choice", "Rules file: `AGENTS.md`"))
    assert "Read me separately" not in local.text
    assert "Global preference" not in local.text
    assert "Read me separately" in build_place_pack(home, place, launch_place=Place(home, home), auto_rules="AGENTS.md").text
    (repo / "AGENTS.md").write_text("Changed rules", encoding="utf-8")
    updated = build_place_pack(home, place, launch_place=place, auto_rules="AGENTS.md")
    assert updated.text == local.text
    assert updated.read_tag != local.read_tag


def test_pack_shows_own_guardian_and_one_line_per_peer(tmp_path: Path) -> None:
    home = tmp_path / "home"
    profile = GuardianStore(home).create_guardian(Guardian("river", "River Keeper", ["developer", "release news"]), "Keep it short.")
    profile.with_name("notes.md").write_text("My recurring preference.", encoding="utf-8")
    peer = GuardianStore(home).create_guardian(Guardian("stone", "Stone Keeper", ["reviewer", "release news"]), "Peer character.")
    peer.with_name("notes.md").write_text("Peer preference.", encoding="utf-8")
    unfinished = GuardianStore(home).create_guardian(Guardian("fern", "Fern", ["developer"]), "Other character.")
    unfinished.with_name("guardian.json").unlink()
    pack = build_base_pack(home, "river", tool="codex", guardian_store=GuardianStore(home))
    assert "River Keeper (river)\n\nDuties\n\n- developer\n- release news" in pack.text
    assert "Keep it short." in pack.text
    assert "My recurring preference." in pack.text
    assert pack.text.split("## Other Guardians\n\n", 1)[1].split("\n\n", 1)[0].splitlines() == [
        "- fern/guardian.json is missing. Fix: Run legion --guardian fern in a terminal to set its name and duty.",
        "- Stone Keeper (stone) — reviewer | release news",
    ]
    assert "Peer character." not in pack.text
    assert "Peer preference." not in pack.text


@pytest.mark.parametrize("own_record", [None, '{"name":"River","duties":["developer"],}'])
def test_pack_names_broken_own_and_peer_guardian_files(tmp_path: Path, own_record: str | None) -> None:
    home = tmp_path / "home"
    own = GuardianStore(home).create_guardian(Guardian("river", "River", ["developer"]), "Keep it short.")
    peer = GuardianStore(home).create_guardian(Guardian("stone", "Stone", ["reviewer"]), "Peer profile")
    missing_profile = GuardianStore(home).create_guardian(Guardian("fern", "Fern", ["developer"]), "Other profile")
    record = own.with_name("guardian.json")
    if own_record is None:
        record.unlink()
    else:
        record.write_text(own_record, encoding="utf-8")
    peer.with_name("guardian.json").write_text('{"name":"Stone","duties":["reviewer"],}', encoding="utf-8")
    missing_profile.unlink()

    pack = build_base_pack(home, "river", tool="codex", guardian_store=GuardianStore(home))

    own_issue = (
        "river/guardian.json is missing. Fix: Run legion --guardian river in a terminal to set its name and duty."
        if own_record is None
        else "river/guardian.json is unreadable. Fix: Restore a regular guardian.json with a name and one or more duties."
    )
    own_section, peers = pack.text.split("## Other Guardians\n\n")
    assert own_issue in own_section
    assert "Keep it short." in own_section
    assert "stone/guardian.json is unreadable. Fix: Restore a regular guardian.json with a name and one or more duties." in peers
    assert "fern/profile.md is missing. Fix:" in peers
    assert "stone/guardian.json is missing" not in peers


@pytest.mark.parametrize("override_body", ["", "Team override\n- Rules file: `ignored.md`\n### Nested\nNested override\n"])
def test_shared_workflow_overrides_are_ignored_and_reported(sources: tuple[Path, Path, Path, Path, Path], override_body: str) -> None:
    home, repo, notes, workflow, _ = sources
    personal = repository_notes_path(home, repo)
    personal.parent.mkdir(parents=True)
    personal.write_text("## Overrides\nPersonal override\n## For every agent\nPersonal rule\n## Preferences\nPersonal only\n", encoding="utf-8")
    notes.write_text("## Overrides\nGlobal override\n## For every agent\nGlobal rule\n## Preferences\nGlobal only\n", encoding="utf-8")
    workflow.write_text(f"## Repository choices\nTeam choice\n## Overrides ##\n{override_body}## Task\nTeam rule\n- Rules file: `AGENTS.md`\n", encoding="utf-8")

    place = Place(repo, repo)
    pack = build_place_pack(home, place, launch_place=place)
    warning = "The shared workflow has an Overrides section. Legion ignores this section. Move personal rules to your notes."
    assert pack.text.count(warning) == 1
    assert all(line not in pack.text for line in ("Team override", "Nested override", "ignored.md", "Global only"))
    assert all(line in pack.text for line in ("Personal override", "Personal only", "Team choice", "Team rule", "AGENTS.md (missing)"))


def test_pack_labels_absent_non_regular_and_invalid_utf8_sources(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    home, repo, notes, workflow, profile = sources
    profile.parent.rmdir()
    notes.write_bytes(b"\xff")
    workflow.mkdir()
    base = build_base_pack(home, "example", tool="codex", guardian_store=GuardianStore(home))
    place = Place(repo, repo)
    local = build_place_pack(home, place, launch_place=place)

    assert "notes.md (unreadable)" in base.text
    assert "profile.md (missing)" in base.text
    assert "workflow.md (unreadable)" in local.text


def test_pack_refuses_linked_source(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".legion").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "notes.md").write_text("Linked notes contents", encoding="utf-8")
    configuration = home / ".legion/configuration"
    if sys.platform == "win32":
        _winapi.CreateJunction(str(outside), str(configuration))
    else:
        configuration.symlink_to(outside, target_is_directory=True)
    try:
        pack = build_base_pack(home, "example", tool="codex", guardian_store=GuardianStore(home))
        assert "notes.md (unreadable)" in pack.text
        assert "Linked notes contents" not in pack.text
    finally:
        if sys.platform == "win32":
            configuration.rmdir()
        else:
            configuration.unlink()


@pytest.mark.parametrize(
    ("tool", "channel", "required"),
    [
        ("claude", "telegram", ["legion-overseer", "legion-personalisation", "legion-claude", "legion-telegram"]),
        ("codex", None, ["legion-overseer", "legion-personalisation", "legion-codex"]),
        ("copilot", None, ["legion-overseer", "legion-personalisation", "legion-copilot"]),
    ],
)
def test_pack_names_skills_for_this_tool(sources: tuple[Path, Path, Path, Path, Path], tool: str, channel: str | None, required: list[str]) -> None:
    home, *_ = sources
    pack = build_base_pack(home, "example", tool=tool, channel=channel, guardian_store=GuardianStore(home))
    skills = pack.text.split("## Skills\n", 1)[1]
    load_now = skills.splitlines()[1]
    assert re.findall(r"`(legion-[a-z]+)`", load_now) == required
    assert "even if already loaded" in load_now


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_member_pack_is_fixed_text_for_the_tool(tool: str) -> None:
    text = build_member_pack(tool)

    assert text.startswith("Legion context.")
    assert "member never starts agents or messages the owner" in text
    assert f"Load now: `legion-member`, `legion-{tool}`." in text
    assert all(heading not in text for heading in ("## Overrides", "## Owner notes", "## For every agent", "## Repository rules", "## State", "## Guardian profile"))
    assert "legion-knowledge" not in text
    assert text == build_member_pack(tool)


def test_member_pack_refuses_an_unknown_tool() -> None:
    with pytest.raises(ValueError, match="valid tool"):
        build_member_pack("other")


def test_pack_size_counts_utf8_bytes_and_warns_without_trimming(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    home, _, notes, _, profile = sources
    for path in (notes, profile):
        path.write_text("abc", encoding="utf-8")

    def render() -> ContextPack:
        return build_base_pack(home, "example", tool="codex", guardian_store=GuardianStore(home))

    baseline = render()
    extra = 48 * 1024 - len(baseline.text.encode("utf-8"))
    payload = "abc" + "é" * (extra // 2) + "a" * (extra % 2)
    notes.write_text(payload, encoding="utf-8")
    exact = render()
    assert len(exact.text.encode("utf-8")) == 48 * 1024
    assert exact.size_warning is None

    notes.write_text(payload + "é", encoding="utf-8")
    over = render()
    assert payload + "é" in over.text
    assert over.size_warning is not None
    assert over.text.endswith(over.size_warning + "\n")
    assert "48 KiB (~12k tokens per read)" in over.size_warning
    assert over.size_warning.count("notes.md") == 1
    assert set(re.findall(r"\b[\w-]+\.md\b", over.size_warning)) == {"notes.md", "profile.md"}


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_container_member_pack_names_only_the_two_skill_files(tool: str) -> None:
    text = build_member_pack(tool, contained=True)
    assert text.split("## Skills\n\n")[1] == (f"Read now: `/opt/legion/plugin/skills/legion-member/SKILL.md`, `/opt/legion/plugin/skills/legion-{tool}/SKILL.md`.\n")


def test_line_endings_leave_the_pack_unchanged(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    home, repo, notes, workflow, profile = sources
    texts = []
    for ending in (b"\r\n", b"\n"):
        notes.write_bytes(b"## Overrides\npriority\n## Preferences\npreference\n".replace(b"\n", ending))
        workflow.write_bytes(b"Team rules\n".replace(b"\n", ending))
        profile.write_bytes(b"Profile tone\n".replace(b"\n", ending))
        place = Place(repo, repo)
        texts.append(build_base_pack(home, "example", tool="codex", guardian_store=GuardianStore(home)).text + build_place_pack(home, place, launch_place=place).text)
    assert "priority" in texts[0]
    assert texts[0] == texts[1]


def test_pack_checks_guardian_id_before_path_use(sources: tuple[Path, Path, Path, Path, Path]) -> None:
    home, *_ = sources
    with pytest.raises(ValueError, match="Guardian id"):
        build_base_pack(home, "../example", tool="codex", guardian_store=GuardianStore(home))
