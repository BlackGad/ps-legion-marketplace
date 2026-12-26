# The launcher's receipt for the client it spawned.

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from legion.core._atomic_write import retry_busy
from legion.core._home import (
    check_guardian_id,
    owner_path_safe,
    resolve_directory,
    run_folder,
)
from legion.core._plugin import tool_file

LAUNCH_ID = "LEGION_LAUNCH_ID"
OVERSEER_WINDOW = "LEGION_OVERSEER_WINDOW"
PAIRING = "LEGION_PAIRING"
PAIRING_KIND = "LEGION_PAIRING_KIND"
LAUNCH_ID_PATTERN = re.compile(r"[0-9a-f]{32}")
SHORT_ID = re.compile(r"[0-9a-f]{4}")
MEMBER = "Legion members do not use MCP tools"
REFUSAL = "This chat cannot use that Guardian session. Use the call ID from overseer, or ask the owner which session to start."
REATTACH = "This call ID is not for this launch. Call `overseer({})` to attach to this chat's own session."
OPEN_CHAT_LIMITS = "This chat has no channel, and a waiting letter cannot wake it. Read letters with inbox."
OPEN_CHAT_WAIT = "Legion cannot remind this chat at the end of a turn. Wait for each run you start, and collect it. Legion can show a reminder when you call a Guardian tool again."


@dataclass(frozen=True)
class Pairing:
    kind: str
    channel: str


@dataclass(frozen=True)
class GuardianLaunch:
    tool: str
    account: str
    launch_id: str
    guardian: str
    repo: Path
    channel: str
    channel_kind: str = ""
    pairing: Pairing | None = None
    session_id: str = ""
    thread: str = ""
    open_chat: bool = False
    conversation_id: str = ""
    hook_reported: bool = False  # The start hook of this launch ran and named its conversation.

    @property
    def call_id(self) -> str:
        # Keep the Guardian call ID separate from the internal launch ID.
        if not self.session_id or self.pairing is not None:
            return ""
        suffix = sha256(f"overseer\0{self.launch_id}".encode()).hexdigest()[:32]
        return f"{self.session_id}-{suffix}"


# Either marker alone makes a session a member. The session-start hook needs this without third-party packages.
def is_member(environment: Mapping[str, str]) -> bool:
    return environment.get("LEGION_ROLE", "").lower() == "member" or bool(environment.get("LEGION_TASK"))


def tool_hooks(tool: str) -> dict:
    return json.loads(tool_file(tool, "tool.json").read_bytes())["hooks"]


# A hook rule from the tool's descriptor, such as "turnEnd" or "threadEvidence"; empty when the tool declares none.
def hook_rule(tool: str, name: str) -> list[str]:
    return tool_hooks(tool).get(name) or []


def launch_path(home: Path, launch_id: str) -> Path:
    return run_folder(home) / f"{launch_id}.launch"


def _read_launch(home: Path, launch_id: str, *, strict_io: bool = False) -> dict[str, object]:
    if not LAUNCH_ID_PATTERN.fullmatch(launch_id) or not owner_path_safe(launch_path(home, launch_id), home):
        return {}
    try:
        data = json.loads(retry_busy(lambda: launch_path(home, launch_id).read_text(encoding="utf-8")))
        if isinstance(data, dict) and data.get("launchId") == launch_id:
            return data
    except (FileNotFoundError, ValueError, RecursionError):
        pass
    except OSError:
        if strict_io:
            raise
    return {}


def read_launch_account(home: Path, launch_id: str) -> str:
    if LAUNCH_ID_PATTERN.fullmatch(launch_id) and owner_path_safe(launch_path(home, launch_id), home):
        account = _read_launch(home, launch_id).get("account")
        if isinstance(account, str):
            return account
    return ""


def read_guardian_launch(home: Path, launch_id: str, *, strict_io: bool = False) -> GuardianLaunch | None:
    try:
        data = _read_launch(home, launch_id, strict_io=strict_io)
        tool, account, guardian, repo = (data.get(key) for key in ("tool", "account", "guardian", "repo"))
        if not (isinstance(tool, str) and isinstance(account, str) and isinstance(guardian, str) and isinstance(repo, str)):
            return None
        channel = data.get("channel", "")
        channel_kind = data.get("channelKind", "")
        session_id = data.get("sessionId", "")
        conversation_id = data.get("conversationId", "")
        if not isinstance(conversation_id, str) or (conversation_id and not LAUNCH_ID_PATTERN.fullmatch(conversation_id)):
            return None
        thread = data.get("thread", "")
        if not (tool and account and isinstance(channel, str) and isinstance(channel_kind, str) and isinstance(thread, str)):
            return None
        if not isinstance(session_id, str) or (session_id and not SHORT_ID.fullmatch(session_id)):
            return None
        check_guardian_id(guardian)
        if channel:
            check_guardian_id(channel)
        if channel_kind:
            check_guardian_id(channel_kind)
        pairing = data.get("pairing")
        if pairing is not None:
            if not isinstance(pairing, list) or len(pairing) != 2 or not all(isinstance(value, str) for value in pairing):
                return None
            for value in pairing:
                check_guardian_id(value)
        repo = Path(repo)
        if repo.is_absolute():
            return GuardianLaunch(
                tool,
                account,
                launch_id,
                guardian,
                resolve_directory(repo),
                channel,
                channel_kind,
                Pairing(pairing[0], pairing[1]) if pairing else None,
                session_id,
                thread,
                conversation_id=conversation_id,
                hook_reported=data.get("hookReported") is True,
            )
    except (ValueError, TypeError):
        pass
    except OSError:
        if strict_io:
            raise
    return None


def session_launches(home: Path, *, strict_io: bool = False) -> Iterator[GuardianLaunch]:
    failure: OSError | None = None
    if owner_path_safe(run_folder(home), home):
        for path in run_folder(home).glob("*.launch"):
            try:
                launch = read_guardian_launch(home, path.stem, strict_io=strict_io)
            except OSError as error:
                if failure is None:
                    failure = error
                continue
            if launch is not None and launch.session_id:
                yield launch
    if failure is not None:
        raise failure
