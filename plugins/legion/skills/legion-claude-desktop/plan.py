import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

BUNDLE = "com.anthropic.claudefordesktop"
PROMPT = (
    "Continue as the overseer. Load legion-claude-desktop. Call Legion bind_overseer with code {code}, "
    "then read context and the takeover brief. On retry, call bind_overseer again with the same code. "
    "If binding is refused, stop and tell me to run Legion again."
)
MISSING = "Claude Desktop could not be found. Install it and make it the default app for Claude links."


def _windows_handler() -> str:
    if sys.platform != "win32":
        return ""
    name = ctypes.create_unicode_buffer(1024)
    size = ctypes.c_ulong(len(name))
    # ASSOCF_IS_PROTOCOL, ASSOCSTR_FRIENDLYAPPNAME
    result = ctypes.WinDLL("shlwapi").AssocQueryStringW(0x1000, 4, "claude", None, name, ctypes.byref(size))
    return name.value if result == 0 else ""


def _system_call(words: list[str]) -> str:
    # The opener can include the code in its diagnostics. Keep all of them private.
    result = subprocess.run(words, capture_output=True, text=True, timeout=10, check=False)  # noqa: S603 - Fixed platform opener and encoded URI.
    if result.returncode:
        raise OSError("Desktop system call failed.")
    return result.stdout.strip()


def check_install() -> str | None:
    try:
        if sys.platform == "win32" and _windows_handler().casefold() in {"claude", "claude desktop"}:
            return None
        if sys.platform == "darwin":
            script = f'ObjC.import("AppKit"); Boolean($.NSWorkspace.sharedWorkspace.URLForApplicationWithBundleIdentifier("{BUNDLE}").absoluteString.js)'
            if _system_call(["osascript", "-l", "JavaScript", "-e", script]) == "true":
                return None
        if sys.platform == "linux" and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) and shutil.which("gio"):
            if _system_call(["xdg-mime", "query", "default", "x-scheme-handler/claude"]) == "com.anthropic.Claude.desktop":
                return None
    except (OSError, subprocess.TimeoutExpired):
        pass
    return MISSING


def open_session(repo: Path, code: str) -> None:
    uri = f"claude://code/new?folder={quote(str(repo), safe='')}&q={quote(PROMPT.format(code=code), safe='')}"
    try:
        if sys.platform == "win32":
            os.startfile(uri)  # noqa: S606 - ShellExecute opens the fixed URI scheme without command parsing.
        else:
            _system_call(["open", "-b", BUNDLE, uri] if sys.platform == "darwin" else ["gio", "open", uri])
    except (OSError, subprocess.TimeoutExpired):
        raise OSError("the Claude link handler failed") from None
