import re
from collections.abc import Iterator
from pathlib import Path

from .client import (
    MB,
    Client,
    ChannelError,
    KeyRefusedError,
    FormattingError,
    OfflineError,
    RejectedError,
)
from .commands import Commands
from .state import Storage
from .upload import Upload


_BOLD = re.compile(r"\*\*([^*\n]+)\*\*")
_SPECIAL = re.compile(r"([_*\[\]()~`>#+\-=|{}.!\\])")


def markdown(text: str) -> str:
    # Translate ordinary bold and escape its surrounding text for MarkdownV2.
    parts = _BOLD.split(text)
    if len(parts) == 1:
        return text
    converted = []
    for index, part in enumerate(parts):
        escaped = _SPECIAL.sub(lambda match: "\\" + match[0], part)
        converted.append(f"*{escaped}*" if index % 2 else escaped)
    return "".join(converted)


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


def method(item: dict) -> str:
    mime = item["type"].partition(";")[0].lower()
    if mime in {"image/jpeg", "image/png", "image/webp"} and item["size"] <= 10 * MB:
        return "sendPhoto"
    if mime == "audio/ogg":
        return "sendVoice"
    return "sendDocument"


class Sender:
    def __init__(self, client: Client, storage: Storage) -> None:
        self.client = client
        self.state = storage.state
        self.chat = self.state.chat
        self.commands = Commands(client, storage)

    async def send(self, entry: dict, paths: dict[str, Path]) -> dict:
        ids: list[str] = []
        try:
            if "command" in entry:
                return await self.commands.apply(entry)
            if entry["kind"] == "reaction":
                await self.client.call("setMessageReaction", {"chat_id": self.chat, "message_id": int(entry["message"]), "reaction": [{"type": "emoji", "emoji": entry["emoji"]}]})
                return {"status": "done"}
            return await self.message(entry, paths, ids)
        except (OfflineError, ChannelError, KeyRefusedError):
            # Reading reports a refused key or a second reader.
            return {"status": "failed", "message_ids": ids, "reason": "unavailable"} if ids else {"status": "retry"}
        except RejectedError:
            return {"status": "failed", "reason": "unsupported" if entry["kind"] == "reaction" else "rejected", "message_ids": ids}
        except Exception:
            if entry["kind"] == "message":
                return {"status": "unconfirmed", "message_ids": ids}
            if entry.get("command") == "topic_add":
                # A repeat could make a second topic.
                return {"status": "failed", "reason": "unavailable"}
            return {"status": "retry"}

    async def message(self, entry: dict, paths: dict[str, Path], ids: list[str]) -> dict:
        files = entry.get("files", [])
        if any(item["size"] > 50 * MB for item in files):
            return {"status": "failed", "reason": "too_large"}
        fields: dict[str, object] = {"chat_id": self.chat}
        if reply_to := entry.get("message"):
            fields["reply_parameters"] = {"message_id": int(reply_to), "allow_sending_without_reply": True}
        topic = entry.get("topic")
        if topic is not None:
            thread = self.state.threads.get(topic)
            if not self.state.enabled or thread is None:
                return {"status": "retry"}
            fields["message_thread_id"] = thread
        for text in pieces(entry["text"]):
            if not text.strip():
                continue
            formatted = markdown(text)
            try:
                if len(formatted.encode("utf-16-le")) > 8192:
                    raise FormattingError
                sent = await self.client.call("sendMessage", {**fields, "text": formatted, "parse_mode": "MarkdownV2"})
            except FormattingError:
                sent = await self.client.call("sendMessage", {**fields, "text": text})
            ids.append(str(int(sent["message_id"])))
        for item in files:
            upload = Upload(item, paths[item["id"]])
            action = method(item)
            try:
                sent = await self.client.call(action, fields, upload)
            except RejectedError:
                if action == "sendDocument":
                    raise
                sent = await self.client.call("sendDocument", fields, upload)
            ids.append(str(int(sent["message_id"])))
        return {"status": "arrived", "message_ids": ids}
