import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser

NEW_POST = "Write the code as a new post in General."
OWN_POST = "Write the code yourself without quotes, forwards or attachments."

VOID = ("br", "hr", "img")
BLOCKS = ("p", "div", "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "codeblock")


class VisibleText(HTMLParser):
    image = False
    emoji_images = 0
    text = ""
    uncertain = False

    def __init__(self, markup: str, bots: set[str], *, live: bool = False) -> None:
        super().__init__()
        self.bots = bots
        self.live = live
        self.tags: list[tuple[str, int, str | None]] = []
        self.feed(markup)
        # close() can discard a trailing partial tag without reporting an error.
        self.uncertain |= bool(self.tags) or "<" in self.rawdata or "<!" in markup or "<?" in markup
        self.close()
        self.text = self.text.strip()

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attributes = dict(attrs)
        mention = None
        if tag in BLOCKS or tag == "br":
            if self.text and (tag == "br" or not self.text.endswith("\n")):
                self.text += "\n"
        elif tag == "img" and not (attributes.get("itemtype") or "").endswith("/Emoji"):
            self.image = True
        elif tag in ("emoji", "img"):
            if tag == "img":
                self.emoji_images += 1
            alt = attributes.get("alt") or ""
            if alt.isascii() or any(char.isalpha() for char in alt):
                self.uncertain = True
            else:
                self.text += alt
        elif tag == "at":
            mention = attributes.get("id") or ""
        elif tag == "span" and attributes.get("itemtype") == "http://schema.skype.com/Mention":
            mention = attributes.get("itemid") or ""
        elif tag not in ("span", "b", "strong", "i", "em", "u", "s", "a", "code", "pre", "sub", "sup"):
            self.uncertain = True
        if tag not in VOID:
            self.tags.append((tag, len(self.text), mention))

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID:
            return
        if not self.tags or self.tags[-1][0] != tag:
            self.uncertain = True
            return
        _, start, mention = self.tags.pop()
        if mention is not None:
            # Live entities identify mentions by label, Graph identifies them by ID.
            label = f"<at>{self.text[start:]}</at>"
            key = label if self.live else mention
            if key in self.bots:
                self.text = self.text[:start]
            else:
                self.uncertain = True
                if self.live:
                    self.text = self.text[:start] + label
            self.text += " "
        if tag in BLOCKS and self.text and not self.text.endswith("\n"):
            self.text += "\n"

    def handle_data(self, data: str) -> None:
        self.text += data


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


def mentions(post: dict, *, pairing: bool = False) -> set[str]:
    bot = (post.get("recipient") or {}).get("id")
    labels = set()
    for entity in post.get("entities") or []:
        if not pairing and (not bot or (entity.get("mentioned") or {}).get("id") != bot):
            continue
        if entity.get("type") == "mention" and re.fullmatch(r"<at>[^<]*</at>", entity.get("text") or ""):
            labels.add(entity["text"])
    return labels


def without_mentions(post: dict, *, pairing: bool = False) -> str:
    text = post.get("text") or ""
    for label in mentions(post, pairing=pairing):
        text = text.replace(label, "")
    return text.strip()


def attachments(post: dict, *, live: bool = False) -> tuple[bool, bool, str]:
    """Return attachment and uncertainty flags and the visible text."""
    copies = []
    images = 0
    uncertain = False
    for item in post.get("attachments") or []:
        kind = item.get("contentType")
        if kind in ("messageReference", "forwardedMessageReference"):
            uncertain = True
        elif live and kind == "image/*":
            images += 1
        elif kind == "text/html" and not any(item.get(key) for key in ("contentUrl", "thumbnailUrl", "url", "name")):
            markup = item.get("content")
            if isinstance(markup, str) and markup.strip():
                copies.append(VisibleText(markup, mentions(post), live=True))
            elif live:
                uncertain = True
            else:
                return True, True, ""
        else:
            return True, True, ""

    if not copies:
        return bool(images), True, without_mentions(post) if live else ""
    body = copies[0]
    # A standard emoji can have its own image attachment. Extra images are pictures.
    extra_images = images > body.emoji_images or (images > 0 and len(copies) != 1)
    attached = extra_images or any(copy.image for copy in copies)
    return attached, uncertain or len(copies) != 1 or body.uncertain, body.text


def quoted(text: str, *sources: dict) -> bool:
    return bool(re.search(r"(?im)^\s*>|<\s*(?:q|quoted|blockquote)\b", text)) or any(
        part.get(key) for part in sources for key in ("onBehalfOf", "forwarded", "isForwarded", "forwardedMessage", "forwardedMessageReference", "quote", "messageReference")
    )


def reason(data: dict, tenant: str, text: str) -> str | None:
    author, chat, source = data["from"], data["conversation"], data["channelData"]
    recipient = data.get("recipient") or {}
    tenants = [chat.get("tenantId"), (source.get("tenant") or {}).get("id")]
    if not any(tenants) or any(value.lower() != tenant for value in [*tenants, author.get("tenantId"), source.get("tenantId"), recipient.get("tenantId")] if value is not None):
        return "Use the same organisation as the bot."
    if author.get("type", "person") != "person" or author.get("role", "user") != "user" or not re.fullmatch(r"29:\S+", author.get("id") or ""):
        return OWN_POST
    if not recipient.get("id") or edited(data) or quoted(text, source, data):
        return OWN_POST
    for entity in data.get("entities") or []:
        if entity.get("type") == "clientInfo":
            continue
        if entity.get("type") != "mention" or (entity.get("mentioned") or {}).get("id") != recipient["id"]:
            return OWN_POST
    return None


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
    chat, source, author = data.get("conversation") or {}, data.get("channelData") or {}, data.get("from") or {}
    if data.get("type") not in ("message", "messageUpdate") or data.get("channelId") != "msteams" or chat.get("conversationType") != "channel":
        return None
    info = source.get("team") or {}
    channel = (source.get("channel") or {}).get("id")
    if not isinstance(channel, str) or not channel or info.get("id", general) != general or (info.get("aadGroupId") or team).lower() != team.lower() or not (info.get("id") or info.get("aadGroupId")):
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
    attached, uncertain, text = attachments(data, live=True)
    if subject := data.get("subject"):
        text = (subject + "\n" + text).strip()
    forwarded = uncertain or bool(reason(data, keys["tenant_id"], text))
    return Message(channel, data["id"], root, writer.lower(), stamp.timestamp(), text, forwarded, edited(data), attached)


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
    uncertain |= bool(item.get("attachments"))
    if body.get("contentType") == "html":
        copy = VisibleText(text, bots)
        text = copy.text
        uncertain |= copy.uncertain
        attached |= copy.image
    elif body.get("contentType") != "text":
        uncertain = True
    if subject := item.get("subject"):
        text = (subject + "\n" + text).strip()
    written = datetime.fromisoformat(item["createdDateTime"]).timestamp()
    return Message(
        channel,
        item["id"],
        item.get("replyToId") or item["id"],
        user["id"].lower(),
        written,
        text,
        uncertain or quoted(text, item),
        bool(item.get("lastEditedDateTime")),
        attached,
    )
