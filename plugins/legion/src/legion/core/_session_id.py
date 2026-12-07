import re

# A session or thread id as the tools print it, such as "session id: <uuid>" or {"session_id": "<uuid>"}.
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
SESSION_ID = re.compile(rf'(?:session|thread)[ _-]?id\W{{1,4}}({UUID})(?=$|[\s",}}])', re.IGNORECASE)


def valid_session_id(value: str) -> bool:
    return re.fullmatch(UUID, value, re.IGNORECASE) is not None


def reported_session_id(text: str) -> str | None:
    ids = SESSION_ID.findall(text)
    return ids[-1].lower() if ids else None
