from legion.services.post.skill import Command, Result

from .client import (
    Client,
    RejectedError,
    UnchangedError,
    UnknownResultError,
)
from .state import Storage


class Commands:
    def __init__(self, client: Client, storage: Storage) -> None:
        self.client = client
        self.storage = storage
        self.chat = storage.state.chat

    async def apply(self, command: Command) -> Result:
        if command.kind == "mode_update":
            enabled = command.mode == "topics"
            await self.client.call("setMySettings", {"has_topics_enabled": enabled, "allows_users_to_create_topics": False})
            self.storage.state.enabled = enabled
            self.storage.save()
        elif command.kind == "menu_update":
            # Telegram sends a tap as typed text. Post knows the names.
            commands = [{"command": item.name, "description": item.text[:256]} for item in command.items or []]
            await self.client.call("setMyCommands", {"commands": commands, "scope": {"type": "chat", "chat_id": self.chat}})
        elif command.kind != "topic_delete":
            return await self.topic(command)
        # A deleted topic stays in Telegram. Post answers there that nobody reads it.
        return Result(status="done")

    async def topic(self, command: Command) -> Result:
        state = self.storage.state
        topic = command.topic
        assert topic
        assert command.name
        if not state.enabled:
            return Result(status="retry")
        name = command.name[:128]
        thread = state.threads.get(topic)
        if thread is not None:
            try:
                await self.client.call("editForumTopic", {"chat_id": self.chat, "message_thread_id": thread, "name": name})
            except UnchangedError:
                pass
            except UnknownResultError:
                return Result(status="retry")
            except RejectedError:
                if command.kind == "topic_update":
                    raise
                # The old topic is gone in Telegram.
                thread = None
        elif command.kind == "topic_update":
            return Result(status="failed", reason="unavailable")
        if thread is None:
            created = await self.client.call("createForumTopic", {"chat_id": self.chat, "name": name})
            thread = int(created["message_thread_id"])
            state.threads[topic] = thread
            self.storage.save()
        return Result(status="done", topic_id=str(thread) if command.kind == "topic_add" else None)
