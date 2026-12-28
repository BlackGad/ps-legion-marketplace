import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from uuid import UUID

from .client import ChannelError, Client, KeyRefusedError
from .message import NEW_POST, OWN_POST, attachments, new_post, reason, without_mentions

Call = Callable[[str, dict], Awaitable[str]]


def credentials(secrets: dict) -> dict:
    keys = {}
    for field in ("client_id", "tenant_id", "client_secret"):
        value = secrets.get(field)
        if not isinstance(value, str) or not value.strip() or not value.strip().isprintable():
            raise KeyRefusedError
        try:
            keys[field] = value.strip() if field == "client_secret" else str(UUID(value.strip()))
        except ValueError:
            raise KeyRefusedError from None
    return keys


async def pair(client: Client, call: Call, *, expected_account: str | None = None) -> dict:
    # Post refuses an account containing any named secret, including the client ID.
    account = hashlib.sha256(client.keys["client_id"].encode()).hexdigest()
    if expected_account is not None:
        # The running channel is still reading this bot.
        await client.bot_token()
        return {"account": account}
    async with asyncio.timeout(50):
        await client.connect()
    await call("show", {"text": "Microsoft Teams bot"})
    expected = await call("code", {"instructions": "Write this code as a new post in General in your private team."})
    client.mode = "pair"
    await call("wait", {"text": "Waiting for the code…"})
    while not client.lost.is_set():
        if not (pending := await client.incoming.get()):
            continue
        post, _ = pending
        if "".join(without_mentions(post, pairing=True).split()) != expected:
            continue
        try:
            if not new_post(post):
                raise ChannelError(NEW_POST)
            attached, uncertain, text = attachments(post)
            if problem := reason(post, client.keys["tenant_id"], text):
                raise ChannelError(problem)
            if attached or uncertain or post.get("subject") or "".join(text.split()) != expected:
                raise ChannelError(OWN_POST)
            author, source = post["from"], post["channelData"]
            info, channel = source["team"], source["channel"]["id"]
            team, address = info.get("aadGroupId"), info.get("name")
            if not team or not address:
                details = await client.call(client.api.teams.get_by_id, channel)
                if team and details.aad_group_id and UUID(team) != UUID(details.aad_group_id):
                    raise ChannelError(NEW_POST)
                team, address = team or details.aad_group_id, address or details.name
            writer = str(UUID(author["aadObjectId"]))
            await client.check_team(str(UUID(team)), writer, channel)
        except (KeyError, AttributeError, ValueError, TypeError, ChannelError) as error:
            await call("wait", {"text": str(error) if isinstance(error, ChannelError) else NEW_POST})
            continue
        return {"account": account, "address": address, "writer": writer, "person": author.get("name", ""), "place": team, "code": expected}
    raise client.error
