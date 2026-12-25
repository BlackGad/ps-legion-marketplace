import json
from collections.abc import Collection
from contextlib import ExitStack, aclosing
from functools import partial

from legion.services.post._channel_mailbox import ChannelMailbox
from legion.services.post._error import PostError
from legion.services.post._manifest import BLOCK_BYTES, METADATA_LIMIT, Manifest
from legion.services.post._skill_calls import hide_secrets, plain
from legion.services.post._skill_source import SkillSource
from legion.services.post._submission import Work
from legion.services.post._topic_data import Channel, OutsideReceipt
from legion.services.post.skill import FileUnavailableError, Incoming, Refusal


class SkillInbox:
    def __init__(self, mailbox: ChannelMailbox, channel: Channel, work: Work) -> None:
        self.mailbox = mailbox
        self.channel = channel
        self.work = work

    def prepare(self, incoming: Incoming, secrets: Collection[str]) -> Manifest:
        message = incoming.message
        values = [message.id, message.writer, message.place, message.topic, message.sender, message.answers, message.menu]
        if any(value and (len(value) > 256 or any(secret in value for secret in secrets)) for value in values):
            raise PostError("Invalid message details")
        remaining = METADATA_LIMIT - len(message.model_dump_json().encode())
        if len(incoming.text) >= remaining:
            raise PostError("Post metadata exceeds 64 MiB")
        manifest = Manifest(text=hide_secrets(incoming.text, secrets))
        remaining -= len(manifest.model_dump_json().encode())
        for item in incoming.files:
            if not item.file_id or len(item.type) > 256 or any(secret in value for secret in secrets for value in (item.file_id, item.type, item.display_name)):
                raise PostError("Invalid file details")
            remaining -= len(json.dumps({"file_id": item.file_id, "display_name": item.display_name, "type": item.type, "voice": item.voice}, ensure_ascii=False).encode())
        if remaining < 0:
            raise PostError("Post metadata exceeds 64 MiB")
        return manifest

    async def bring(self, incoming: Incoming | Refusal, secrets: Collection[str]) -> OutsideReceipt:
        message = incoming.message if isinstance(incoming, Incoming) else incoming
        binding = self.channel.binding
        assert binding
        source = SkillSource(self.channel.id, binding.revision)
        try:
            if message.writer != self.channel.writer or message.place != self.channel.place:
                return await self.work(partial(self.mailbox.refuse, source, message, None))
            if isinstance(incoming, Refusal):
                return await self.work(partial(self.mailbox.refuse, source, message, plain(incoming.reason, secrets)))
            manifest = await self.work(partial(self.prepare, incoming, secrets))
            files = incoming.files
            with ExitStack() as stage:
                source = SkillSource(source.channel, source.revision, tuple(item.file_id for item in files))
                context = self.mailbox.bring(source, incoming.message, manifest)
                submission = await self.work(partial(stage.enter_context, context))
                if submission.receipt is None:
                    upload = submission.upload
                    for item in files:
                        await self.work(upload.start_download)
                        async with aclosing(item.download(BLOCK_BYTES)) as chunks:
                            async for chunk in chunks:
                                await self.work(partial(upload.write, chunk))
                        await self.work(partial(upload.end_download, item.display_name[:256], item.type, voice=item.voice))
                await self.work(stage.close)
            assert submission.receipt
            return submission.receipt
        except FileUnavailableError:
            return OutsideReceipt(status="dropped", answer="This file is no longer available.")
        except PostError as error:
            if error.code == "backlog":
                return OutsideReceipt(status="dropped", answer=str(error))
            if error.code not in {"invalid", "forbidden", "conflict"}:
                raise
            return OutsideReceipt(status="dropped", answer="Post could not accept this message. Please check the topic, text and files.")
