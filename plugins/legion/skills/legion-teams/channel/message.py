import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser

NEW_POST = "Write the code as a new post in General."
OWN_POST = "Write the code yourself without quotes, forwards or attachments."

BLOCKS = ("p", "div", "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "codeblock")


class VisibleText(HTMLParser):
    image = False
    emoji_images = 0
    text = ""
    without_emoji = ""
    uncertain = False

    def __init__(self, markup: str, bot_mentions: set[str] | None = None, *, live_mentions: list[str] | None = None) -> None:
        super().__init__()
        self.bot_mentions = bot_mentions
        self.live_mentions = live_mentions or []
        self.spans: list[tuple[int, int] | None] = []
        self.skip = False
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attributes = dict(attrs)
        if tag in BLOCKS or tag == "br":
            if self.text and (tag == "br" or not self.text.endswith("\n")):
                self.text += "\n"
        elif tag == "img" and not (attributes.get("itemtype") or "").endswith("/Emoji"):
            self.image = True
        elif tag in ("emoji", "img"):
            if tag == "img":
                self.emoji_images += 1
            alt = attributes.get("alt") or ""
            self.text += alt
            # A missing emoji must never explain extra words in the copy.
            if alt.isascii() or any(char.isalpha() for char in alt):
                self.without_emoji += alt
        elif tag == "span" and self.live_mentions:
            mention = attributes.get("itemtype") == "http://schema.skype.com/Mention"
            self.spans.append((len(self.text), len(self.without_emoji)) if mention else None)
        elif tag == "at":
            if self.bot_mentions is None:
                self.handle_data("<at>")
            self.skip = self.bot_mentions is not None and attributes.get("id") in self.bot_mentions
            if self.bot_mentions is not None and not self.skip:
                self.uncertain = True
        elif tag not in ("span", "b", "strong", "i", "em", "u", "s", "a", "code", "pre", "sub", "sup"):
            self.uncertain = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "span" and self.spans:
            span = self.spans.pop()
            if span is not None:
                start, plain = span
                mention = f"<at>{self.text[start:]}</at>"
                if mention in self.live_mentions:
                    self.text = self.text[:start] + mention + " "
                    self.without_emoji = self.without_emoji[:plain] + mention
        if tag in BLOCKS and self.text and not self.text.endswith("\n"):
            self.text += "\n"
        if tag == "at":
            self.skip = False
            if self.bot_mentions is None:
                self.handle_data("</at>")
            self.text += " "

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.text += data
            self.without_emoji += data


def new_post(data: dict) -> bool:
    chat, source = data["conversation"], data["channelData"]
    channel, message = source["channel"]["id"], data["id"]
    if data["type"] != "message" or data["channelId"] != "msteams" or chat["conversationType"] != "channel" or not channel or not message:
        return False
    if chat["id"] not in (channel, f"{channel};messageid={message}") or data.get("replyToId", message) != message or (source.get("replyChain") or {}).get("id", message) != message:
        return False
    return source.get("teamsChannelId", channel) == channel and source["team"].get("id", channel) == channel and source.get("teamsTeamId", channel) == channel


def edited(data: dict) -> bool:
    return bool(data["type"] == "messageUpdate" or data["channelData"].get("eventType") == "editMessage" or data.get("edited") or data.get("editedTimestamp"))


def attachments(data: dict, *, live_post: bool = False) -> tuple[bool, bool, str | None]:
    """Return attachment and uncertainty flags, plus a matching live copy."""
    uncertain = False
    images = copies = emojis = 0
    matched = None
    text = "".join((data.get("text") or "").split())
    mentions = [entity.get("text") or "" for entity in data.get("entities") or [] if entity.get("type") == "mention"] if live_post else []
    for item in data.get("attachments") or []:
        if item.get("contentType") in ("messageReference", "forwardedMessageReference"):
            uncertain = True
            continue
        if live_post and item.get("contentType") == "image/*":
            images += 1
            continue
        if item.get("contentType") != "text/html" or not isinstance(item.get("content"), str) or any(item.get(key) for key in ("contentUrl", "thumbnailUrl", "url", "name")):
            return True, True, None
        copy = VisibleText(item["content"], live_mentions=mentions)
        if copy.image:
            return True, True, None
        copies += 1
        emojis = copy.emoji_images
        uncertain |= copy.uncertain
        if text == "".join(copy.text.split()) or (live_post and text == "".join(copy.without_emoji.split())):
            matched = copy.text
        else:
            uncertain = True
    if images and (copies != 1 or images > emojis):
        return True, True, None
    return False, uncertain, matched if copies == 1 else None


def quoted(text: str, *sources: dict) -> bool:
    return bool(re.search(r"(?im)^\s*>|<\s*(?:q|quoted|blockquote)\b", text)) or any(
        part.get(key) for part in sources for key in ("onBehalfOf", "forwarded", "isForwarded", "forwardedMessage", "forwardedMessageReference", "quote", "messageReference")
    )


def reason(data: dict, tenant: str, *, pairing: bool = False) -> str | None:
    author, chat, source = data["from"], data["conversation"], data["channelData"]
    recipient = data.get("recipient") or {}
    tenants = [chat.get("tenantId"), (source.get("tenant") or {}).get("id")]
    if not any(tenants) or any(value.lower() != tenant for value in [*tenants, author.get("tenantId"), source.get("tenantId"), recipient.get("tenantId")] if value is not None):
        return "Use the same organisation as the bot."
    if author.get("type", "person") != "person" or author.get("role", "user") != "user" or not re.fullmatch(r"29:\S+", author.get("id") or ""):
        return OWN_POST
    if not recipient.get("id") or (pairing and edited(data)) or quoted(without_mentions(data), source, data):
        return OWN_POST
    for entity in data.get("entities") or []:
        if entity.get("type") == "clientInfo":
            continue
        if entity.get("type") != "mention" or (entity.get("mentioned") or {}).get("id") != recipient["id"]:
            return OWN_POST
    return None


def without_mentions(post: dict, *, pairing: bool = False) -> str:
    text = post.get("text") or ""
    bot = (post.get("recipient") or {}).get("id")
    for entity in post.get("entities") or []:
        if not pairing and (not bot or (entity.get("mentioned") or {}).get("id") != bot):
            continue
        if entity.get("type") == "mention" and re.fullmatch(r"<at>[^<]*</at>", entity.get("text") or ""):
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


def paired_team(source: dict, team: str, general: str) -> bool:
    info = source.get("team") or {}
    group = info.get("aadGroupId")
    return bool(info.get("id") or group) and info.get("id", general) == general and (not group or group.lower() == team.lower())


def live(data: dict, keys: dict, team: str, general: str) -> Message | None:
    chat, source, author = data.get("conversation") or {}, data.get("channelData") or {}, data.get("from") or {}
    if data.get("type") not in ("message", "messageUpdate") or data.get("channelId") != "msteams" or chat.get("conversationType") != "channel":
        return None
    channel = (source.get("channel") or {}).get("id")
    if not isinstance(channel, str) or not channel or not paired_team(source, team, general):
        return None
    writer = author.get("aadObjectId")
    if not writer or author.get("role") == "bot" or author.get("type") == "bot" or (author.get("id") or "").startswith("28:"):
        return None
    if not data.get("timestamp") or not data.get("id"):
        return None
    root = (source.get("replyChain") or {}).get("id")
    if not root:
        match = re.search(r";messageid=([0-9]+)(?:;|$)", chat.get("id") or "")
        reply = data.get("replyToId") or ""
        root = match[1] if match else reply
        if not root.isdecimal():
            root = data["id"]
    stamp = datetime.fromisoformat(data["timestamp"])
    if stamp.utcoffset() is None:
        return None
    attached, uncertain, copy = attachments(data, live_post=True)
    text = without_mentions(data if copy is None else data | {"text": copy})
    return Message(channel, data["id"], root, writer.lower(), stamp.timestamp(), text, uncertain or bool(reason(data, keys["tenant_id"])) or quoted(text), edited(data), attached)


def historical(channel: str, item: dict, keys: dict) -> Message | None:
    author = item.get("from") or {}
    user = author.get("user") or {}
    if not item.get("id") or not item.get("createdDateTime") or item.get("messageType") != "message" or item.get("deletedDateTime") or author.get("application") or not user.get("id"):
        return None
    body = item.get("body") or {}
    text = body.get("content") or ""
    if not isinstance(text, str):
        return None
    mentions = item.get("mentions") or []
    bots = {str(m["id"]) for m in mentions if m.get("id") is not None and ((m.get("mentioned") or {}).get("application") or {}).get("id") == keys["client_id"]}
    uncertain = len(bots) != len(mentions) or user.get("tenantId", keys["tenant_id"]) != keys["tenant_id"] or user.get("userIdentityType", "aadUser") != "aadUser"
    attached, _, _ = attachments(item)
    if body.get("contentType") == "html":
        copy = VisibleText(text, bots)
        text = copy.text.strip()
        uncertain |= copy.uncertain
        attached |= copy.image
    elif body.get("contentType") != "text":
        uncertain = True
    if subject := item.get("subject"):
        text = (subject + "\n" + text).strip()
    written = datetime.fromisoformat(item.get("lastEditedDateTime") or item["createdDateTime"]).timestamp()
    return Message(
        channel,
        item["id"],
        item.get("replyToId") or item["id"],
        user["id"].lower(),
        written,
        text,
        uncertain or quoted(text, item) or bool(item.get("attachments")),
        bool(item.get("lastEditedDateTime")),
        attached,
    )
