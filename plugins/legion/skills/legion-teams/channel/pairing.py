import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from time import time
from uuid import UUID

from .client import Client, KeyRefusedError
from .message import plain_code

Call = Callable[[str, dict], Awaitable[str]]


async def credentials(call: Call, data: dict | None) -> dict:
    keys = {}
    for field, label in (("client_id", "Client ID"), ("tenant_id", "Tenant ID"), ("client_secret", "Client secret")):
        value = data["secrets"].get(field) if data is not None else await call("ask", {"label": label, "help_text": f"Enter the bot's {label.lower()}.", "secret_name": field})
        if not isinstance(value, str) or not value.strip() or not value.strip().isprintable():
            raise KeyRefusedError
        try:
            keys[field] = value.strip() if field == "client_secret" else str(UUID(value.strip()))
        except ValueError:
            raise KeyRefusedError from None
    return keys


async def pair(client: Client, call: Call) -> dict:
    await call("show", {"text": "Microsoft Teams bot"})
    since = time() - 60  # Allow a minute of clock skew.
    expected = await call("code", {"instructions": "Write this code as a new post in General in your private team."})
    client.posts = asyncio.Queue()
    await call("wait", {"text": "Waiting for the code…"})
    while not client.lost.is_set():
        post = await client.posts.get()
        try:
            if not plain_code(post, client.keys["tenant_id"], expected, since):
                continue
            client.models.ActivityTypeAdapter.validate_python(post)
        except (KeyError, AttributeError, ValueError, TypeError):
            continue
        author, source = post["from"], post["channelData"]
        team = source["team"]["aadGroupId"]
        writer = author["aadObjectId"]
        general = await client.check_team(team, writer, source["channel"]["id"])
        if not general:
            continue
        address = source["team"].get("name") or (await client.api.teams.get_by_id(general)).name
        # Post refuses an account containing any named secret, including the client ID.
        account = hashlib.sha256(client.keys["client_id"].encode()).hexdigest()
        return {"account": account, "address": address, "writer": writer, "person": author["name"], "place": team, "code": expected}
    raise client.error
