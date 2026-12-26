import asyncio
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from functools import partial
from urllib.parse import quote

import httpx

GRAPH = "https://graph.microsoft.com/v1.0/teams/"


def channel_name(name: str, number: int = 1) -> str:
    name = re.sub(r"""[~#%&*{}+/\\:<>?|'",\x00-\x1f\x7f-\x9f]|\.{2,}|_vti_""", " ", name, flags=re.IGNORECASE)
    name = " ".join(name.split()).lstrip(" _.").rstrip(" .") or "Topic"
    if re.fullmatch(r"forms|con(in\$|out\$)?|prn|aux|nul|com[1-9]|lpt[1-9]|desktop\.ini", name, re.IGNORECASE):
        name = "Topic " + name
    suffix = f" ({number})" if number > 1 else ""
    return name[: 50 - len(suffix)].rstrip(" .") + suffix


class Graph:
    def __init__(self, http: httpx.AsyncClient, token: Callable[[], Awaitable[object]], with_refresh: Callable) -> None:
        self.http = http
        self.token = token
        self.call = partial(with_refresh, self.request)

    async def request(self, method: str, url: str, body: dict | None = None) -> dict:
        if not url.startswith(GRAPH):
            raise ValueError
        response = await self.http.request(method, url, json=body, headers={"Authorization": f"Bearer {await self.token()}"})
        response.raise_for_status()
        return response.json() if response.content else {}

    async def primary(self, team: str) -> str:
        return (await self.call("GET", f"{GRAPH}{team}/primaryChannel"))["id"]

    async def rename(self, team: str, channel: str, name: str) -> None:
        await self.call("PATCH", f"{GRAPH}{team}/channels/{quote(channel, safe='')}", {"displayName": channel_name(name)})

    async def add(self, team: str, name: str, used: set[str], *, retry: bool = True) -> str:
        url = f"{GRAPH}{team}/channels"
        page = url
        channels = {}
        while page:
            data = await self.call("GET", page)
            for channel in data["value"]:
                channels[channel["displayName"].casefold()] = channel
            page = data.get("@odata.nextLink")
        number = 1
        candidate = channel_name(name)
        while channel := channels.get(candidate.casefold()):
            if channel["membershipType"] == "standard" and channel["id"] not in used:
                return channel["id"]
            number += 1
            candidate = channel_name(name, number)
        try:
            return (await self.call("POST", url, {"displayName": candidate, "membershipType": "standard"}))["id"]
        except httpx.HTTPStatusError as error:
            if not retry or error.response.status_code != 400 or "NameAlreadyExists" not in error.response.text:
                raise
        await asyncio.sleep(1)
        return await self.add(team, name, used, retry=False)

    async def history(self, team: str, channel: str, since: float) -> list[dict]:
        page = f"{GRAPH}{team}/channels/{quote(channel, safe='')}/messages?$top=50&$expand=replies"
        messages = []
        while page:
            data = await self.call("GET", page, wait=30)
            older = False
            for root in data["value"]:
                # Graph sorts whole chains by last modification. An old root can have a new reply on a continuation page.
                chain = [root, *root.get("replies", [])]
                more = root.get("replies@odata.nextLink")
                while more:
                    replies = await self.call("GET", more, wait=30)
                    chain.extend(replies["value"])
                    more = replies.get("@odata.nextLink")
                recent = False
                for item in chain:
                    sent = item.get("lastEditedDateTime") or item["createdDateTime"]
                    if datetime.fromisoformat(sent).timestamp() >= since:
                        messages.append(item)
                    if datetime.fromisoformat(item.get("lastModifiedDateTime") or sent).timestamp() >= since:
                        recent = True
                older |= not recent
            page = None if older else data.get("@odata.nextLink")
        return messages
