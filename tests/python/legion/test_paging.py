import hashlib
import os
import time
from pathlib import Path

import pytest

from legion.mcp._paging import Page, page_answer


@pytest.mark.parametrize(
    ("lines", "budget", "lengths"),
    [
        (["é" * 999 + "\r\n", "x" * 999 + "\n", "🦊"], 1, [1001, 1001]),
        (["é" * 1998 + "\r\n"], 1_000, []),
        (["short\n", "🦊" * 2_001 + "\n", "end"], 1_000, [6, 2002, 3]),
        (["🦊" * 40_001], 0, []),
        (["🦊" * 20_001 + "\n"] * 2, 25_000, []),
        ([], None, []),
    ],
)
def test_budget_preserves_rendered_lines(tmp_path: Path, lines: list[str], budget: int | None, lengths: list[int]) -> None:
    rendered = "".join(lines)
    started = time.perf_counter()
    first = page_answer("context", rendered, home=tmp_path, page=1, tag=None, max_tokens=budget)
    elapsed = time.perf_counter() - started
    store = tmp_path / ".legion/temp/pages"
    if not lengths:
        assert first is None
        assert not store.exists()
        return
    assert first is not None
    assert first.tag == hashlib.sha256(rendered.encode("utf-8")).hexdigest()
    pages = [first]
    for number in range(2, first.pages + 1):
        part = page_answer("context", None, home=tmp_path, page=number, tag=first.tag, max_tokens=budget)
        assert part is not None
        assert part.page == number
        pages.append(part)
    assert [len(page.text) for page in pages] == lengths
    assert "".join(page.text for page in pages) == rendered
    (saved,) = (path for path in store.rglob("*") if path.is_file())
    assert saved.read_bytes() == rendered.encode("utf-8")
    print(f"Unicode lines fixture: {saved.stat().st_size} bytes written in {elapsed * 1_000:.2f} ms including split and save")


def test_snapshot_lookup_and_expiry(tmp_path: Path) -> None:
    def page(rendered: str | None = None, number: int = 1, tag: str | None = None, tool: str = "goals", scope: str = "fixture") -> Page | None:
        return page_answer(tool, rendered, home=tmp_path, page=number, tag=tag, max_tokens=1, scope=scope)

    rendered = "a" * 1_999 + "\nsecond"
    first = page(rendered)
    assert first is not None
    assert page(number=1, tag=first.tag) == first
    for tag, tool in ((first.tag, "backlog"), ("0" * 64, "goals"), ("../pages", "goals")):
        with pytest.raises(ValueError, match="read again from page 1"):
            page(number=2, tag=tag, tool=tool)
    with pytest.raises(ValueError, match="read again from page 1"):
        page(number=2, tag=first.tag, scope="other fixture")
    with pytest.raises(ValueError, match="tag is required"):
        page(number=2)
    with pytest.raises(ValueError, match="out of range"):
        page(number=3, tag=first.tag)
    (saved,) = (path for path in (tmp_path / ".legion/temp/pages").rglob("*") if path.is_file())
    aged = time.time() - 601
    os.utime(saved, (aged, aged))
    with pytest.raises(ValueError, match="read again from page 1"):
        page(number=2, tag=first.tag)
    renewed = page(rendered.replace("second", "changed"))
    assert renewed is not None
    assert renewed.tag != first.tag
    assert not saved.exists()
    second = page(number=2, tag=renewed.tag)
    assert second is not None
    assert second.text == "changed"
