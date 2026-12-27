from contextlib import suppress

from collections.abc import Awaitable, Callable

from .client import (
    Client,
    OfflineError,
    RejectedError,
    UnknownResultError,
)


def person(user: dict) -> str:
    name = " ".join(filter(None, [user.get("first_name"), user.get("last_name")]))
    return f"{name} @{user['username']}" if user.get("username") else name


async def pair(client: Client, call: Callable[[str, dict], Awaitable[object]], *, expected_account: str | None = None) -> dict:
    bot = await client.call("getMe", {})
    address = "@" + bot["username"]
    if expected_account is not None:
        return {"account": str(bot["id"]), "address": address}
    await call("show", {"text": person(bot)})
    expected = await call("code", {"instructions": "Send this code to the bot in a private chat. Legion does not read other messages to the bot until you finish."})
    await call("wait", {"text": "Waiting for the code…"})
    offset = 0
    while True:
        for update in await client.updates(offset):
            offset = update["update_id"] + 1
            message = update.get("message", {})
            user = message.get("from", {})
            if message.get("chat", {}).get("type") != "private" or user.get("is_bot") is not False:
                continue
            code = message.get("text", "")
            if code.replace(" ", "") != expected:
                continue
            place = message["chat"]["id"]
            await client.updates(offset, poll_seconds=0)
            with suppress(OfflineError, RejectedError, UnknownResultError):
                await client.call("sendMessage", {"chat_id": place, "text": "The code is right. Continue in Legion."})
            return {"account": str(bot["id"]), "address": address, "writer": str(user["id"]), "person": person(user), "place": str(place), "code": code}
