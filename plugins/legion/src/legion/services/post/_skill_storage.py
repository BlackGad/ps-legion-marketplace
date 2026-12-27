import json
import shutil
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from legion.core._home import owner_path_safe
from legion.core._service_contract import SERVICE_FOLDER
from legion.services.post._channel_errors import KeyRefusedError
from legion.services.post._channel_save import ChannelSave
from legion.services.post._error import PostError
from legion.services.post._safe import Safe
from legion.services.post._topic_data import Binding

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
        if binding.reference is None:
            return True
        try:
            self.safe.delete(binding.reference)
            return True
        except Exception:
            return False

    def read(self, reference: str | None) -> dict[str, str]:
        if reference is None:
            return {}
        saved = self.safe.read(reference)
        if not saved:
            raise KeyRefusedError
        try:
            values = json.loads(saved)
        except ValueError:
            raise KeyRefusedError from None
        if not isinstance(values, dict) or any(not isinstance(value, str) or not value for value in values.values()):
            raise KeyRefusedError
        return values

    def save(self, binding: Binding, secrets: Mapping[str, str], commit: Callable[[], ChannelSave]) -> ChannelSave:
        if binding.reference is not None:
            self.safe.save(binding.reference, json.dumps(dict(secrets)))
        try:
            saved = commit()
        except Exception:
            if not self.delete_key(binding):
                raise PostError(CLEANUP_WARNING) from None
            raise
        if saved.previous is not None and not self.delete_key(saved.previous):
            return replace(saved, warning=CLEANUP_WARNING)
        return saved
