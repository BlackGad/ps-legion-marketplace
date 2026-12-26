import asyncio
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from email.utils import parsedate_to_datetime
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


def server_time(response: httpx.Response) -> float:
    return parsedate_to_datetime(response.headers["Date"]).timestamp()


class Graph:
    def __init__(self, http: httpx.AsyncClient, token: Callable[[], Awaitable[object]], with_refresh: Callable) -> None:
        self.http = http
        self.token = token
        self.call = partial(with_refresh, self.request)

    async def request(self, method: str, url: str, body: dict | None = None) -> httpx.Response:
        if not url.startswith(GRAPH):
            raise ValueError
        response = await self.http.request(method, url, json=body, headers={"Authorization": f"Bearer {await self.token()}"})
        return response.raise_for_status()

    async def primary(self, team: str) -> tuple[str, float]:
        response = await self.call("GET", f"{GRAPH}{team}/primaryChannel")
        return response.json()["id"], server_time(response)

    async def rename(self, team: str, channel: str, name: str) -> None:
        await self.call("PATCH", f"{GRAPH}{team}/channels/{quote(channel, safe='')}", {"displayName": channel_name(name)})

    async def add(self, team: str, name: str, used: set[str], *, retry: bool = True) -> tuple[str, float]:
        url = f"{GRAPH}{team}/channels"
        page = url
        channels = {}
        while True:
            response = await self.call("GET", page)
            data = response.json()
            for channel in data["value"]:
                channels[channel["displayName"].casefold()] = channel
            if not (page := data.get("@odata.nextLink")):
                break
        number = 1
        candidate = channel_name(name)
        while channel := channels.get(candidate.casefold()):
            if channel["membershipType"] == "standard" and channel["id"] not in used:
                return channel["id"], server_time(response)
            number += 1
            candidate = channel_name(name, number)
        try:
            response = await self.call("POST", url, {"displayName": candidate, "membershipType": "standard"})
            return response.json()["id"], server_time(response)
        except httpx.HTTPStatusError as error:
            if not retry or error.response.status_code != 400 or "NameAlreadyExists" not in error.response.text:
                raise
        await asyncio.sleep(1)
        return await self.add(team, name, used, retry=False)

    async def history(self, team: str, channel: str, since: float) -> tuple[list[dict], float]:
        page = f"{GRAPH}{team}/channels/{quote(channel, safe='')}/messages?$top=50&$expand=replies"
        messages = []
        response = await self.call("GET", page, wait=30)
        checked = server_time(response)
        while True:
            data = response.json()
            older = False
            for root in data["value"]:
                # Graph sorts whole chains by last modification. An old root can have a new reply on a continuation page.
                if not isinstance(root, dict):
                    continue
                children = root.get("replies") or []
                more = root.get("replies@odata.nextLink")
                if not isinstance(children, list) or (more and not isinstance(more, str)):
                    continue
                chain = [root, *children]
                while more:
                    replies = (await self.call("GET", more, wait=30)).json()
                    chain.extend(replies["value"])
                    more = replies.get("@odata.nextLink")
                recent = False
                for item in chain:
                    try:
                        sent = item.get("lastEditedDateTime") or item.get("createdDateTime")
                        stamp = datetime.fromisoformat(sent).timestamp()
                        modified = datetime.fromisoformat(item.get("lastModifiedDateTime") or sent).timestamp()
                    except (AttributeError, TypeError, ValueError, OverflowError):
                        recent = True  # An unreadable date cannot prove that the next page is old.
                        continue
                    if stamp >= since:
                        messages.append(item)
                    recent |= modified >= since
                older |= not recent
            if older or not (page := data.get("@odata.nextLink")):
                return messages, checked
            response = await self.call("GET", page, wait=30)
