import asyncio
import html.entities
import re
import time
from bisect import bisect_right
from collections.abc import Iterator
from contextlib import suppress
from importlib import import_module

import httpx

from .client import Client, KeyRefusedError, retry_after, status
from .state import Storage

REACTIONS = {"👍": "like", "❤": "heart", "👀": "1f440_eyes", "✅": "2705_whiteheavycheckmark", "🚀": "launch", "📌": "1f4cc_pushpin"}
PIECE = 15_000
FENCE = r"^([ \t]*(`{3,}|~{3,})[^\n]*\n)(.*?)^[ \t]*\2[ \t]*\r?$"
INLINE = r"(?P<ticks>`+)[^\n]*?(?P=ticks)|&(?:#[0-9]+|#[xX][\da-fA-F]+|[a-zA-Z]\w*);"
PROTECTED = re.compile(FENCE + "|" + INLINE, re.MULTILINE | re.DOTALL)
MESSAGE_ID = re.compile(r"(?!0$)[0-9]{1,256}")
thread = import_module("microsoft_teams.apps.utils.thread").to_threaded_conversation_id
OFFLINE = tuple(cls for http in (httpx, import_module("httpx2")) for cls in (http.ConnectError, http.ConnectTimeout, http.PoolTimeout, http.ProxyError))


def markdown(text: str) -> str:
    def escape(match: re.Match) -> str:
        if match[0] == "<":
            return "&lt;"
        if match[0].startswith("&") and (match[0][1] == "#" or match[0][1:] in html.entities.html5):
            return "&amp;" + match[0][1:]
        return match[0]

    lines = []
    previous = ""
    fence = ""
    for line in text.split("\n"):
        stripped = line.strip()
        if fence:
            lines.append(line)
            if stripped == fence:
                fence = ""
            continue
        if opening := re.match(r"`{3,}|~{3,}", stripped):
            fence = opening[0]
        block = fence or "|" in stripped or re.match(r"(?:[-*+]|\d+[.)])\s|>", stripped)
        kind = "block" if block else "prose" if stripped else ""
        if previous and kind and "prose" in (previous, kind):
            lines.append("")
        lines.append(line if fence else re.sub(INLINE + "|<", escape, line))
        previous = kind
    return "\n".join(lines)


def pieces(text: str) -> Iterator[str]:
    # Only a fence can be closed and reopened if it exceeds the limit.
    blocks = (m for m in PROTECTED.finditer(text) if m[1] or len(m[0]) <= PIECE)
    block = next(blocks, None)
    start = 0
    while start < len(text):
        if block and start == block.start() and len(block[0]) > PIECE:
            opening, marker, code = block.group(1, 2, 3)
            size = PIECE - len(opening) - len(marker) - 1
            if size <= 0:
                raise ValueError
            code = code.removesuffix("\n")
            for offset in range(0, len(code), size):
                yield opening + code[offset : offset + size] + "\n" + marker
            start = block.end()
            block = next(blocks, None)
            continue

        end = min(start + PIECE, len(text))
        if len(markdown(text[start:end])) > PIECE:
            # Find a raw cut that still fits after escaping and adding blank lines.
            end = start + bisect_right(range(start + 1, end), PIECE, key=lambda stop: len(markdown(text[start:stop])))
        if end < len(text):
            for separator in ("\n\n", "\n", " "):
                if (cut := text.rfind(separator, start, end)) >= 0:
                    end = cut + len(separator)
                    break
        while block and block.end() <= end:
            block = next(blocks, None)
        if block and block.start() < end:
            end = block.start() if start < block.start() else block.end()
        if (piece := text[start:end]).strip():
            yield piece
        start = end


def failed(reason: str) -> dict:
    return {"status": "failed", "reason": reason}


class Sender:
    def __init__(self, client: Client, storage: Storage, general: str) -> None:
        self.client = client
        self.storage = storage
        self.state = storage.state
        self.general = general
        self.changes = asyncio.Lock()

    async def send(self, entry: dict) -> dict:
        ids: list[str] = []
        kind = entry["kind"]
        try:
            if kind == "command":
                async with self.changes:
                    return await self.command(entry)
            channel = self.state.topics.get(entry["topic"]) if entry.get("topic") else self.general
            if not channel or self.client.lost.is_set():
                return {"status": "retry"}
            message = entry.get("message")
            if message is not None and not MESSAGE_ID.fullmatch(message):
                return failed("rejected")
            root = self.state.roots.get(f"{channel}/{message}", message)
            if kind == "reaction":
                reaction = REACTIONS.get(entry["emoji"].removesuffix("\ufe0f"))
                if not reaction or not message:
                    return failed("unsupported")
                await self.client.call(self.client.api.conversations.add_reaction, thread(channel, root), message, reaction)
                return {"status": "done"}
            if kind != "message" or entry.get("files") or not entry["text"].strip():
                return failed("unsupported")
            await self.message(channel, root, entry["text"], ids)
            return {"status": "arrived", "message_ids": ids}
        except Exception as error:
            code = status(error)
            result: dict
            if code in (400, 403, 404, 410, 413, 422):
                result = failed("too_large" if code == 413 else "rejected")
            elif kind != "message" or code in (401, 429) or isinstance(error, (KeyRefusedError, ConnectionRefusedError, *OFFLINE)):
                result = failed("unavailable") if ids else {"status": "retry"}
            else:
                result = {"status": "unconfirmed"}
            if ids:
                result["message_ids"] = ids
            elif (delay := retry_after(error)) is not None:
                result["retry_at"] = time.time() + delay
            return result

    async def message(self, channel: str, root: str | None, text: str, ids: list[str], *, remember: bool = True) -> None:
        for piece in pieces(text):
            payload = self.client.models.MessageActivityInput(text=markdown(piece), text_format="markdown")
            sent = await self.client.call(self.client.api.conversations.create_activity, thread(channel, root) if root else channel, payload, wait=30 if ids else None)
            if not MESSAGE_ID.fullmatch(sent.id):
                raise ValueError
            ids.append(sent.id)
            root = root or ids[-1]
            if remember:
                with suppress(OSError):
                    self.storage.remember(channel, sent.id, root)

    async def command(self, entry: dict) -> dict:
        kind = entry["command"]
        if kind == "topic_delete":
            if channel := self.state.topics.pop(entry["topic"], None):
                self.state.since.pop(channel, None)
                self.state.started.pop(channel, None)
            self.storage.save()
            return {"status": "done"}
        if kind == "mode_update":
            return {"status": "done"}
        topic = entry["topic"]
        channel = self.state.topics.get(topic)
        if kind == "topic_add":
            if not channel:
                used = {self.general, *self.state.topics.values()}
                channel, now = await self.client.graph.add(self.state.team, entry["name"], used)
                self.state.topics[topic] = channel
                self.state.start(channel, now)
            self.storage.save()
            return {"status": "done", "topic_id": channel}
        if kind == "topic_update" and channel:
            await self.client.graph.rename(self.state.team, channel, entry["name"])
            return {"status": "done"}
        return failed("unavailable")
