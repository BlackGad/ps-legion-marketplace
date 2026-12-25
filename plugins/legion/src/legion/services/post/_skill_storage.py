import logging
import shutil
from contextlib import suppress
from pathlib import Path

from legion.core._home import owner_path_safe
from legion.core._service_contract import SERVICE_FOLDER
from legion.services.post._error import PostError
from legion.services.post._safe import Safe
from legion.services.post._topic_catalog import TopicCatalog
from legion.services.post._topic_data import Binding, Channel

CLEANUP_WARNING = "The key may still be in the safe, so stop it at the provider."


class SkillStorage:
    def __init__(self, home: Path, safe: Safe) -> None:
        self.safe = safe
        self.root = home / SERVICE_FOLDER / "post" / "channels"

    def folder(self, channel: str) -> Path:
        folder = self.root / channel
        if not owner_path_safe(folder, self.root.parent):
            raise OSError
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        return folder

    def clean_folders(self, kept: set[str]) -> None:
        with suppress(OSError):
            if self.root.is_dir() and owner_path_safe(self.root, self.root.parent):
                for folder in self.root.iterdir():
                    if folder.name not in kept and folder.is_dir():
                        self.remove_folder(folder.name)

    def remove_folder(self, channel: str) -> bool:
        folder = self.root / channel
        try:
            if not owner_path_safe(folder, self.root.parent):
                return False
            if folder.exists():
                shutil.rmtree(folder)
            return True
        except Exception:
            return False

    def delete_key(self, binding: Binding) -> bool:
        try:
            self.safe.delete(binding.reference)
            return True
        except Exception:
            return False

    def save(self, catalog: TopicCatalog, channel: Channel, key: str, replace_key: bool) -> None:
        binding = channel.binding
        assert binding
        self.safe.save(binding.reference, key)
        try:
            previous = catalog.connect(channel, replace_key=replace_key)
        except Exception:
            if not self.delete_key(binding):
                raise PostError(CLEANUP_WARNING) from None
            raise
        if previous and not self.delete_key(previous):
            logging.getLogger("legion.post").warning("Could not remove the previous key from the safe")
