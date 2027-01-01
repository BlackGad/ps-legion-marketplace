# The settings file and the notes of a Legion home.

import sys
from functools import partial
from pathlib import Path

import click

from legion.core import _generated, _settings_io
from legion.core._apply import Plan, Say, Step
from legion.core._home import settings_path
from legion.core._member_mode import (
    FULL_ACCESS,
    MEMBER_MODES,
    MODE_OPTION,
    MemberMode,
    mode_help,
)
from legion.core._plugin import PLUGIN_ROOT

NOTES_TEMPLATE = PLUGIN_ROOT / "skills/legion-personalisation/references/notes-template.md"


def add_home_steps(changes: Plan, home: Path, *, yes: bool, repair: _settings_io.SettingsRepair | None) -> None:
    file = settings_path(home)
    if repair:
        settings = repair.settings
        if repair.kind == "copy":
            accounts = [account.id for account in settings.agents]
            account_list = f"{len(accounts)} {'accounts' if len(accounts) != 1 else 'account'}: {', '.join(accounts)}" if accounts else "no accounts"
            offer = f"Restore the last good settings from {repair.copy_date} ({account_list})"
        elif repair.kind == "unknown":
            offer = f"Remove {repair.reason} and keep the rest of the settings"
        else:
            offer = "Start with new default settings"
        if repair.kind == "copy" or settings.member_mode is None:
            mode = settings.member_mode
            access = mode or f"{FULL_ACCESS} by default"
            if mode is None:
                tool_modes = (settings.tool_options or {}).get("member", {})
                overrides = [f"{tool} has {options[MODE_OPTION]}" for tool, options in tool_modes.items() if MODE_OPTION in options]
                if overrides:
                    access += f" ({', '.join(overrides)})"
            offer += f". Local member access is {access}"
        if repair.original is None:
            line = f"Settings are missing. {offer}."
        else:
            reason = "" if repair.kind == "unknown" else f" ({repair.reason})"
            line = f"Settings are damaged{reason}. {offer}. Keep the damaged file in ~/.legion/backup."
        changes.steps.append(
            Step(
                line,
                "settings",
                file.parent,
                lambda _say: _settings_io.restore(home, repair, member_mode=_ask_member_mode(yes) if repair.kind == "defaults" else None),
                stop_on_failure=True,
            )
        )
    elif not file.is_file():
        changes.steps.append(Step(f"Create settings in {file}", "settings", file.parent, partial(_initialize_settings, home, yes), stop_on_failure=True))
    else:
        changes.notices.append("skip: settings (already done)")
    if file.with_name("notes.md").is_file():
        changes.notices.append("skip: notes (already done)")
    add_notes_step(changes, home)


def add_notes_step(changes: Plan, home: Path) -> None:
    file = settings_path(home)
    notes = file.with_name("notes.md")
    if not notes.is_file():
        changes.steps.append(Step(f"Create notes in {notes}", "notes", file.parent, partial(_initialize_notes, home, notes), needs_yes=False))


def _initialize_settings(home: Path, yes: bool, say: Say) -> str:
    with _settings_io.writer(home, require_existing=False):
        if settings_path(home).is_file():
            say("skip: settings (already done)")
            return "already done"
        settings = _settings_io.load_or_empty(home)
        settings.member_mode = _ask_member_mode(yes)
        _settings_io.save_locked(home, settings)
    return "created"


def _ask_member_mode(yes: bool) -> MemberMode | None:
    if yes or not all(stream is not None and stream.isatty() for stream in [sys.stdin, sys.stdout]):
        click.echo(f"Local members have {FULL_ACCESS}. Change it in Options.")
        return None
    for mode in MEMBER_MODES:
        click.echo(f"{mode}: {mode_help(mode)}")
    return click.prompt("Access for local members", type=click.Choice(MEMBER_MODES, case_sensitive=False), default=FULL_ACCESS)


def _initialize_notes(home: Path, notes: Path, say: Say) -> str:
    with _settings_io.writer(home):
        if notes.is_file():
            say("skip: notes (already done)")
            return "already done"
        _generated.write_generated(notes, NOTES_TEMPLATE.read_text(encoding="utf-8-sig"), executable=False)  # file-ok: Legion's own package
    return "created"
