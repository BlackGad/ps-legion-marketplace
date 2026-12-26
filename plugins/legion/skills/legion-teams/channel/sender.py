import asyncio
from importlib import import_module

from .client import Client, KeyRefusedError, status
from .state import Storage

REACTIONS = {"👍": "like", "❤": "heart", "👀": "1f440_eyes", "✅": "2705_whiteheavycheckmark", "🚀": "launch", "📌": "1f4cc_pushpin"}
PIECE = 2000  # Allow for JSON escaping and the Teams envelope.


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
            if message is not None and (not message.isascii() or not message.isdecimal() or message == "0"):
                return failed("rejected")
            root = self.state.roots.get(f"{channel}/{message}", message)
            if kind == "reaction":
                reaction = REACTIONS.get(entry["emoji"].removesuffix("\ufe0f"))
                if not reaction or not message:
                    return failed("unsupported")
                async with asyncio.timeout(30):
                    await self.client.api.conversations.add_reaction(thread(channel, root), message, reaction)
                return {"status": "done"}
            if kind != "message" or entry.get("files") or not entry["text"].strip():
                return failed("unsupported")
            await self.message(channel, root, entry["text"], ids)
            return {"status": "arrived", "message_ids": ids}
        except Exception as error:
            code = status(error)
            result: dict
            if isinstance(error, KeyRefusedError) or code in (401, 403):
                self.client.fail(error)
            if code in (400, 403, 404, 410, 413, 422):
                result = failed("too_large" if code == 413 else "rejected")
            elif kind != "message" or code in (401, 429) or isinstance(error, (KeyRefusedError, ConnectionRefusedError)):
                result = failed("unavailable") if ids else {"status": "retry"}
            else:
                result = {"status": "unconfirmed"}
            if ids:
                result["message_ids"] = ids
            return result

    async def message(self, channel: str, root: str | None, text: str, ids: list[str]) -> None:
        for start in range(0, len(text), PIECE):
            if self.client.lost.is_set():
                raise self.client.error
            payload = self.client.models.MessageActivityInput(text=text[start : start + PIECE], text_format="plain")
            async with asyncio.timeout(30):
                sent = await self.client.api.conversations.create_activity(thread(channel, root), payload)
            if not sent.id.isascii() or not sent.id.isdecimal() or sent.id == "0" or len(sent.id) > 256:
                raise ValueError
            ids.append(sent.id)
            root = root or ids[-1]
            self.storage.remember(channel, sent.id, root)

    async def command(self, entry: dict) -> dict:
        kind = entry["command"]
        if kind in ("topic_delete", "mode_update"):
            return {"status": "done"}
        topic = entry["topic"]
        channel = self.state.topics.get(topic)
        if kind == "topic_add":
            if not channel:
                used = {self.general, *self.state.topics.values()}
                channel = await self.client.graph.add(self.state.team, entry["name"], used)
                self.state.topics[topic] = channel
            self.storage.save()
            return {"status": "done", "topic_id": channel}
        if kind == "topic_update" and channel:
            await self.client.graph.rename(self.state.team, channel, entry["name"])
            return {"status": "done"}
        return failed("unavailable")


def thread(channel: str, root: str | None) -> str:
    if not root:
        return channel
    return import_module("microsoft_teams.apps.utils.thread").to_threaded_conversation_id(channel, root)
