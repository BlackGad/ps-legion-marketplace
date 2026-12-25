from collections import deque
from contextlib import suppress
from functools import partial

from legion.services.post import OutsideMessage, OutsideReceipt
from legion.services.post.skill import Incoming, IncomingFile, Refusal

from .client import (
    MB,
    Client,
    OfflineError,
    RejectedError,
    UnknownResultError,
)
from .pairing import person
from .state import Storage

SERVICE = {
    "pinned_message",
    "forum_topic_created",
    "forum_topic_edited",
    "forum_topic_closed",
    "forum_topic_reopened",
    "general_forum_topic_hidden",
    "general_forum_topic_unhidden",
    "new_chat_members",
    "left_chat_member",
    "new_chat_title",
    "new_chat_photo",
    "delete_chat_photo",
    "group_chat_created",
    "supergroup_chat_created",
    "channel_chat_created",
    "message_auto_delete_timer_changed",
    "migrate_to_chat_id",
    "migrate_from_chat_id",
    "video_chat_started",
    "video_chat_ended",
    "video_chat_scheduled",
    "video_chat_participants_invited",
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
    def __init__(self, client: Client, storage: Storage) -> None:
        self.client = client
        self.storage = storage
        self.pending: deque[dict] = deque()

    async def read(self) -> Incoming | Refusal | None:
        if not self.pending:
            self.pending.extend(await self.client.updates(self.storage.state.offset))
        while self.pending:
            update = self.pending[0]
            message = update.get("message") or update.get("edited_message")
            if message and SERVICE.isdisjoint(message):
                return self.convert(message, "edited_message" in update)
            self.advance()
        return None

    def advance(self) -> None:
        self.storage.state.offset = self.pending.popleft()["update_id"] + 1
        self.storage.save()

    def convert(self, message: dict, edited: bool) -> Incoming | Refusal:
        state = self.storage.state
        identifier = str(message["message_id"])
        writer = str(message.get("from", {}).get("id", ""))
        place = str(message["chat"]["id"])

        def refuse(reason: str) -> Refusal:
            return Refusal(identifier, writer, place, reason)

        thread = message.get("message_thread_id")
        topic = None
        if thread is not None:
            topic = next((key for key, value in state.threads.items() if value == thread), None)
            if not state.enabled or topic is None or thread in state.deleted:
                return refuse("Nobody reads this topic.")
        if edited:
            return refuse("Send it as a new message.")
        item = self.attachment(message)
        if isinstance(item, str):
            return refuse(item)
        if not item and "text" not in message:
            return refuse("Legion cannot carry this kind of message.")
        reply = message.get("reply_to_message", {})
        answers = str(reply["message_id"]) if "message_id" in reply and "forum_topic_created" not in reply else None
        text = message.get("text", message.get("caption", ""))
        menu = state.menu.get(text.strip()[1:]) if not item and text.strip().startswith("/") else None
        outside = OutsideMessage(id=identifier, writer=writer, place=place, written_at=message["date"], topic=topic, answers=answers, menu=menu, **sender(message))
        return Incoming(outside, "" if menu else text, [item] if item else [])

    def attachment(self, message: dict) -> IncomingFile | str | None:
        if photos := message.get("photo"):
            file = max(photos, key=lambda p: p["width"] * p["height"])
            kind = "photo"
        else:
            kind = next((key for key in ("document", "audio", "video", "voice") if key in message), "")
            if not kind:
                return None
            file = message[kind]
        if file.get("file_size", 0) > 20 * MB:
            return "The file exceeds Telegram's 20 MB download limit."
        default = {"photo": "image/jpeg", "voice": "audio/ogg", "audio": "audio/mpeg", "video": "video/mp4"}
        name = file.get("file_name") or {"photo": "photo.jpg", "voice": "voice.ogg"}.get(kind, kind)
        return IncomingFile(file["file_unique_id"], name, partial(self.client.download, file["file_id"]), file.get("mime_type", default.get(kind, "application/octet-stream")), kind == "voice")

    async def acknowledge(self, receipt: OutsideReceipt) -> None:
        update = self.pending[0]
        message = update.get("message") or update["edited_message"]
        try:
            if not receipt.answer:
                return
            fields = {"chat_id": message["chat"]["id"], "text": receipt.answer, "reply_parameters": {"message_id": message["message_id"]}}
            if "message_thread_id" in message:
                fields["message_thread_id"] = message["message_thread_id"]
            with suppress(OfflineError, RejectedError, UnknownResultError):
                await self.client.call("sendMessage", fields, once=True)
        finally:
            self.advance()
