import os
from collections.abc import Collection
from pathlib import Path

from pydantic import BaseModel, ConfigDict, TypeAdapter

from legion.core import _files
from legion.core._home import owner_path_safe
from legion.host._program_data import SkillMessage
from legion.services.post.channels import (
    Channel,
    ChannelMailbox,
    OutsideMessage,
    OutsideReceipt,
    SkillSource,
    hide_secrets,
)
from legion.services.post.letters import BLOCK_BYTES, METADATA_LIMIT, PostError


class FilePath(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    id: str
    path: Path


FILE_PATHS = TypeAdapter(list[FilePath])


class SkillInbox:
    def __init__(self, mailbox: ChannelMailbox, channel: Channel, folder: Path) -> None:
        self.mailbox = mailbox
        self.channel = channel
        self.downloads = folder / "downloads"

    def bring(self, data: object, paths: object, secrets: Collection[str]) -> OutsideReceipt:
        binding = self.channel.binding
        assert binding
        source = SkillSource(self.channel.id, binding.revision)
        raw = data if isinstance(data, dict) else {}
        writer, place = raw.get("writer"), raw.get("place")
        try:
            if writer != self.channel.writer or place != self.channel.place:
                return self.mailbox.drop_stranger(source, writer, place)
            incoming = SkillMessage.model_validate(data)
            message = OutsideMessage.model_validate(incoming.model_dump(exclude={"manifest"}, exclude_unset=True))
            values = [message.id, message.writer, message.place, message.topic, message.sender, message.answers, message.edits, message.menu]
            parts = incoming.manifest.parts
            values.extend(value for part in parts for value in (part.part_id, part.display_name, part.type))
            if any(value and any(secret in value for secret in secrets) for value in values):
                raise PostError("Invalid message details")
            if any(value and len(value) > 256 for value in [message.topic, message.sender, message.answers, *(part.type for part in parts)]):
                raise PostError("Invalid message details")
            if len(incoming.manifest.text) >= METADATA_LIMIT or len(incoming.model_dump_json().encode()) > METADATA_LIMIT:
                raise PostError("Post metadata exceeds 64 MiB")
            manifest = incoming.manifest.model_copy(
                update={
                    "text": hide_secrets(incoming.manifest.text, secrets),
                    "parts": [part.model_copy(update={"display_name": part.display_name[:256]}) for part in parts],
                }
            )
            with self.mailbox.bring(source, message, manifest) as submission:
                if submission.receipt is None:
                    files = FILE_PATHS.validate_python(paths)
                    if len(files) != len(parts) or {item.id for item in files} != {part.part_id for part in parts}:
                        raise PostError("The letter must name one path for each file")
                    for item in files:
                        if (
                            not item.path.is_absolute()
                            or not item.path.is_relative_to(self.downloads)
                            or (os.name == "nt" and any(":" in part for part in item.path.parts[1:]))
                            or not owner_path_safe(item.path, self.downloads.parent)
                            or not item.path.resolve().is_relative_to(self.downloads)
                            or not item.path.is_file()
                        ):
                            raise PostError("Choose a regular file in the downloads folder")
                        with _files.open_read(item.path) as file:
                            submission.upload.start(item.id)
                            while block := file.read(BLOCK_BYTES):
                                submission.upload.write(block)
                            submission.upload.end()
            assert submission.receipt
            return submission.receipt
        except PostError as error:
            if error.code == "backlog":
                return OutsideReceipt(status="dropped", answer=str(error))
            if error.code not in {"invalid", "forbidden", "conflict"}:
                raise
        except ValueError:
            pass
        return OutsideReceipt(status="dropped", answer="Post could not accept this message. Please check the topic, text and files.")
