import io
import tarfile
from pathlib import Path

import pytest

from legion.core import _exchange_archive


def input_archive(*names: str) -> io.BytesIO:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for name in names:
            archive.addfile(tarfile.TarInfo(name))
    output.seek(0)
    return output


@pytest.mark.parametrize("extra", ["input.bundle", "launch.json", "INPUT.PACK", "inbox/private/entry"])
def test_input_archive_refuses_unexpected_names(tmp_path: Path, extra: str) -> None:
    with pytest.raises(ValueError, match="Could not deliver the attachment inbox"):
        _exchange_archive.unpack_input(tmp_path, input_archive("brief.md", "input.pack", extra))


@pytest.mark.parametrize("missing", ["brief.md", "input.pack", "launch.json"])
def test_remote_input_archive_requires_all_inputs(tmp_path: Path, missing: str) -> None:
    required = ("brief.md", "input.pack", "launch.json")
    with pytest.raises(ValueError, match="Could not deliver the attachment inbox"):
        _exchange_archive.unpack_input(tmp_path, input_archive(*(name for name in required if name != missing)), launch=True)


def test_output_archive_writes_only_requested_regular_files(tmp_path: Path) -> None:
    (tmp_path / "report.md").write_bytes(b"report")
    (tmp_path / "private").write_bytes(b"private")
    output = io.BytesIO()
    _exchange_archive.write_output_archive(tmp_path, output, {"report.md": 6, "result.bundle": 1})
    output.seek(0)
    with tarfile.open(fileobj=output) as archive:
        (entry,) = archive.getmembers()
        assert (entry.name, entry.size) == ("report.md", 6)
        report = archive.extractfile(entry)
        assert report is not None
        assert report.read() == b"report"


@pytest.mark.parametrize("kind", ["directory", "hardlink", "oversize"])
def test_output_archive_refuses_unbounded_files(tmp_path: Path, kind: str) -> None:
    report = tmp_path / "report.md"
    if kind == "directory":
        report.mkdir()
    else:
        report.write_bytes(b"report")
        if kind == "hardlink":
            (tmp_path / "alias").hardlink_to(report)
    with pytest.raises(OSError, match="bounded regular file"):
        _exchange_archive.write_output_archive(tmp_path, io.BytesIO(), {"report.md": 1 if kind == "oversize" else 6})
