from legion.services.post import Command, Result

from .client import Client
from .state import Storage


class Commands:
    def __init__(self, client: Client, storage: Storage) -> None:
        self.client = client
        self.storage = storage
        self.chat = storage.state.chat

    async def apply(self, command: Command, provider_topic: str | None) -> Result:
        if self.client.key in command.model_dump_json():
            return Result(status="failed", reason="rejected")
        state = self.storage.state
        if command.kind == "mode_update":
            enabled = command.mode == "topics"
            await self.client.call("setMySettings", {"has_topics_enabled": enabled, "allows_users_to_create_topics": False})
            state.enabled = enabled
            if not enabled:
                state.deleted.update(state.threads.values())
        elif command.kind == "menu_update":
            items = command.items or []
            # Post already restricts names to the same alphabet and length.
            menu = {item.name: item.name for item in items}
            commands = [{"command": item.name, "description": item.text} for item in items]
            await self.client.call("setMyCommands", {"commands": commands, "scope": {"type": "chat", "chat_id": self.chat}})
            state.menu = menu
        else:
            return await self.topic(command, provider_topic)
        self.storage.save()
        return Result(status="done")

    async def topic(self, command: Command, provider_topic: str | None) -> Result:
        state = self.storage.state
        topic = command.topic
        assert topic
        thread = int(provider_topic) if provider_topic else state.threads.get(topic)
        if command.kind == "topic_delete":
            if thread is not None:
                state.deleted.add(thread)
                self.storage.save()
            return Result(status="done")
        if not state.enabled:
            return Result(status="retry")
        if command.kind == "topic_add":
            if thread is None or thread in state.deleted:
                created = await self.client.call("createForumTopic", {"chat_id": self.chat, "name": command.name})
                thread = int(created["message_thread_id"])
                state.threads[topic] = thread
                self.storage.save()
            return Result(status="done", topic_id=str(thread))
        if thread is None:
            return Result(status="failed", reason="unavailable")
        await self.client.call("editForumTopic", {"chat_id": self.chat, "message_thread_id": thread, "name": command.name})
        state.threads[topic] = thread
        self.storage.save()
        return Result(status="done")
