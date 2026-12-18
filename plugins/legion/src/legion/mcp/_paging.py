import hashlib
import json
import os
import re
import stat
import time
from collections.abc import Awaitable, Callable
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


async def paged[T](tool: str, produce: Callable[[], Awaitable[T]], *, home: Path, scope: str = "", page: int = 1, tag: str | None = None, max_tokens: int | None = None) -> T | Page:
    # Protected tools must authorize the caller and supply a launch scope before entering.
    tokens = 20_000 if max_tokens is None else max_tokens
    budget = 2 * max(1_000, tokens) if tokens else 0
    if tag is not None:
        pages = _split(_load(_path(home, tool, scope, budget, tag)), budget)
    else:
        if page != 1:
            raise ValueError("tag is required after page 1")
        data = await produce()
        if not budget:
            return data
        rendered = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2)
        pages = _split(rendered, budget)
        if len(pages) == 1:
            return data
        snapshot = rendered.encode()
        tag = hashlib.sha256(snapshot).hexdigest()
        _save(_path(home, tool, scope, budget, tag), snapshot)
    if page > len(pages):
        raise ValueError("page is out of range")
    next_page = f"Call {tool} with page {page + 1}, tag {tag} and max_tokens {tokens}. Repeat the other arguments." if page < len(pages) else ""
    return Page(text=pages[page - 1], page=page, pages=len(pages), tag=tag, next=next_page)


def _split(rendered: str, budget: int) -> list[str]:
    pages: list[str] = []
    start = end = 0
    for line in rendered.splitlines(keepends=True):
        if end > start and end - start + len(line) > budget:
            pages.append(rendered[start:end])
            start = end
        end += len(line)
    pages.append(rendered[start:])
    return pages


def _path(home: Path, tool: str, scope: str, budget: int, tag: str) -> Path:
    if not re.fullmatch(_DIGEST, tag):
        raise ValueError(_RESTART)
    home = resolve_directory(home)
    operation = hashlib.sha256(f"{tool}\0{scope}\0{budget}".encode()).hexdigest()
    path = home / ".legion/temp/pages" / f"{operation}-{tag}"
    if not owner_path_safe(path, home):
        raise ValueError("unsafe page snapshot path")
    return path


def _load(path: Path) -> str:
    with suppress(FileNotFoundError):
        info = path.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_mtime > time.time() - _LIFETIME:
            return path.read_bytes().decode()
    raise ValueError(_RESTART)


def _save(path: Path, data: bytes) -> None:
    if path.is_file():
        os.utime(path)
    else:
        atomic_write_bytes(path, data, keep_mode=False)
    cutoff = time.time() - _LIFETIME
    for entry in path.parent.iterdir():
        if re.fullmatch(rf"{_DIGEST}-{_DIGEST}", entry.name):
            with suppress(OSError):
                info = entry.lstat()
                if stat.S_ISREG(info.st_mode) and info.st_mtime <= cutoff:
                    entry.unlink()
