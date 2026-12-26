import re
from html.parser import HTMLParser

NEW_POST = "Write the code as a new post in General."
OWN_POST = "Write the code yourself without quotes, forwards or attachments."


class VisibleText(HTMLParser):
    text = ""
    quoted = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("blockquote", "q"):
            self.quoted = True

    def handle_data(self, data: str) -> None:
        self.text += data


def reason(data: dict, tenant: str) -> str | None:
    author, chat, source = data["from"], data["conversation"], data["channelData"]
    channel, message = source["channel"]["id"], data["id"]
    if data["type"] != "message" or data["channelId"] != "msteams" or chat["conversationType"] != "channel" or not channel or not message:
        return NEW_POST
    if chat["id"] not in (channel, f"{channel};messageid={message}") or data.get("replyToId", message) != message or source.get("replyChain", {}).get("id", message) != message:
        return NEW_POST
    if source.get("teamsChannelId", channel) != channel or source["team"].get("id", channel) != channel or source.get("teamsTeamId", channel) != channel:
        return NEW_POST
    tenants = [chat.get("tenantId"), source.get("tenant", {}).get("id")]
    if not any(tenants) or any(value.lower() != tenant for value in [*tenants, author.get("tenantId"), source.get("tenantId"), data["recipient"].get("tenantId")] if value is not None):
        return "Use the same organisation as the bot."
    if author.get("type", "person") != "person" or author.get("role", "user") != "user" or not re.fullmatch(r"29:\S+", author["id"]):
        return OWN_POST
    if any(part.get(key) for part in (source, data) for key in ("onBehalfOf", "forwarded", "isForwarded", "forwardedMessage", "quote")):
        return OWN_POST
    for entity in data.get("entities", []):
        if entity.get("type") in ("messageReference", "forwardedMessage", "quote") or (entity.get("type") == "mention" and entity.get("mentioned", {}).get("id") != data["recipient"]["id"]):
            return OWN_POST
    for item in data.get("attachments", []):
        if item["contentType"] != "text/html":
            return OWN_POST
        copy = VisibleText()
        copy.feed(item["content"])
        copy.close()
        if copy.quoted or "".join(copy.text.split()) != "".join(data["text"].replace("<at>", "").replace("</at>", "").split()):
            return OWN_POST
    return None
