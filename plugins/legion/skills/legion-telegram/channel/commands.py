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

    async def apply(self, command: dict) -> dict:
        if command["command"] == "mode_update":
            enabled = command["mode"] == "topics"
            await self.client.call("setMySettings", {"has_topics_enabled": enabled, "allows_users_to_create_topics": False})
            self.storage.state.enabled = enabled
            self.storage.save()
        elif command["command"] == "menu_update":
            # Telegram sends a tap as typed text. Post knows the names.
            commands = [{"command": item["name"], "description": item["text"][:256]} for item in command.get("items", [])]
            await self.client.call("setMyCommands", {"commands": commands, "scope": {"type": "chat", "chat_id": self.chat}})
        elif command["command"] != "topic_delete":
            return await self.topic(command)
        # A deleted topic stays in Telegram. Post answers there that nobody reads it.
        return {"status": "done"}

    async def topic(self, command: dict) -> dict:
        state = self.storage.state
        topic = command["topic"]
        assert topic
        assert command["name"]
        if not state.enabled:
            return {"status": "retry"}
        name = command["name"][:128]
        thread = state.threads.get(topic)
        if thread is not None:
            try:
                await self.client.call("editForumTopic", {"chat_id": self.chat, "message_thread_id": thread, "name": name})
            except UnchangedError:
                pass
            except UnknownResultError:
                return {"status": "retry"}
            except RejectedError:
                if command["command"] == "topic_update":
                    raise
                # The old topic is gone in Telegram.
                thread = None
        elif command["command"] == "topic_update":
            return {"status": "failed", "reason": "unavailable"}
        if thread is None:
            created = await self.client.call("createForumTopic", {"chat_id": self.chat, "name": name})
            thread = int(created["message_thread_id"])
            state.threads[topic] = thread
            self.storage.save()
        return {"status": "done", "topic_id": str(thread)} if command["command"] == "topic_add" else {"status": "done"}
