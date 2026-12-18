import hashlib
import re
import stat
import time
from contextlib import suppress
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, Field

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe, resolve_directory

PageNumber = Annotated[int, Field(ge=1)]
PageBudget = Annotated[int | None, Field(ge=0)]
_DIGEST = r"[0-9a-f]{64}"
_RESTART = "Page snapshot unavailable. Please read again from page 1."
_LIFETIME = 600


class Page(BaseModel):
    text: str
    page: int
    pages: int
    tag: str
    next: str


def page_answer(tool: str, rendered: str | None, *, home: Path, page: int, tag: str | None, max_tokens: int | None, scope: str = "") -> Page | None:
    # Continuations supply no fresh rendering. Protected tools must authorize their caller before passing a launch scope.
    tokens = 20_000 if max_tokens is None else max_tokens
    budget = 2 * max(1_000, tokens)
    if tag is not None:
        rendered = _snapshot(home, tool, scope, tag).decode("utf-8")
        if max_tokens == 0:
            raise ValueError("Repeat the max_tokens used on page 1")
    else:
        if page != 1:
            raise ValueError("tag is required after page 1")
        assert rendered is not None
        if max_tokens == 0 or len(rendered) <= budget:
            return None

    pages: list[str] = []
    lines: list[str] = []
    size = 0
    for line in rendered.splitlines(keepends=True):
        if lines and size + len(line) > budget:
            pages.append("".join(lines))
            lines = []
            size = 0
        lines.append(line)
        size += len(line)
    if lines:
        pages.append("".join(lines))

    if page > len(pages):
        raise ValueError("page is out of range")
    if len(pages) == 1:
        if tag is not None:
            raise ValueError("Repeat the max_tokens used on page 1")
        return None
    if tag is None:
        data = rendered.encode("utf-8")
        tag = hashlib.sha256(data).hexdigest()
        _snapshot(home, tool, scope, tag, data)
    next_page = f"Call {tool} with page {page + 1}, tag {tag} and max_tokens {tokens}. Repeat the other arguments." if page < len(pages) else ""
    return Page(text=pages[page - 1], page=page, pages=len(pages), tag=tag, next=next_page)


def _snapshot(home: Path, tool: str, scope: str, tag: str, data: bytes | None = None) -> bytes:
    if not re.fullmatch(_DIGEST, tag):
        raise ValueError(_RESTART)
    home = resolve_directory(home)
    folder = home / ".legion/temp/pages"
    operation = hashlib.sha256(f"{tool}\0{scope}".encode()).hexdigest()
    path = folder / f"{operation}-{tag}"
    if not owner_path_safe(path, home):
        raise ValueError("unsafe page snapshot path")
    cutoff = time.time() - _LIFETIME
    if data is None:
        with suppress(FileNotFoundError):
            info = path.stat()
            if stat.S_ISREG(info.st_mode) and info.st_mtime > cutoff:
                saved = path.read_bytes()
                if hashlib.sha256(saved).hexdigest() == tag:
                    return saved
        raise ValueError(_RESTART)

    folder.mkdir(parents=True, exist_ok=True)
    for entry in folder.iterdir():
        if re.fullmatch(rf"{_DIGEST}-{_DIGEST}", entry.name) and owner_path_safe(entry, home):
            with suppress(OSError):
                info = entry.stat()
                if stat.S_ISREG(info.st_mode) and info.st_mtime <= cutoff:
                    entry.unlink()
    if not path.is_file() or path.read_bytes() != data:
        atomic_write_bytes(path, data, keep_mode=False)
    return data
