from contextlib import suppress

from legion.services.post.skill import Identity, Steps

from .client import Client, OfflineError, RejectedError, UnknownResultError


def person(user: dict) -> str:
    name = " ".join(filter(None, [user.get("first_name"), user.get("last_name")]))
    return f"{name} @{user['username']}" if user.get("username") else name


async def pair(client: Client, steps: Steps) -> Identity:
    bot = await client.call("getMe", {})
    address = "@" + bot["username"]
    steps.show(person(bot))
    expected = steps.code("Send this code to the bot in a private chat. Legion does not read other messages to the bot until you finish.")
    steps.wait("Waiting for the code…")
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
            await client.updates(offset, confirm=True)
            with suppress(OfflineError, RejectedError, UnknownResultError):
                await client.call("sendMessage", {"chat_id": place, "text": "Continue in Legion and send again anything you wrote before the code."})
            return Identity(str(bot["id"]), address, str(user["id"]), person(user), str(place), code)
