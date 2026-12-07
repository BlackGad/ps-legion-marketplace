from collections.abc import Callable
from datetime import UTC, datetime, tzinfo

from legion.core._limit_hit import Hit, stderr_hit
from legion.core._settings_models import Agent
from legion.services.limits._models import limit_reached_line


class HitWatch:
    def __init__(self, agent: Agent, on_hit: Callable[[str, bool], None] | None, *, zone: tzinfo | None = None) -> None:
        self.agent, self.on_hit, self.zone = agent, on_hit, zone
        self.candidate: Hit | None = None

    # Codex prints quoted text and command output on stderr too, so its line counts only if it is the last one
    # the process printed; finish() confirms it.
    def stderr(self, line: bytes) -> None:
        text = line.decode("utf-8", errors="replace")
        if not text.strip():
            return
        hit = stderr_hit(self.agent.tool, text, datetime.now(UTC), self.zone)
        if self.agent.tool == "codex":
            self.candidate = hit
        elif hit:
            self.seen(hit)

    def finish(self) -> None:
        if self.candidate:
            self.seen(self.candidate)
            self.candidate = None

    # The hit stays a run event; the reset is a suggested time to check again, and a later dispatch checks live.
    def seen(self, hit: Hit) -> None:
        if self.on_hit is not None:
            self.on_hit(limit_reached_line(self.agent.id, hit.reset_at), hit.terminal)
