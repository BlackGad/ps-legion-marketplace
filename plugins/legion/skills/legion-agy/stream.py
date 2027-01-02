import json
from collections.abc import Callable, Iterable, Sequence
from itertools import pairwise
from typing import IO, Self

from legion.core._limit_hit import Hit
from legion.services.limits.limit_probes._shared import object_fields


ACTIONS = {
    "run_command": "run a command",
    "command": "run a command",
    "write_to_file": "write a file",
    "write_file": "write a file",
    "read_file": "read a file",
    "mcp": "call an MCP tool",
    "read_url": "read a URL",
    "execute_url": "execute a URL",
}


class OutputStream:
    @classmethod
    def for_arguments(cls, arguments: Sequence[str]) -> Self | None:
        streaming = "--output-format=stream-json" in arguments or ("--output-format", "stream-json") in pairwise(arguments)
        return cls() if streaming else None

    def __init__(self, _on_hit: Callable[[Hit], None] | None = None) -> None:
        self.result: str | None = None
        self.session_id: str | None = None
        self._restricted = False
        self._denied: set[str] = set()

    @property
    def notice(self) -> str | None:
        sentences = []
        if self._restricted:
            sentences.append("Your organisation's Antigravity rules limited this task.")
        if self._denied:
            actions = ", ".join(dict.fromkeys(action for action in (*ACTIONS.values(), "perform an action") if action in self._denied))
            sentences.append(f"Not allowed in this task: {actions}.")
        return " ".join(sentences) or None

    def _deny(self, name: object) -> None:
        self._denied.add(ACTIONS.get(name, "perform an action") if isinstance(name, str) else "perform an action")

    def read(self, stream: Iterable[bytes], sink: IO[bytes] | None = None) -> None:
        for line in stream:
            try:
                message = object_fields(json.loads(line))
            except (UnicodeError, ValueError, RecursionError):
                if sink is not None and not line.lstrip().startswith(b"{"):
                    sink.write(line)
                    sink.flush()
                continue
            event = message.get("event")
            if event == "init":
                init = object_fields(message.get("init"))
                self._restricted |= init.get("permission_mode") == "proceed-in-sandbox"
                session = message.get("conversation_id")
                if isinstance(session, str):
                    self.session_id = session
            elif event == "step_update":
                step = object_fields(message.get("step_update"))
                tool = object_fields(step.get("tool_info"))
                error = object_fields(tool.get("error")).get("message")
                if step.get("step_type") == "tool" and step.get("state") == "ERROR" and isinstance(error, str) and error.startswith("permission check failed"):
                    self._deny(step.get("tool_name") or tool.get("name"))
            elif event == "result":
                result = object_fields(message.get("result"))
                session, response = result.get("conversation_id"), result.get("response")
                if isinstance(session, str):
                    self.session_id = session
                if isinstance(response, str):
                    self.result = response
                denied = result.get("denied_actions")
                if isinstance(denied, list):
                    for action in denied:
                        self._deny(object_fields(action).get("action"))
