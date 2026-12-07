from pathlib import Path

from legion.core import _settings_io
from legion.core._settings_models import PersonalisationSettings, placement, ssh_alias
from legion.services.accounts._accounts import AccountError, _find
from legion.services.dispatch import _journal
from legion.services.workers import WorkerError, _setup


def _remove_on_worker(home: Path, settings: PersonalisationSettings, account: str, name: str) -> str:
    unsettled = _journal.unsettled(home, account=account)
    if unsettled:
        raise AccountError(f"account {account} has runs to settle on {name}: {', '.join(unsettled)}.")
    unreachable = f"account {account} is still set up on {name}; remove it there yourself if you no longer need it."
    worker = _setup.recorded(settings, name)
    if worker is None:
        return unreachable
    try:
        _setup.ask(name, "account-remove", worker.identity, account)
    except _setup.WorkerConnectionError:
        return unreachable
    except WorkerError as error:
        raise AccountError(str(error)) from None
    return f"Config folder kept on worker {name}."


def remove(home: Path, account: str) -> list[str]:
    # Dispatch reservation uses the same writer lock, so it cannot race the unsettled check and deletion.
    with _settings_io.writer(home):
        settings = _settings_io.load_unchecked(home)
        agent = _find(settings, account)
        if agent is None:
            return [f"skip: account remove {account} (already done)"]
        remaining = [other for other in settings.agents if other.id != account]
        if (alias := ssh_alias(agent)) is not None:
            line = _remove_on_worker(home, settings, account, alias)
            settings.agents = remaining
            _settings_io.save_locked(home, settings)
            return [line]
        if placement(agent) == "container" and (unsettled := _journal.unsettled(home, account=account)):
            raise AccountError(f"account {account} has container runs to settle: {', '.join(unsettled)}.")
        settings.agents = remaining
        _settings_io.save_locked(home, settings)
        return [f"Config folder kept at {agent.config_dir}."]
