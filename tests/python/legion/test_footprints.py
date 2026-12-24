import json
import os
import sys
from pathlib import Path

import pytest

from legion.services.repository import _footprints

if sys.platform == "win32":
    import _winapi


def test_add_records_home_relative_path_and_merges_owners(tmp_path: Path) -> None:
    target = tmp_path / ".legion" / "bin" / "tool"
    _footprints.add(tmp_path, "file", target, "first")
    _footprints.add(tmp_path, "file", target, "second")
    data = json.loads(_footprints.footprint_index(tmp_path).read_text(encoding="utf-8"))
    assert data == {"schemaVersion": 1, "entries": [{"kind": "file", "path": "~/.legion/bin/tool", "key": "", "value": "", "owners": ["first", "second"]}]}


def test_an_index_of_the_previous_release_loses_only_the_retired_kinds(tmp_path: Path) -> None:
    entries = [
        {"kind": "app", "path": "~/.legion/app", "key": "", "value": "", "owners": ["claude:/x"]},
        {"kind": "edit", "path": "/x/settings.json", "key": "permissions.allow", "value": "rule", "owners": ["claude:/x"]},
        {"kind": "link", "path": "~/.legion/link", "key": "", "value": "/y", "owners": ["account:a"]},
        {"kind": "app-version", "path": "~/.legion/app/1.0.0", "key": "", "value": "", "owners": ["legion"]},
        {"kind": "path-entry", "path": "user PATH", "key": "", "value": "C:/bin", "owners": ["legion"]},
    ]
    index = _footprints.footprint_index(tmp_path)
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps({"schemaVersion": 1, "entries": entries}), encoding="utf-8")
    assert [entry.kind for entry in _footprints.read(tmp_path).entries] == ["path-entry"]


def test_linked_index_parent_refuses_before_write(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / ".legion"
    if sys.platform == "win32":
        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(_footprints.FootprintError, match="Footprint index contains a link"):
        _footprints.add(tmp_path, "file", link / "bin" / "tool", "account:a")
    assert list(outside.iterdir()) == []


def test_adding_an_owner_keeps_unfamiliar_owners_verbatim(tmp_path: Path) -> None:
    folder = tmp_path / ".legion" / "shared"
    folder.mkdir(parents=True)
    old_owners = [f"claude:{tmp_path / 'Mixed Case'}{os.sep}", "unknown:owner"]
    index = _footprints.footprint_index(tmp_path)
    index.write_text(json.dumps({"schemaVersion": 1, "entries": [{"kind": "folder", "path": "~/.legion/shared", "owners": old_owners}]}), encoding="utf-8")

    _footprints.add(tmp_path, "folder", folder, "account:a")
    _footprints.add(tmp_path, "folder", folder, "account:a")
    assert _footprints.read(tmp_path).entries[0].owners == [*old_owners, "account:a"]
