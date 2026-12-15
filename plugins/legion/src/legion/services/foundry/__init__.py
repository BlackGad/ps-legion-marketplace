import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from legion.core._generated import write_generated
from legion.core._home import home_path
from legion.core._settings_models import Agent, Provider, ToolDescriptor
from legion.core._skill_limits import load_skill
from legion.core._text import decode_text, encode_text
from legion.services.foundry._az import AzAccessToken

type Configuration = tuple[str, str, Callable[[Provider, str | None], str]]
type Environment = Callable[[Provider, list[str]], tuple[dict[str, str], list[str]]]
type Temporary = tuple[str, str, str, Callable[[Provider, str], bytes]]
type ProviderFile = tuple[Path, bytes]


def recipe(tool: str) -> tuple[Configuration | None, Environment | None, Temporary | None]:
    return load_skill(tool, "plan.py", "FOUNDRY").FOUNDRY


def configure(agent: Agent, home: Path, configuration: Configuration | None) -> bool:
    if configuration is None:
        return False
    assert agent.provider is not None
    name, invalid, render = configuration
    path = home_path(agent.config_dir, home) / name
    try:
        original = path.read_bytes()
    except FileNotFoundError:
        original = b""
    try:
        text, format = decode_text(original)
    except UnicodeError:
        raise ValueError(invalid) from None
    content = encode_text(render(agent.provider, text if original else None), format, normalize_newlines=True)
    return content != original and write_generated(path, content, executable=False)


def launch(agent: Agent, home: Path, tool: ToolDescriptor, token_check: Callable[[], AzAccessToken]) -> tuple[dict[str, str], list[str], ProviderFile | None, str | None]:
    assert agent.provider is not None
    assert tool.foundry is not None
    _, environment, temporary = recipe(tool.id)
    token = token_check()
    variables, clear = environment(agent.provider, tool.foundry.aliases) if environment else ({}, [])
    variables = {tool.config_env: str(home_path(agent.config_dir, home)), **variables}
    if temporary is None:
        return variables, clear, None, None
    prefix, suffix, variable, render = temporary
    folder = home / ".legion" / "temp"
    pattern = re.compile(rf"{re.escape(prefix)}-([0-9]+)-[0-9a-f]{{8}}(?:-[0-9a-f]{{4}}){{3}}-[0-9a-f]{{12}}{re.escape(suffix)}")
    now = time.time()
    if folder.is_dir():
        for path in folder.glob(f"{prefix}-*{suffix}"):
            match = pattern.fullmatch(path.name)
            if match and int(match[1]) <= now:
                path.unlink(missing_ok=True)
    expiry = token.expiry()
    path = folder / f"{prefix}-{int(expiry.timestamp())}-{uuid4()}{suffix}"
    variables[variable] = str(path)
    notice = f"token valid until {expiry.strftime('%H:%M')}; after that restart with: legion run --account {agent.id} -- --resume"
    return variables, clear, (path, render(agent.provider, token.access_token)), notice


@contextmanager
def provider_file(file: ProviderFile | None) -> Iterator[None]:
    if file is None:
        yield
        return
    path, content = file
    path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation avoids replacing another launch's file. Windows inherits the directory ACL.
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
        yield
    finally:
        path.unlink(missing_ok=True)
