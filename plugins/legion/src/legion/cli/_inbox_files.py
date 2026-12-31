from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from legion.console import DangerBox, Section, View
from legion.console._page import Page, confirm_danger
from legion.core._home import owner_path_safe
from legion.core._text import safe_text
from legion.host._post_client import PostClient
from legion.services.post.letters import Part


class InboxFiles:
    def __init__(self, client: PostClient, folder: Path, launch: Callable[[str], int], *, color: bool) -> None:
        self.client = client
        self.folder = folder
        self.launch = launch
        self.color = color

    def open(self, letter_id: str, part: Part) -> str:
        name = " ".join(part.display_name.split())
        if len(name) > 160:
            name = f"{name[:80]}…{name[-80:]}"
        box = DangerBox("Open this file?", {"File": safe_text(name)}, "Opening a file can run a program on this computer.", "open")
        if not confirm_danger(box, color=self.color):
            return ""
        if not owner_path_safe(self.folder, self.client.home):
            raise OSError("Unsafe Inbox folder")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        previous = list(self.folder.glob("attachment-*"))
        suffix = Path(part.display_name).suffix
        ending = suffix.removeprefix(".")
        target = self.folder / f"attachment-{uuid4().hex}{suffix if ending.isascii() and ending.isalnum() else ''}"
        self.client.inbox_save(letter_id, part.part_id, target)
        for path in previous:
            with suppress(FileNotFoundError, PermissionError):
                path.unlink()  # file-ok: a sweep tries once; the next opening sweeps again
        return "The file could not be opened." if self.launch(str(target)) else "Opened the file."

    def save(self, letter_id: str, part: Part) -> str:
        default = Path(part.display_name or "attachment").absolute()
        path = Page(View([Section("Save file")]), color=self.color).read(str(default), prefill=True, prompt="Save to")
        if not path:
            return ""
        target = Path(path).expanduser().absolute()
        if target.exists() or target.is_symlink():
            box = DangerBox("Replace this file?", {"File": safe_text(str(target))}, "This cannot be undone.", "replace")
            if not confirm_danger(box, color=self.color):
                return ""
        self.client.inbox_save(letter_id, part.part_id, target)
        return f"Saved {safe_text(str(target))}"
