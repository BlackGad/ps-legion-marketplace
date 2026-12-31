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


# A backslash escapes only punctuation, so a Windows path keeps its backslashes.
_MARKUP = re.compile(
    r"```[\s\S]*?```|`(?:\\.|[^`\\\n])*`"
    r"|\[(?P<label>(?:\\.|[^\]\\\n])*)\](?P<address>\((?:\\.|[^)\\\n])*\))"
    r"|\\[!-/:-@\[-`{-~]|(?:\*\*(?P<bold>(?:\\.|[^*\\\n])+)\*\*)"
    r"|(?P<quote>^> ?)",
    re.MULTILINE,
)
_SPECIAL = re.compile(r"[_*\[\]()~`>#+\-=|{}.!\\]")


def escape(text: str) -> str:
    return _SPECIAL.sub(lambda match: "\\" + match[0], text)


def markdown(text: str) -> str:
    return convert(text) if any(match["bold"] is not None for match in _MARKUP.finditer(text)) else text


def convert(text: str, *, quote_lines: bool = True) -> str:
    converted = []
    start = 0
    for match in _MARKUP.finditer(text):
        converted.append(escape(text[start : match.start()]))
        if match["bold"] is not None:
            converted.append(f"*{convert(match['bold'], quote_lines=False)}*")
        elif match["address"] is not None:
            converted.append(f"[{convert(match['label'], quote_lines=False)}]{match['address']}")
        elif match["quote"] is not None:
            converted.append(">" if quote_lines else escape(match[0]))
        else:
            converted.append(match[0])
        start = match.end()
    converted.append(escape(text[start:]))
    return "".join(converted)


def pieces(text: str, limit: int = 4096) -> Iterator[str]:
    start = 0
    while start < len(text):
        units = 0
        end = start
        while end < len(text):
            units += 2 if ord(text[end]) > 65535 else 1
            if units > limit:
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
            # Each source unit can grow by at most one unit when escaped.
            smaller = pieces(text, 2048) if len(markdown(text).encode("utf-16-le")) > 8192 else [text]
            for piece in smaller:
                if not piece.strip():
                    continue
                try:
                    sent = await self.client.call("sendMessage", {**fields, "text": markdown(piece), "parse_mode": "MarkdownV2"})
                except FormattingError:
                    sent = await self.client.call("sendMessage", {**fields, "text": piece})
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
