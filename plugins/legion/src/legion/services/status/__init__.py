import shutil
from contextlib import suppress
from pathlib import Path

from legion.core._launch_record import GuardianLaunch
from legion.core._stop_event import running_members
from legion.core._validate import DESCRIPTOR_PROBLEM, finding, settings_reference_problems, validation_descriptors
from legion.services.installation import _knowledge_hub, _uv_tool
from legion.services.repository._repository import RepositoryError, code_root
from legion.services.stores import Stores
from legion.services.strategy import summary
from legion.services.workers._ssh import WorkerNeedsDeployError, require_system

from legion.services.status._accounts import account_status, outlander_status
from legion.services.status._channels import channel_status, channel_token_warnings
from legion.services.status._dispatches import dispatch_status as dispatch_status, recent_dispatch_status
from legion.services.status._guardians import guardian_activity, guardian_profiles
from legion.services.status._models import AccountStatus as AccountStatus
from legion.services.status._models import ChannelStatus as ChannelStatus
from legion.services.status._models import DispatchStatus as DispatchStatus
from legion.services.status._models import GuardianStatus as GuardianStatus
from legion.services.status._models import KnowledgeStatus as KnowledgeStatus, SettingsState as SettingsState, StatusReport as StatusReport
from legion.services.status._repository import repository_tag, status_project_problems, repository_handoff, repository_status
from legion.services.status._settings import read_settings_state as read_settings_state


def status(repo: Path, stores: Stores, *, caller: GuardianLaunch | None = None, check_uv: bool = True) -> StatusReport:
    home = stores.home
    if shutil.which("git") is not None:
        with suppress(OSError, RepositoryError):
            repo = code_root(repo)
    settings_state, parsed_settings, problems = read_settings_state(home)
    tools, kinds = validation_descriptors()
    if tools is None or kinds is None:
        problems.append(DESCRIPTOR_PROBLEM)
    if parsed_settings is not None and (findings := settings_reference_problems(parsed_settings, tools, kinds)):
        settings_state = SettingsState(state="invalid", path=settings_state.path)
        problems.extend({**problem, "problem": f"personalisation.json: {problem['problem']}"} for problem in findings)
    # Invalid fields can contain misplaced secrets. Inventory uses verified settings.
    settings = parsed_settings if settings_state.state == "ok" else None
    if settings is not None:
        for worker in settings.workers or []:
            try:
                require_system(worker.id, worker.os)
            except WorkerNeedsDeployError as error:
                problems.append(finding(error.problem, error.fix))
    warnings = []
    accounts, missing_wiki = account_status(home, settings, tools or [])
    if accounts:
        running = running_members(home)
        accounts = [account.model_copy(update={"running": running[account.tool, account.id]}) for account in accounts]
    knowledge = settings.knowledge_enabled if settings else None
    outlanders = outlander_status(home, tools or [])
    warnings.extend(channel_token_warnings(home, settings if tools is not None else None, tools or [], kinds or []))
    handover_failure = _uv_tool.handover_failure(home)
    if handover_failure:
        warnings.append(handover_failure)
    uv = _uv_tool.find_uv() if check_uv else None
    version = _uv_tool.installed_version(uv) if uv is not None else None
    if uv is not None and version is not None and (notice := _uv_tool.path_notice(uv, version)):
        warnings.append(notice)
    repository = repository_status(repo)
    guardians = guardian_profiles(problems, guardians=stores.guardians)
    channels = channel_status(parsed_settings, guardians, problems, kinds, show_rows=settings is not None, guardians=stores.guardians)
    if repository.mode != "none":
        repository = repository.model_copy(update={"newest_tag": repository_tag(repo, warnings)})
    session_id = caller.session_id if caller else ""
    repository = repository.model_copy(update={"handoff": repository_handoff(session_id, warnings, sessions=stores.sessions)})
    guardian_status, more_sessions = guardian_activity(stores, guardians, warnings)
    problems.extend(status_project_problems(repo))
    return StatusReport(
        settings=settings_state,
        accounts=accounts,
        outlanders=outlanders,
        channels=channels,
        guardians=guardian_status,
        more_sessions=more_sessions,
        repository=repository,
        knowledge=KnowledgeStatus(
            state="on" if knowledge else "off" if knowledge is False else "not asked",
            hub=_knowledge_hub.hub_status(home) if knowledge else None,
            hub_repository=_knowledge_hub.is_repository(home) if knowledge else None,
            missing_accounts=missing_wiki,
        ),
        strategy=summary(repo) if repository.mode != "none" else None,
        dispatches=dispatch_status(repo, home, warnings),
        recent_dispatches=recent_dispatch_status(repo, home, warnings),
        problems=problems,
        warnings=warnings,
    )
