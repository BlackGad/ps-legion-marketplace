import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from threading import Barrier, Event
from typing import Any

import anyio
import pytest
from launch_fakes import seed_guardian
from legion.mcp.server import build
from legion.services.artifacts import _packs
from legion.services.repository._guard import guard
from legion.services.sessions._launch_session import open_chat_launch
from legion.services.sessions._session_store import SessionStore
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent
from strategy_fixtures import ITEM_ONE, item, write_json

PACK_ID = "20260314-174455-ab12"
INDEX = "index.json"
INDEX_NAME = "This name belongs to the artifact itself. Choose another one."
NAME_TAKEN = "The artifact already has a file with this name. Replace that file or choose another name."
NO_FILE = "The artifact has no file with this name."
PLAIN_FILE = "This is not a plain file that Legion can read."
TOO_LARGE = "This file is larger than 100 MiB. Keep it elsewhere and write in the artifact where it is."
GONE = "This project or Guardian is no longer here. Nothing was changed."


@dataclass
class Project:
    home: Path
    repo: Path
    session: str

    @property
    def folder(self) -> Path:
        return self.repo / ".legion/docs"

    def call(self, action: str, *, error: str = "", **arguments: Any) -> Any:
        arguments = {"repo": str(self.repo), "session": self.session, **arguments}
        arguments = {key: value for key, value in arguments.items() if key != "repo" or value is not None}

        async def check() -> Any:
            async with create_connected_server_and_client_session(build(self.home)) as client:
                result = await client.call_tool("artifacts", {"action": action, **arguments})
            if error:
                assert result.isError
                messages = [item.text for item in result.content if isinstance(item, TextContent)]
                assert messages[0].removeprefix("Error executing tool artifacts: ") == error
                return None
            assert not result.isError, result.content
            assert result.structuredContent is not None
            return result.structuredContent.get("result", result.structuredContent)

        return anyio.run(check)

    def create(self) -> str:
        return self.call("create", title="Compare options")["pack"]["id"]

    def index(self, identifier: str) -> dict[str, Any]:
        return json.loads((self.folder / identifier / INDEX).read_text(encoding="utf-8"))


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Project:
    monkeypatch.delenv("LEGION_LAUNCH_ID", raising=False)
    home, repo = tmp_path / "home", tmp_path / "repo"
    home.mkdir()
    (repo / ".legion").mkdir(parents=True)
    if request.node.get_closest_marker("integration") is None:
        monkeypatch.setenv("PATH", str(tmp_path))
    seed_guardian(home, "river", "Review changes.")
    launch = call_id(home, repo, "river")
    return Project(home, repo, launch)


def call_id(home: Path, repo: Path, guardian: str) -> str:
    session = SessionStore(home).create_session(guardian, "codex", "", repo, open_chat=True)
    return open_chat_launch(session, session.conversations[0]).call_id


def test_a_pack_starts_with_its_index_and_takes_files_and_text(project: Project, tmp_path: Path) -> None:
    identifier = project.create()
    assert project.index(identifier) == {"title": "Compare options", "tags": [], "pinned": False}
    source = tmp_path / "Evidence.txt"
    source.write_bytes(b"evidence")
    project.call("add_file", id=identifier, path=str(source))
    copied = project.folder / identifier / source.name
    project.call("replace_file", id=identifier, name=copied.name, path=str(copied))
    project.call("add_file", id=identifier, text="café", name="Notes.md")
    assert (project.folder / identifier / "Notes.md").read_bytes() == "café".encode()
    result = project.call("list", id=identifier, session=None)
    assert result == {
        "folder": str(project.folder),
        "packs": [{"id": identifier, **project.index(identifier), "files": [{"name": "Evidence.txt", "size": 8}, {"name": "Notes.md", "size": 5}]}],
        "tagsInUse": [],
        "problems": [],
        "usedBy": [],
    }


def test_list_one_artifact_names_the_work_that_uses_it(project: Project) -> None:
    identifier = project.create()
    file = project.repo / f".legion/state/backlog/{ITEM_ONE}.json"
    write_json(file, item(ITEM_ONE, "Later work", "open", artifactIds=[identifier], reason="Later.", origin="owner"))
    assert "usedBy" not in project.call("list")
    assert project.call("list", id=identifier)["usedBy"] == [{"kind": "backlog", "id": ITEM_ONE, "title": "Later work"}]
    file.write_text("{", encoding="utf-8")
    assert "usedBy" not in project.call("list", id=identifier)


