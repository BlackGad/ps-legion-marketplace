import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from .client import FILE_TOO_BIG, MB, Client, ChannelError, KeyRefusedError, FileUnavailableError, OfflineError, RejectedError, UnknownResultError
from .pairing import person
from .state import Storage
from .upload import BLOCK_BYTES

SERVICE = {
    "pinned_message",
    "forum_topic_created",
    "forum_topic_edited",
    "forum_topic_closed",
    "forum_topic_reopened",
    "message_auto_delete_timer_changed",
    "write_access_allowed",
}


def sender(message: dict) -> dict:
    if origin := message.get("forward_origin"):
        user = origin.get("sender_user")
        name = person(user) if user else origin.get("sender_user_name") or (origin.get("chat") or origin.get("sender_chat") or {}).get("title")
        return {"sender": name, "forwarded": True}
    if "via_bot" in message:
        return {"sender": person(message["via_bot"]) or None}
    return {}


class Reader:
    def __init__(self, client: Client, storage: Storage, writer: str, downloads: Path) -> None:
        self.client = client
        self.storage = storage
        self.writer = writer
        self.downloads = downloads

    async def read(self, letter: Callable[[dict, list[dict]], Awaitable[object]], updates: list[dict], emoji: Callable[[dict], Awaitable[object]]) -> None:
        state = self.storage.state
        while True:
            if not updates:
                await asyncio.sleep(0.25)
            for update in updates:
                message = update.get("message") or update.get("edited_message")
                if message and SERVICE.isdisjoint(message):
                    edit = update["update_id"] if "edited_message" in update else None
                    await self.bring(message, edit, letter)
                if reaction := update.get("message_reaction"):
                    writer = str(reaction.get("user", {}).get("id", ""))
                    place = str(reaction["chat"]["id"])
                    if writer == self.writer and place == str(state.chat):
                        newest = next((item["emoji"] for item in reversed(reaction["new_reaction"]) if item["type"] == "emoji"), None)
                        await emoji({"writer": writer, "place": place, "message": str(reaction["message_id"]), "emoji": newest})
                state.offset = update["update_id"] + 1
                self.storage.save()
            updates = await self.client.updates(state.offset)

    async def bring(self, message: dict, edit: int | None, letter: Callable[[dict, list[dict]], Awaitable[object]]) -> None:
        state = self.storage.state
        writer = str(message.get("from", {}).get("id", ""))
        place = str(message["chat"]["id"])
        data = {"id": str(message["message_id"]), "writer": writer, "place": place, "written_at": message["date"], "manifest": {"text": ""}}
        if writer != self.writer or place != str(state.chat):
            await letter(data, [])
            return
        thread = message.get("message_thread_id")
        topic = next((key for key, value in state.threads.items() if value == thread), None)
        if thread is not None and (not state.enabled or topic is None):
            await self.answer(message, "Nobody reads this topic.")
            return
        if edit is not None:
            original = data["id"]
            edit_at = message["edit_date"]
            # The update ID separates two edits made in the same second.
            data.update(id=f"{original}:{edit_at}:{edit}", edits=original, written_at=edit_at)
        reply = message.get("reply_to_message", {})
        answers = str(reply["message_id"]) if "message_id" in reply and "forum_topic_created" not in reply else None
        data.update(topic=topic, answers=answers, **sender(message))
        manifest = {"text": message.get("text", message.get("caption", ""))}
        data["manifest"] = manifest
        sticker = message.get("sticker")
        if sticker is not None:
            emoji = sticker.get("emoji")
            manifest["text"] = f"Sticker: {emoji}" if emoji else "Sticker"
            data["informational"] = True
        file_answer = ""
        with TemporaryDirectory(dir=self.downloads) as stage:
            paths = []
            try:
                item = self.attachment(message)
                if not item and "text" not in message and not (sticker and sticker.get("emoji")):
                    raise ValueError
                if item:
                    path = Path(stage) / "media"
                    manifest["parts"] = [await self.download(item, path)]
                    paths.append({"id": manifest["parts"][0]["part_id"], "path": str(path)})
            except (KeyError, TypeError, ValueError):
                if edit is None:
                    await self.answer(message, "Legion cannot carry this kind of message.")
                return
            except FileUnavailableError as error:
                file_answer = str(error) or "This file is no longer available."
                if edit is None:
                    await self.answer(message, file_answer)
                    return
                data["informational"] = True
            receipt = await letter(data, paths)
        if file_answer:
            await self.answer(message, file_answer)
        if isinstance(receipt, dict) and (answer := receipt.get("answer")):
            await self.answer(message, answer)

    @staticmethod
    def attachment(message: dict) -> dict | None:
        if photos := message.get("photo"):
            file = max(photos, key=lambda p: p["width"] * p["height"])
            kind = "photo"
        else:
            kind = next((key for key in ("animation", "video_note", "document", "audio", "video", "voice", "sticker") if key in message), "")
            if not kind:
                return None
            file = message[kind]
            if kind == "sticker" and (file.get("is_animated") or file.get("is_video") or not file.get("file_id") or not file.get("file_unique_id")):
                return None
        if file.get("file_size", 0) > 20 * MB:
            raise FileUnavailableError(FILE_TOO_BIG)
        default = {"photo": "image/jpeg", "voice": "audio/ogg", "audio": "audio/mpeg", "video": "video/mp4", "video_note": "video/mp4", "sticker": "image/webp"}
        name = file.get("file_name") or {"photo": "photo.jpg", "voice": "voice.ogg", "video_note": "video-note.mp4", "sticker": "sticker.webp"}.get(kind, kind)
        return {
            "file_id": file["file_id"],
            "part_id": file["file_unique_id"],
            "display_name": name,
            "type": file.get("mime_type", default.get(kind, "application/octet-stream")),
            "voice": kind == "voice",
        }

    async def download(self, item: dict, path: Path) -> dict:
        digest = hashlib.sha256()
        size = 0
        with path.open("wb") as output:
            async for block in self.client.download(item.pop("file_id"), BLOCK_BYTES):
                digest.update(block)
                size += len(block)
                await asyncio.to_thread(output.write, block)
        return {**item, "size": size, "digest": digest.hexdigest()}

    async def answer(self, message: dict, text: str) -> None:
        fields = {"chat_id": message["chat"]["id"], "text": text, "reply_parameters": {"message_id": message["message_id"]}}
        if "message_thread_id" in message:
            fields["message_thread_id"] = message["message_thread_id"]
        with suppress(OfflineError, RejectedError, UnknownResultError, ChannelError, KeyRefusedError):
            await self.client.call("sendMessage", fields, once=True)
