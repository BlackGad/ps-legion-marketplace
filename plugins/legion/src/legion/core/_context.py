# Build and store overseer context without importing any service or client.

import json
import re
import shutil
import time
from contextlib import suppress
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import guardian_profile, owner_path_safe, run_folder
from legion.core._knowledge_index import hub_block, knowledge_hub
from legion.core._launch_record import LAUNCH_ID_PATTERN, GuardianLaunch, launch_path
from legion.core._pack import ContextPack, build_pack


def guardian_text(home: Path, launch: GuardianLaunch, pairing: str = "", pairing_kind: str = "") -> str:
    if launch.channel:
        channel = f"Connected channel: {launch.channel}."
    elif launch.lease.tool == "claude" and all(re.fullmatch(r"[a-z][a-z0-9-]*", value) for value in (pairing, pairing_kind)):
        if pairing_kind == "telegram":
            channel = f"Pairing channel {pairing}. Ask the owner to message the bot and approve access with /telegram:access."
        else:
            channel = f"Pairing channel {pairing}. Use legion-{pairing_kind} to finish pairing."
    else:
        channel = "Console only: no channel connected."
    return f"You are Guardian {launch.guardian}; profile: {guardian_profile(home, launch.guardian)}\n{channel}"


def overseer_pack(home: Path, launch: GuardianLaunch, pairing: str = "", pairing_kind: str = "") -> ContextPack:
    repo = launch.repo
    # Setup puts an inner Git repository here in Private mode. The hook does not run Git.
    inner_git = repo / ".legion/.git"
    mode = "Private" if owner_path_safe(inner_git, repo) and inner_git.exists() else "Shared"
    hub = knowledge_hub(str(home))
    session = f"Overseer lease: {launch.lease.tool}/{launch.lease.account}.\n{guardian_text(home, launch, pairing, pairing_kind)}"
    return build_pack(
        home,
        repo,
        mode=mode,
        role="overseer",
        tool=launch.lease.tool,
        guardian=launch.guardian,
        channel=launch.channel_kind or None,
        session=session,
        knowledge=hub_block(hub).text if hub is not None else "",
    )


def deliver_pack(home: Path, launch: GuardianLaunch, pairing: str = "", pairing_kind: str = "") -> str:
    launch_id = launch.lease.launch_id
    if not LAUNCH_ID_PATTERN.fullmatch(launch_id):
        raise ValueError("invalid context launch ID")
    folder = launch_path(home.absolute(), launch_id).with_suffix(".context")
    path = folder / "pack.md"
    state = folder / "state.json"
    if any(char in str(path) for char in "\r\n") or not all(owner_path_safe(file, home) for file in (path, state)):
        raise ValueError("unsafe context pack path")
    pack = overseer_pack(home, launch, pairing, pairing_kind)
    atomic_write_bytes(path, pack.text.encode("utf-8"), keep_mode=False)
    record = json.dumps({"read_at": time.time(), "owner": pack.fingerprints}, separators=(",", ":"))
    atomic_write_bytes(state, (record + "\n").encode("utf-8"), keep_mode=False)
    return f"legion: read {path} now, in full. It replaces any earlier Legion context. If you were about to end your turn, end it again after reading."


def clean_context_folders(home: Path) -> None:
    root = run_folder(home)
    if not owner_path_safe(root, home):
        return
    with suppress(OSError):
        for folder in root.glob("*.context"):
            if not LAUNCH_ID_PATTERN.fullmatch(folder.stem) or not owner_path_safe(folder, home) or not folder.is_dir():
                continue
            try:
                folder.with_suffix(".launch").lstat()
            except FileNotFoundError:
                with suppress(OSError):
                    shutil.rmtree(folder)
            except OSError:
                continue  # An unreadable receipt may still belong to a live launch.