def test_set_changes_only_the_given_fields_and_clears_empty_ones(project: Project) -> None:
    created = project.call("create", title="Report", description="The evidence", tags=["#Review", "Review", "docs"], pinned=True)
    identifier = created["pack"]["id"]
    assert created["tagsInUse"] == ["docs", "review"]
    project.call("set", id=identifier, title=None, tags=None, pinned=False)
    assert project.index(identifier) == {"title": "Report", "description": "The evidence", "tags": ["review", "docs"], "pinned": False}
    cleared = project.call("set", id=identifier, description="", tags=[])
    assert cleared["tagsInUse"] == []
    assert project.index(identifier) == {"title": "Report", "tags": [], "pinned": False}
    assert project.call("set", id=identifier) == {"pack": cleared["pack"]}
    index = project.folder / identifier / "index.json"
    index.write_bytes(index.read_bytes() + b"\n")
    before = index.read_bytes()
    assert project.call("set", id=identifier, title="Report", pinned=False) == {"pack": cleared["pack"]}
    assert project.call("set", id=identifier, tags=[]) == cleared
    assert index.read_bytes() == before
    project.call("set", id=identifier, title="", error="Give the artifact a title of 1 to 60 characters on one line.")


@pytest.mark.parametrize("description", ["   ", "one\u2028two", "one\x85two", "one\x0btwo"])
def test_a_description_needs_one_nonblank_line(project: Project, description: str) -> None:
    project.call("create", title="Notes", description=description, error="Keep the description on one line, up to 200 characters. Put longer text in a file.")


def test_tags_keep_letters_with_combining_marks(project: Project) -> None:
    pack = project.call("create", title="Notes", tags=["परीक्षण", "İzmir", "Cafe\u0301", "Café"])["pack"]
    assert pack["tags"] == ["परीक्षण", "i\u0307zmir", "café"]


def test_overlapping_changes_all_stay(project: Project) -> None:
    identifier = project.create()
    ready = Barrier(5)

    def change(action: str, **arguments: Any) -> Any:
        ready.wait(5)
        return project.call(action, id=identifier, **arguments)

    with ThreadPoolExecutor(max_workers=4) as workers:
        with guard(project.repo):
            changes = [
                workers.submit(change, "set", pinned=True),
                workers.submit(change, "set", title="Updated"),
                workers.submit(change, "add_file", name="First.txt", text="one"),
                workers.submit(change, "add_file", name="Second.txt", text="two"),
            ]
            ready.wait(5)
        for result in changes:
            result.result(timeout=10)
    assert project.index(identifier) == {"title": "Updated", "tags": [], "pinned": True}
    assert {entry.name for entry in (project.folder / identifier).iterdir()} == {INDEX, "First.txt", "Second.txt"}


