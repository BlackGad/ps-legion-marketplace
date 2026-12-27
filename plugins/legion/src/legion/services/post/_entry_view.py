import json
import sqlite3

from legion.services.post._saved_topic import SavedTopic
from legion.services.post._topic_data import Command, Entry, Result

FAILURE_TEXT = {
    "expired": "Delivery time expired",
    "command_unsupported": "The channel cannot carry this command",
    "topic_stopped": "The topic stopped",
    "topic_changed": "The topic changed",
    "message_unsupported": "The channel cannot carry this message",
    "interrupted": "The connection ended during delivery",
    "pairing_changed": "The pairing changed",
    "discarded": "The owner deleted it from the Inbox",
    "replaced": "Replaced by a newer one",
    "resent": "Sent again",
    "unavailable": "The channel is unavailable",
    "unsupported": "The channel does not support this entry",
    "too_large": "The entry exceeds the channel's size limit",
    "rejected": "The channel rejected the entry",
}


def read_result(row: sqlite3.Row) -> Result | None:
    if row["outcome"] == "pending":
        return None
    details = json.loads(row["result_data"]) if row["result_data"] is not None else {}
    return Result.model_validate(details | {"status": row["outcome"]})


def failure(row: sqlite3.Row, result: Result | None) -> str | None:
    code = row["superseded"] or row["failure_code"]
    if code is None and row["settled"] is not None and result is not None:
        code = result.reason
    return FAILURE_TEXT.get(code) if code is not None else None


def view(row: sqlite3.Row, topic: SavedTopic | None) -> Entry:
    kind = row["kind"] if row["kind"] in {"command", "reaction"} else "message"
    command = Command.model_validate_json(row["command"]) if kind == "command" else None
    result = read_result(row)
    message = row["provider_id"] if row["kind"] in {"reaction", "reply"} else None
    return Entry(
        id=row["id"],
        topic=row["topic"] or None,
        kind=kind,
        message=message or row["reacts_to"],
        emoji=row["emoji"],
        provider_topic=row["provider_id"] if command is not None else topic.provider_id if topic is not None else None,
        command=command,
        sender_session=row["session"],
        result=result,
        failure=failure(row, result),
        at=row["settled"],
    )
