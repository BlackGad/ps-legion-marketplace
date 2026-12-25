from collections.abc import Iterator

from legion.services.post import Part, Result
from legion.services.post.skill import ChannelError, Delivery

from .client import (
    MB,
    Client,
    FormattingError,
    OfflineError,
    RejectedError,
)
from .commands import Commands
from .state import Storage
from .upload import Upload


def pieces(text: str) -> Iterator[str]:
    start = 0
    while start < len(text):
        units = 0
        end = start
        while end < len(text):
            units += 2 if ord(text[end]) > 65535 else 1
            if units > 4096:
                break
            end += 1
        if end < len(text):
            for separator in ("\n\n", "\n", " "):
                index = text.rfind(separator, start, end)
                if index > start:
                    end = index + len(separator)
                    break
        yield text[start:end]
        start = end


def method(item: Part) -> str:
    mime = item.type.partition(";")[0].lower()
    if mime in {"image/jpeg", "image/png", "image/webp"} and item.size <= 10 * MB:
        return "sendPhoto"
    if item.voice and mime in {"audio/ogg", "audio/mpeg", "audio/mp4", "audio/x-m4a"}:
        return "sendVoice"
    return "sendDocument"


class Sender:
    def __init__(self, client: Client, storage: Storage) -> None:
        self.client = client
        self.state = storage.state
        self.chat = self.state.chat
        self.commands = Commands(client, storage)

    async def send(self, delivery: Delivery) -> Result:
        ids: list[str] = []
        entry = delivery.entry
        try:
            if entry.command:
                return await self.commands.apply(entry.command, entry.provider_topic)
            if entry.kind == "reaction":
                await self.client.call("setMessageReaction", {"chat_id": self.chat, "message_id": int(entry.message or ""), "reaction": [{"type": "emoji", "emoji": entry.emoji}]})
                return Result(status="done")
            return await self.message(delivery, ids)
        except ChannelError:
            if not ids:
                raise
            # The next call reports the lost connection.
            return Result(status="failed", message_ids=ids, reason="unavailable")
        except OfflineError:
            return Result(status="failed", message_ids=ids, reason="unavailable") if ids else Result(status="retry")
        except RejectedError:
            return Result(status="failed", reason="unsupported" if entry.kind == "reaction" else "rejected", message_ids=ids)
        except Exception:
            if entry.kind == "message":
                return Result(status="unconfirmed", message_ids=ids)
            if entry.command and entry.command.kind == "topic_add":
                # A repeat could make a second topic.
                return Result(status="failed", reason="unavailable")
            return Result(status="retry")

    async def message(self, delivery: Delivery, ids: list[str]) -> Result:
        manifest = delivery.manifest
        assert manifest
        if any(item.size > 50 * MB for item in manifest.parts):
            return Result(status="failed", reason="too_large", max_bytes=50 * MB)
        fields = {"chat_id": self.chat}
        topic = delivery.entry.topic
        if topic is not None:
            thread = self.state.threads.get(topic)
            if not self.state.enabled or thread is None or thread in self.state.deleted:
                return Result(status="retry")
            fields["message_thread_id"] = thread
        for text in pieces(manifest.text):
            try:
                sent = await self.client.call("sendMessage", {**fields, "text": text, "parse_mode": "MarkdownV2"})
            except FormattingError:
                sent = await self.client.call("sendMessage", {**fields, "text": text})
            ids.append(str(int(sent["message_id"])))
        for item in manifest.parts:
            upload = Upload(item, delivery.files[item.part_id])
            action = method(item)
            try:
                sent = await self.client.call(action, fields, upload)
            except RejectedError:
                if action != "sendPhoto":
                    raise
                sent = await self.client.call("sendDocument", fields, upload)
            ids.append(str(int(sent["message_id"])))
        return Result(status="arrived", message_ids=ids)