def test_an_index_edited_while_a_change_is_prepared_is_kept(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    identifier = project.create()
    index = project.folder / identifier / INDEX
    edited = b'{"title": "Mine"}'
    read = Path.read_bytes

    def edit_first(path: Path) -> bytes:
        if path == index:
            index.write_bytes(edited)
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", edit_first)
    project.call("set", id=identifier, pinned=True, error="Another session is changing files here. Try again.")
    assert index.read_text(encoding="utf-8") == edited.decode()


def test_a_busy_guard_is_named(project: Project) -> None:
    with guard(project.repo):
        project.call("create", title="Report", error="Another session is changing files here. Try again.")
    assert not project.folder.exists()


def test_the_index_is_never_a_file_of_the_pack(project: Project) -> None:
    identifier = project.create()
    folder = project.folder / identifier
    project.call("add_file", id=identifier, name="Notes.txt", text="notes")
    names = ["INDEX.JSON", "index.json."]
    alias = folder / "INDEX~1.JSO"
    if alias.exists() and alias.samefile(folder / INDEX):
        names.append(alias.name)
    for name in names:
        project.call("add_file", id=identifier, name=name, text="", error=INDEX_NAME)
        project.call("rename_file", id=identifier, name="Notes.txt", new_name=name, error=INDEX_NAME)
        project.call("replace_file", id=identifier, name=name, text="", error=NO_FILE)
        project.call("remove_file", id=identifier, name=name, error=NO_FILE)
    assert project.index(identifier)["title"] == "Compare options"


def test_names_that_clash_are_refused(project: Project) -> None:
    identifier = project.create()
    project.call("add_file", id=identifier, name="Café.txt", text="one")
    for twin in ("Café.txt", "CAFÉ.TXT", "Cafe\u0301.txt"):
        project.call("add_file", id=identifier, name=twin, text="two", error=NAME_TAKEN)
    folder = project.folder / identifier
    assert (folder / "Café.txt").read_text(encoding="utf-8") == "one"
    if not (folder / "CAFÉ.TXT").exists():
        (folder / "CAFÉ.TXT").write_text("by hand", encoding="utf-8")
        project.call("rename_file", id=identifier, name="Café.txt", new_name="café.txt", error=NAME_TAKEN)


def test_rename_allows_new_capitals(project: Project) -> None:
    identifier = project.create()
    project.call("add_file", id=identifier, name="notes.txt", text="notes")
    pack = project.call("rename_file", id=identifier, name="notes.txt", new_name="Notes.txt")["pack"]
    assert pack["files"] == [{"name": "Notes.txt", "size": 5}]


def test_rename_leaves_a_taken_name_alone(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    identifier = project.create()
    folder = project.folder / identifier
    source = folder / "Notes.txt"
    target = folder / "Report.txt"
    source.write_text("notes", encoding="utf-8")
    target.write_text("keep this", encoding="utf-8")
    project.call("rename_file", id=identifier, name=source.name, new_name=target.name, error=NAME_TAKEN)
    assert target.read_text(encoding="utf-8") == "keep this"
    assert source.read_text(encoding="utf-8") == "notes"

    target.unlink()

    def rename_while_an_editor_saves(path: Path, destination: Path) -> Path:
        assert path == source
        destination.write_text("keep this too", encoding="utf-8")
        raise FileExistsError

    monkeypatch.setattr(Path, "rename", rename_while_an_editor_saves)
    project.call("rename_file", id=identifier, name=source.name, new_name=target.name, error=NAME_TAKEN)
    assert target.read_text(encoding="utf-8") == "keep this too"
    assert source.is_file()


def test_an_add_keeps_a_file_saved_during_the_copy(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    identifier = project.create()
    folder = project.folder / identifier
    target = folder / "Report.txt"
    original = _packs._files.write_stream

    def add_during_write(path: Path, write: Any, **options: Any) -> None:
        def write_both(stream: Any) -> None:
            write(stream)
            target.write_text("by hand", encoding="utf-8")

        original(path, write_both, **options)

    monkeypatch.setattr(_packs._files, "write_stream", add_during_write)
    project.call("add_file", id=identifier, name=target.name, text="from a pack", error=NAME_TAKEN)
    assert target.read_text(encoding="utf-8") == "by hand"
    assert {entry.name for entry in folder.iterdir()} == {INDEX, target.name}


def test_a_failed_replacement_keeps_the_old_file(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    identifier = project.create()
    project.call("add_file", id=identifier, name="Notes.txt", text="old")
    original = _packs._files.write_stream

    def interrupted(path: Path, write: Any, **options: Any) -> None:
        def fail(stream: Any) -> None:
            write(stream)
            raise PermissionError("interrupted")

        original(path, fail, **options)

    monkeypatch.setattr(_packs._files, "write_stream", interrupted)
    project.call("replace_file", id=identifier, name="Notes.txt", text="new", error="Notes.txt is open in another program. Close it and try again.")
    assert (project.folder / identifier / "Notes.txt").read_bytes() == b"old"
    assert {entry.name for entry in (project.folder / identifier).iterdir()} == {INDEX, "Notes.txt"}


def test_a_file_dropped_in_by_hand_is_listed(project: Project) -> None:
    identifier = project.create()
    folder = project.folder / identifier
    for name in ("Later.txt", ".hidden", ".Notes.md.ab12_cd3.tmp"):
        (folder / name).write_bytes(b"abc")
    assert project.call("list")["packs"][0]["files"] == [{"name": ".hidden", "size": 3}, {"name": "Later.txt", "size": 3}]


@pytest.mark.parametrize("folder", ["", "drawings"])
def test_an_unfinished_file_is_named(project: Project, folder: str) -> None:
    identifier = project.create()
    project.call("add_file", id=identifier, text="notes", name="drawings/notes.txt")
    (project.folder / identifier / folder / ".notes.abcdefgh.tmp").touch()
    result = project.call("list")
    assert names(result["packs"][0]) == ["drawings/notes.txt"]
    assert result["problems"] == [{"id": identifier, "message": 'Artifact "Compare options" holds an unfinished file.'}]


def test_list_reads_again_before_reporting_a_problem(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = project.folder / project.create()
    file = folder / "Notes.txt"
    file.touch()
    original = Path.lstat
    vanished = False

    def read_during_replacement(path: Path) -> os.stat_result:
        nonlocal vanished
        if path == file and not vanished:
            vanished = True
            raise FileNotFoundError
        return original(path)

    monkeypatch.setattr(Path, "lstat", read_during_replacement)
    monkeypatch.setattr(_packs, "sleep", lambda _: None, raising=False)
    listing = project.call("list")
    assert vanished
    assert listing["problems"] == []
    assert listing["packs"][0]["files"] == [{"name": file.name, "size": 0}]


def make_link(destination: Path, source: Path) -> None:
    try:
        destination.symlink_to(source, target_is_directory=source.is_dir())
    except OSError:
        pytest.skip("This system does not allow creating a symbolic link.")


@pytest.mark.parametrize("entry", ["link", "drawings/link", "a/b/c/d"])
def test_delete_refuses_a_link_or_a_too_deep_folder_and_deletes_nothing(project: Project, entry: str) -> None:
    identifier = project.create()
    folder = project.folder / identifier
    project.call("add_file", id=identifier, text="notes", name="drawings/Notes.txt")
    if entry == "a/b/c/d":
        (folder / entry).mkdir(parents=True)
    else:
        make_link(folder / entry, folder / "drawings/Notes.txt")
    before = set(folder.rglob("*"))
    project.call("delete", id=identifier, error="This artifact holds a link, or folders more than three deep. Legion deletes only what it can show. Look inside first.")
    assert set(folder.rglob("*")) == before


def names(pack: dict[str, Any]) -> list[str]:
    return [file["name"] for file in pack["files"]]


def test_a_name_may_be_a_path_and_folders_exist_through_their_files(project: Project) -> None:
    identifier = project.create()
    folder = project.folder / identifier
    project.call("add_file", id=identifier, text="menu", name="drawings/phone/menu.html")
    project.call("add_file", id=identifier, text="notes", name="notes.md")
    # index.json is reserved at the top only.
    pack = project.call("add_file", id=identifier, text="data", name="a/b/c/index.json")["pack"]
    assert names(pack) == ["a/b/c/index.json", "drawings/phone/menu.html", "notes.md"]
    project.call("replace_file", id=identifier, name="drawings/phone/menu.html", text="new menu")
    assert _packs.project_packs(project.repo).read(identifier, "drawings/phone/menu.html") == (b"new menu", None)
    pack = project.call("rename_file", id=identifier, name="drawings/phone/menu.html", new_name="old/menu.html")["pack"]
    assert names(pack) == ["a/b/c/index.json", "notes.md", "old/menu.html"]
    assert not (folder / "drawings").exists()
    project.call("remove_file", id=identifier, name="a/b/c/index.json")
    assert not (folder / "a").exists()
    project.call("add_file", id=identifier, text="kept", name="old/more/kept.txt")
    assert project.call("delete", id=identifier) == {"deleted": identifier}
    assert not folder.exists()


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("a/b/c/d/file.txt", "A file can be at most three folders deep."),
        ("Drawings/new.txt", NAME_TAKEN),
        ("drawings/MENU.txt", NAME_TAKEN),
        ("drawings", NAME_TAKEN),
        ("drawings/menu.txt/new.txt", NAME_TAKEN),
        ("index.json/new.txt", INDEX_NAME),
        ("drawings//new.txt", ""),
        ("drawings/../new.txt", ""),
        ("/new.txt", ""),
        ("drawings\\new.txt", ""),
        ("a\u202etxt.exe", ""),
        ("new\u200b.txt", ""),
        ("new\u2028.txt", ""),
        ("drawings\u200b/new.txt", ""),
    ],
)
def test_a_path_that_cannot_be_used_is_refused_and_makes_nothing(project: Project, name: str, error: str) -> None:
    identifier = project.create()
    project.call("add_file", id=identifier, text="menu", name="drawings/menu.txt")
    project.call("add_file", id=identifier, text="other", name="other.txt")
    before = set(project.folder.rglob("*"))
    error = error or _packs._BAD_NAME
    project.call("add_file", id=identifier, text="x", name=name, error=error)
    project.call("rename_file", id=identifier, name="other.txt", new_name=name, error=error)
    assert set(project.folder.rglob("*")) == before


def test_a_failed_add_or_rename_leaves_no_empty_folder(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    identifier = project.create()
    folder = project.folder / identifier
    project.call("add_file", id=identifier, text="old", name="old.txt")

    def fail(*_arguments: object, **_options: object) -> None:
        raise PermissionError

    with monkeypatch.context() as patched:
        patched.setattr(os, "fsync", fail)
        with pytest.raises(ValueError):
            _packs.project_packs(project.repo).put_file(identifier, "new/deep/file.txt", path=None, text="x", home=project.home, guardian="river", adding=True)
    with monkeypatch.context() as patched:
        patched.setattr(Path, "rename", fail)
        with pytest.raises(ValueError):
            _packs.project_packs(project.repo).rename_file(identifier, "old.txt", "new/deep/file.txt")
    assert {path.name for path in folder.iterdir()} == {INDEX, "old.txt"}


@pytest.mark.parametrize("odd", ["empty", "a/b/c/deeper"])
def test_an_empty_or_too_deep_folder_is_named_and_the_files_still_show(project: Project, odd: str) -> None:
    identifier = project.create()
    folder = project.folder / identifier
    project.call("add_file", id=identifier, text="notes", name="a/b/c/notes.txt")
    (folder / odd).mkdir(parents=True)
    if odd != "empty":
        (folder / odd / "hidden.txt").write_bytes(b"hidden")
    result = project.call("list")
    assert names(result["packs"][0]) == ["a/b/c/notes.txt"]
    assert result["problems"] == [{"id": identifier, "message": 'Artifact "Compare options" holds a folder that is empty or more than three deep.'}]
    assert _packs.project_packs(project.repo).read(identifier, "a/b/c/notes.txt") == (b"notes", None)
    project.call("add_file", id=identifier, text="more", name="more.txt")
    if odd == "empty":
        project.call("delete", id=identifier)
        assert not folder.exists()


def test_a_link_in_a_folder_is_refused_like_one_at_the_top(project: Project, tmp_path: Path) -> None:
    identifier = project.create()
    project.call("add_file", id=identifier, text="notes", name="drawings/notes.txt")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(b"secret")
    make_link(project.folder / identifier / "drawings/linked", outside)
    message = f"Artifact {identifier} holds something that is not a plain file with a readable name."
    assert project.call("list")["problems"] == [{"id": identifier, "message": message.replace(identifier, '"Compare options"')}]
    project.call("add_file", id=identifier, text="x", name="drawings/linked/new.txt", error=message)
    assert _packs.project_packs(project.repo).read(identifier, "drawings/notes.txt") == (None, _packs.READ_FAILED)
    assert list(outside.iterdir()) == [outside / "secret.txt"]


@pytest.mark.parametrize("index_remains", [True, False])
def test_an_interrupted_delete_can_be_repeated(project: Project, index_remains: bool) -> None:
    identifier = project.create()
    folder = project.folder / identifier
    if not index_remains:
        (folder / INDEX).unlink()
    (folder / ".Notes.md.ab12_cd3.tmp").touch()
    assert project.call("delete", id=identifier) == {"deleted": identifier}
    assert not folder.exists()


def test_delete_leaves_a_file_added_after_the_listing(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    identifier = project.create()
    folder = project.folder / identifier
    original = _packs.delete_entry

    def add_before_clearing(root: Path, path: Path, *, plain: bool = False) -> None:
        (folder / "Later.txt").write_text("keep this", encoding="utf-8")
        original(root, path, plain=plain)

    monkeypatch.setattr(_packs, "delete_entry", add_before_clearing)
    with pytest.raises(ValueError, match=r"^Another session is changing files here\. Try again\.$"):
        _packs.project_packs(project.repo).delete(identifier)
    assert (folder / "Later.txt").read_text(encoding="utf-8") == "keep this"
    listed = project.call("list")
    assert listed["problems"] == []
    assert [file["name"] for file in listed["packs"][0]["files"]] == ["Later.txt"]
    monkeypatch.setattr(_packs, "delete_entry", original)
    assert project.call("delete", id=identifier) == {"deleted": identifier}
    assert not folder.exists()


@pytest.mark.usefixtures("no_file_retry_delay")
def test_delete_names_a_folder_in_use(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    identifier = project.create()
    folder = project.folder / identifier
    original = Path.rmdir

    def busy(path: Path) -> None:
        if path == folder:
            raise PermissionError
        original(path)

    monkeypatch.setattr(Path, "rmdir", busy)
    project.call("delete", id=identifier, error=f"{identifier} is open in another program. Close it and try again.")
    assert list(folder.iterdir()) == []


def test_empty_packs_are_ignored_in_the_count(project: Project) -> None:
    good = project.create()
    (project.folder / PACK_ID).mkdir()
    seed_file(project.folder / "20260314-174456-ab12" / ".Notes.md.ab12_cd3.tmp", "")
    assert _packs.project_packs(project.repo).ids() == {good}


@pytest.mark.parametrize("damage", ["json", "unknown", "large", "link", "missing"])
def test_a_damaged_index_is_named_and_the_others_still_show(project: Project, damage: str) -> None:
    good, bad = project.create(), project.create()
    index = project.folder / bad / INDEX
    if damage in {"link", "missing"}:
        index.unlink()
        (index.parent / "Notes.txt").touch()
        if damage == "link":
            make_link(index, project.folder / good / INDEX)
    else:
        source = {"json": "{", "unknown": '{"title":"Report","files":[]}', "large": '{"title":"Report"}' + " " * (16 * 1024)}
        index.write_text(source[damage], encoding="utf-8")
    listing = project.call("list")
    assert [pack["id"] for pack in listing["packs"]] == [good]
    assert listing["problems"] == [{"id": bad, "message": f"The index of artifact {bad} is damaged."}]
    project.call("set", id=bad, pinned=True, error=f"The index of artifact {bad} is damaged. Look at the file before you change this artifact.")


def test_plans_and_other_folders_are_not_packs(project: Project) -> None:
    for name in ("plans", "other", "20260230-000000-0000", PACK_ID):
        (project.folder / name).mkdir(parents=True)
    (project.folder / "plans" / PACK_ID).mkdir()
    assert project.call("list") == {"folder": str(project.folder), "packs": [], "tagsInUse": [], "problems": []}


@pytest.mark.parametrize("source", ["parent", "link", "hardlink", "network", "stream", "large"])
def test_a_source_must_be_a_plain_local_file(project: Project, tmp_path: Path, source: str) -> None:
    identifier = project.create()
    file = tmp_path / "File.txt"
    file.touch()
    path = str(file)
    if source == "parent":
        path = str(project.home / ".." / file.name)
    elif source == "link":
        make_link(tmp_path / "Link.txt", file)
        path = str(tmp_path / "Link.txt")
    elif source == "hardlink":
        os.link(file, tmp_path / "Twin.txt")
    elif source == "network":
        path = "//example.invalid/shared/File.txt"
    elif source == "stream":
        path += ":stream"
    elif source == "large":
        with file.open("wb") as stream:
            stream.truncate(100 * 1024**2 + 1)
    project.call("add_file", id=identifier, path=path, name="Input.txt", error=TOO_LARGE if source == "large" else PLAIN_FILE)
    assert project.call("list", id=identifier)["packs"][0]["files"] == []


def test_a_source_in_another_guardians_folder_is_refused(project: Project) -> None:
    identifier = project.create()
    other = seed_guardian(project.home, "stone", "Review documents.")
    own = seed_file(project.home / ".legion/guardians/river/Example.txt", "own")
    temp = seed_file(project.home / ".legion/temp/Example.txt", "temp")
    refusal = "This file is in Legion's own folder. Only files from your own Guardian folder or from temp can be added."
    project.call("add_file", id=identifier, path=str(other), error=refusal)
    project.call("add_file", id=identifier, path=str(own))
    project.call("replace_file", id=identifier, name=own.name, path=str(other), error=refusal)
    project.call("replace_file", id=identifier, name=own.name, path=str(temp))
    assert (project.folder / identifier / own.name).read_text(encoding="utf-8") == "temp"
    project.call("remove_file", id=identifier, name=own.name)
    assert not (project.folder / identifier / own.name).exists()


def seed_file(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.integration
def test_a_linked_worktree_writes_to_the_main_checkout(project: Project, tmp_path: Path) -> None:
    git = shutil.which("git")
    assert git is not None
    worktree = tmp_path / "linked"
    subprocess.run([git, "init", "-q", str(project.repo)], check=True)
    subprocess.run([git, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "base"], cwd=project.repo, check=True)
    subprocess.run([git, "worktree", "add", "-q", "--detach", str(worktree)], cwd=project.repo, check=True)
    identifier = project.call("create", repo=str(worktree), title="Notes")["pack"]["id"]
    assert project.index(identifier)["title"] == "Notes"
    assert not (worktree / ".legion").exists()


def test_a_guardian_keeps_packs_outside_any_project(project: Project) -> None:
    project.call("list", scope="guardian", error="A Guardian's own artifacts belong to no project. Leave out repo, or use scope repo.")
    arguments = {"scope": "guardian", "repo": None}
    identifier = project.call("create", title="Notes", **arguments)["pack"]["id"]
    listed = project.call("list", **arguments)
    assert listed["folder"] == str(project.home / ".legion/guardians/river/docs")
    assert listed["packs"][0]["id"] == identifier
    assert not project.folder.exists()


def test_a_guardian_reaches_only_its_own_packs(project: Project) -> None:
    arguments = {"scope": "guardian", "repo": None}
    identifier = project.call("create", title="Notes", **arguments)["pack"]["id"]
    seed_guardian(project.home, "stone", "Review reports.")
    other = call_id(project.home, project.repo, "stone")
    assert project.call("list", session=other, **arguments)["packs"] == []
    project.call("delete", id=identifier, session=other, error="No artifact has this ID. List the artifacts first.", **arguments)
    assert project.call("list", **arguments)["packs"][0]["id"] == identifier


@pytest.mark.parametrize("scope", ["repo", "guardian"])
def test_a_change_never_brings_back_a_released_project_or_deleted_guardian(project: Project, scope: str, monkeypatch: pytest.MonkeyPatch) -> None:
    boundary = project.home if scope == "guardian" else project.repo
    anchor = boundary / ".legion"
    if scope == "guardian":
        anchor = anchor / "guardians/river"
    elif not (boundary / ".git").exists():
        (boundary / ".git").mkdir()
    entered = Event()
    actual_guard = _packs.guard

    def waiting(repo: Path) -> Any:
        entered.set()
        return actual_guard(repo)

    monkeypatch.setattr(_packs, "guard", waiting)
    arguments = {"repo": None} if scope == "guardian" else {}
    with ThreadPoolExecutor(max_workers=1) as worker:
        with guard(boundary):
            result = worker.submit(project.call, "create", scope=scope, title="Report", error=GONE, **arguments)
            assert entered.wait(5)
            shutil.rmtree(anchor)
        result.result(timeout=10)
    assert not anchor.exists()


def test_a_long_list_comes_in_pages_for_the_same_session_only(project: Project) -> None:
    for number in range(12):
        seed_file(project.folder / f"20260314-174455-{number:04x}" / INDEX, json.dumps({"title": f"Pack {number}", "description": "x" * 200}))
    first = project.call("list", max_tokens=1)
    assert first["pages"] > 1
    arguments = {"tag": first["tag"], "max_tokens": 1}
    text = first["text"] + "".join(project.call("list", page=page, **arguments)["text"] for page in range(2, first["pages"] + 1))
    assert len(json.loads(text)["packs"]) == 12
    other = call_id(project.home, project.repo, "river")
    project.call("list", page=2, session=other, error="Page snapshot unavailable. Please read again from page 1.", **arguments)
