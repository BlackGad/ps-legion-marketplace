from importlib import import_module
from pathlib import Path

from channels._contract import Channel

_FOUND = [import_module(f"channels.{path.stem}").CHANNEL for path in Path(__file__).parent.glob("[!_]*.py")]
CHANNELS: dict[str, Channel] = {item.id: item for item in sorted(_FOUND, key=lambda item: item.name, reverse=True)}
