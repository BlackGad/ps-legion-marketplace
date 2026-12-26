import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser

NEW_POST = "Write the code as a new post in General."
OWN_POST = "Write the code yourself without quotes, forwards or attachments."


class VisibleText(HTMLParser):
    text = ""
    uncertain = False

    def __init__(self, markup: str, bot_mentions: set[str] | None = None) -> None:
        super().__init__()
        self.bot_mentions = bot_mentions
        self.skip = False
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attributes = dict(attrs)
        if tag in ("p", "div", "br"):
            if self.text and (tag == "br" or not self.text.endswith("\n")):
                self.text += "\n"
        elif tag in ("emoji", "img") and attributes.get("alt"):
            self.text += attributes["alt"]
        elif tag == "at":
            self.skip = self.bot_mentions is not None and attributes.get("id") in self.bot_mentions
            if self.bot_mentions is not None and not self.skip:
                self.uncertain = True
        elif tag not in ("span", "b", "strong", "i", "em", "u", "s", "a", "code", "pre"):
            self.uncertain = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "at":
            self.skip = False
            self.text += " "

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.text += data


def new_post(data: dict) -> bool:
    chat, source = data["conversation"], data["channelData"]
    channel, message = source["channel"]["id"], data["id"]
    if data["type"] != "message" or data["channelId"] != "msteams" or chat["conversationType"] != "channel" or not channel or not message:
        return False
    if chat["id"] not in (channel, f"{channel};messageid={message}") or data.get("replyToId", message) != message or source.get("replyChain", {}).get("id", message) != message:
        return False
    return source.get("teamsChannelId", channel) == channel and source["team"].get("id", channel) == channel and source.get("teamsTeamId", channel) == channel


def edited(data: dict) -> bool:
    return bool(data["type"] == "messageUpdate" or data["channelData"].get("eventType") == "editMessage" or data.get("edited") or data.get("editedTimestamp"))


def attachment(data: dict) -> bool:
    for item in data.get("attachments", []):
        if item.get("contentType") in ("messageReference", "forwardedMessage"):
            continue
        if item.get("contentType") != "text/html" or not isinstance(item.get("content"), str) or any(item.get(key) for key in ("contentUrl", "thumbnailUrl", "url", "name")):
            return True
    return False


def quoted(text: str, *sources: dict) -> bool:
    return bool(re.search(r"(?im)^\s*>|<\s*(?:q|quoted|blockquote)\b", text)) or any(
        part.get(key) for part in sources for key in ("onBehalfOf", "forwarded", "isForwarded", "forwardedMessage", "quote", "messageReference")
    )


def reason(data: dict, tenant: str) -> str | None:
    author, chat, source = data["from"], data["conversation"], data["channelData"]
    tenants = [chat.get("tenantId"), source.get("tenant", {}).get("id")]
    if not any(tenants) or any(value.lower() != tenant for value in [*tenants, author.get("tenantId"), source.get("tenantId"), data["recipient"].get("tenantId")] if value is not None):
        return "Use the same organisation as the bot."
    if author.get("type", "person") != "person" or author.get("role", "user") != "user" or not re.fullmatch(r"29:\S+", author["id"]):
        return OWN_POST
    if edited(data) or attachment(data) or quoted(without_mentions(data), source, data):
        return OWN_POST
    for entity in data.get("entities", []):
        if entity.get("type") == "clientInfo":
            continue
        if entity.get("type") != "mention" or entity.get("mentioned", {}).get("id") != data["recipient"]["id"]:
            return OWN_POST
    for item in data.get("attachments", []):
        if item.get("contentType") != "text/html":
            return OWN_POST
        copy = VisibleText(item["content"])
        if copy.uncertain or copy.text.split() != data["text"].replace("<at>", "").replace("</at>", " ").split():
            return OWN_POST
    return None


def without_mentions(post: dict, *, pairing: bool = False) -> str:
    text = post.get("text", "")
    for entity in post.get("entities", []):
        if not pairing and entity.get("mentioned", {}).get("id") != post["recipient"]["id"]:
            continue
        if entity.get("type") == "mention" and re.fullmatch(r"<at>[^<]*</at>", entity.get("text", "")):
            text = text.replace(entity["text"], "")
    return text.strip()


@dataclass
class Message:
    channel: str
    id: str
    root: str
    writer: str
    written: float
    text: str
    forwarded: bool
    edit: bool
    attachment: bool


def live(data: dict, keys: dict, team: str, general: str) -> Message | None:
    chat, source, author = data.get("conversation", {}), data.get("channelData", {}), data.get("from", {})
    if data.get("type") not in ("message", "messageUpdate") or data.get("channelId") != "msteams" or chat.get("conversationType") != "channel":
        return None
    info = source.get("team", {})
    channel = source.get("channel", {}).get("id")
    if not channel or info.get("id", general) != general or info.get("aadGroupId", team).lower() != team.lower() or not (info.get("id") or info.get("aadGroupId")):
        return None
    writer = author.get("aadObjectId")
    if not writer or author.get("role") == "bot" or author.get("type") == "bot" or author.get("id", "").startswith("28:"):
        return None
    root = source.get("replyChain", {}).get("id") or data.get("replyToId") or data["id"]
    if not data.get("timestamp") or not (data.get("text") or edited(data) or attachment(data)):
        return None
    stamp = datetime.fromisoformat(data["timestamp"])
    if stamp.utcoffset() is None:
        return None
    return Message(channel, data["id"], root, writer.lower(), stamp.timestamp(), without_mentions(data), bool(reason(data, keys["tenant_id"])), edited(data), attachment(data))


def historical(channel: str, item: dict, keys: dict) -> Message | None:
    author = item.get("from") or {}
    user = author.get("user") or {}
    if item.get("messageType") != "message" or item.get("deletedDateTime") or author.get("application") or not user.get("id"):
        return None
    body = item["body"]
    text = body["content"]
    mentions = item.get("mentions", [])
    bots = {str(m["id"]) for m in mentions if (m["mentioned"].get("application") or {}).get("id") == keys["client_id"]}
    uncertain = len(bots) != len(mentions) or user.get("tenantId", keys["tenant_id"]) != keys["tenant_id"] or user.get("userIdentityType", "aadUser") != "aadUser"
    if body["contentType"] == "html":
        copy = VisibleText(text, bots)
        text = copy.text.strip()
        uncertain |= copy.uncertain
    written = datetime.fromisoformat(item["createdDateTime"]).timestamp()
    return Message(
        channel,
        item["id"],
        item.get("replyToId") or item["id"],
        user["id"].lower(),
        written,
        text,
        uncertain or quoted(text, item) or bool(item.get("attachments")),
        bool(item.get("lastEditedDateTime")),
        attachment(item),
    )
