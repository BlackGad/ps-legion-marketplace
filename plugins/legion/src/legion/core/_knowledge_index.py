import re
from pathlib import Path

from legion.core._home import home_path, settings_path
from legion.core._plugin import PLUGIN_ROOT
from legion.core._text import read_json
from legion.core._validate import personalisation_data, read_text


BASELINE_BUNDLE = Path("skills/legion-knowledge/baseline/docs/knowledge/legion-baseline/checkpoint.json")
BASELINE_RECORD = ".legion-baseline.json"
CHECKPOINT_ID = re.compile(r"sha256:([0-9a-f]{12})[0-9a-f]{52}")


# The hub path when the owner turned knowledge on and the hub folder exists; anything unreadable counts as off.
def knowledge_hub(configured_home: str | None) -> Path | None:
    try:
        home = Path(configured_home) if configured_home else Path.home()
        settings = personalisation_data(read_text(settings_path(home))).data
        if not isinstance(settings, dict) or settings.get("knowledgeEnabled") is not True:
            return None
        pointer = read_json(home / ".config" / "llm-wiki" / "config.json")
        value = pointer.get("hub_path") or pointer.get("resolved_path") or "~/.legion/knowledge"
        hub = home_path(str(value), home)
        return hub if hub.is_dir() else None
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        return None


# An unreadable bundle says nothing.
def baseline_notice(hub: Path) -> str | None:
    try:
        shipped = read_json(PLUGIN_ROOT / BASELINE_BUNDLE).get("checkpoint_id")
    except (OSError, ValueError, TypeError):
        return None
    match = CHECKPOINT_ID.fullmatch(shipped) if isinstance(shipped, str) else None
    if match is None or shipped == _imported_baseline(hub):
        return None
    return f'Legion baseline {match[1]} (shipped lessons and methods) is not imported; follow legion-knowledge "Baseline".'


def _imported_baseline(hub: Path) -> str | None:
    try:
        record = read_json(hub / BASELINE_RECORD)
        checkpoint_id = record.get("checkpointId")
        if not isinstance(checkpoint_id, str) or (match := CHECKPOINT_ID.fullmatch(checkpoint_id)) is None:
            return None
        topic = f"legion-baseline-{match[1]}"
        path = hub / "topics" / topic
        if record.get("topic") == topic and path.is_dir() and not (path.is_symlink() or path.is_junction()):
            return checkpoint_id
    except (OSError, ValueError, TypeError):
        pass
    return None
