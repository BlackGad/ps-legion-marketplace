import re
from datetime import datetime
from uuid import UUID

FIELDS = {"type", "id", "timestamp", "localTimestamp", "locale", "serviceUrl", "channelId", "channelData", "from", "recipient", "conversation", "text", "textFormat", "attachments", "entities"}


def plain_code(data: dict, tenant: str, expected: str, since: float) -> bool:
    if data.keys() - FIELDS or data["type"] != "message" or data["channelId"] != "msteams":
        return False
    written = datetime.fromisoformat(data["timestamp"])
    if written.utcoffset() is None or written.timestamp() < since or not data["id"]:
        return False
    author, chat, source = data["from"], data["conversation"], data["channelData"]
    if chat["conversationType"] != "channel" or source.keys() - {"team", "channel", "tenant", "tenantId", "teamsChannelId", "teamsTeamId", "replyChain"}:
        return False
    if author.keys() - {"id", "aadObjectId", "name", "type", "role", "tenantId"} or author.get("type", "person") != "person" or author.get("role", "user") != "user":
        return False
    if not re.fullmatch(r"29:\S+", author["id"]) or not author.get("name"):
        return False
    UUID(author["aadObjectId"])
    UUID(source["team"]["aadGroupId"])
    tenants = [chat.get("tenantId"), source.get("tenant", {}).get("id")]
    if not any(tenants) or any(value.lower() != tenant for value in [*tenants, author.get("tenantId"), source.get("tenantId"), data["recipient"].get("tenantId")] if value is not None):
        return False
    channel = source["channel"]["id"]
    if not channel or source.get("teamsChannelId", channel) != channel or chat["id"] not in (channel, f"{channel};messageid={data['id']}"):
        return False
    if source.get("replyChain", {}).get("id", data["id"]) != data["id"]:
        return False
    if data.get("textFormat", "plain") != "plain" or data["text"].replace(" ", "") != expected or any(entity["type"] != "clientInfo" for entity in data.get("entities", [])):
        return False
    for item in data.get("attachments", []):
        if item.keys() - {"contentType", "content"} or item["contentType"] != "text/html":
            return False
        copy = re.sub(r"</?(?:p|div|span|br)\s*/?>", "", item["content"])
        if copy.replace(" ", "") != expected:
            return False
    return True
