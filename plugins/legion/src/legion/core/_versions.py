import json
import re
from collections.abc import Mapping
from pathlib import Path

from legion.core._home import is_reparse, owner_path_safe
from legion.core._plugin import tool_file
from legion.core._skill_limits import load_skill


_VERSION = re.compile(r"([0-9]+)(?:\.([0-9]+))?(?:\.([0-9]+))?(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?")


def version_key(text: str) -> tuple[tuple[int, ...], bool, tuple[tuple[bool, int, str], ...]]:
    match = _VERSION.fullmatch(text)
    if match is None:
        raise ValueError("Invalid semantic version")
    numbers = tuple(int(part or 0) for part in match.groups()[:3])
    if any(number > 2147483647 for number in numbers):
        raise ValueError("Version component exceeds Int32")
    prerelease = match[4]
    labels = []
    for part in prerelease.split(".") if prerelease else []:
        digits = part.isascii() and part.isdigit()
        if digits and len(part) > 1 and part.startswith("0"):
            raise ValueError("Numeric prerelease label has a leading zero")
        # SemanticVersion compares a label numerically only when Int32.TryParse succeeds.
        numeric = digits and int(part) <= 2147483647
        labels.append((not numeric, int(part) if numeric else 0, "" if numeric else part))
    return numbers, prerelease is None, tuple(labels)


def manifest_version(text: str) -> str:
    manifest = json.loads(text)
    if not isinstance(manifest, dict) or manifest.get("name") != "legion" or not isinstance(manifest.get("version"), str):
        raise ValueError("Invalid legion manifest")
    version = manifest["version"]
    version_key(version)
    return version


def loaded_skills_version(tool: str, environment: Mapping[str, str]) -> str:
    try:
        plugin = json.loads(tool_file(tool, "tool.json").read_bytes())["plugin"]
        if not isinstance(plugin, dict):
            return ""
        value = environment.get(plugin.get("rootEnv", ""))
        if not value:
            return ""
        root = Path(value)
        if not root.is_absolute() or is_reparse(root):
            return ""
        manifest = root / plugin.get("manifestPath", "plugin.json")
        if not manifest.is_file() and (fallback := getattr(load_skill(tool, "plan.py"), "FALLBACK_MANIFEST", None)):
            manifest = root / fallback
        if owner_path_safe(manifest, root):
            return manifest_version(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return ""
