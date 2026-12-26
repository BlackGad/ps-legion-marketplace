from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from legion.core._home import repo_key, resolve_directory, same_path
from legion.core._place import Place, find_place
from legion.services.dashboard._models import (
    Dashboard,
    DashboardConversation,
    DashboardGuardian,
    DashboardProblem,
    DashboardProject,
    DashboardRun,
    ProblemPlace,
    ProjectDetails,
)
from legion.services.dispatch import DispatchError, read_dispatches
from legion.services.dispatch._journal import Dispatch
from legion.services.dispatch._run_state import UNDER_WORK, run_state
from legion.services.post.letters import InboxListing, InboxRow, PostError
from legion.services.repository._project_list import ProjectList
from legion.services.repository._repository import MISSING_REPOSITORY_SETUP
from legion.services.sessions._open_conversations import open_conversations
from legion.services.sessions._reads import Reads
from legion.services.sessions._session import RECENT
from legion.services.stores import Stores
from legion.services.strategy._read import backlog_list, goals_list, headings


class DashboardReader:
    # Reads the facts once. It takes no lock, waits for none and repairs nothing.
    def __init__(self, stores: Stores, letters: Callable[[], InboxListing]) -> None:
        self.stores = stores
        self.letters = letters  # The letters that need the owner.
        self.now = datetime.now(UTC)
        self.problems: list[DashboardProblem] = []
        self.paths: dict[str, Path] = {}  # The main checkout of each project by its ID.

    def read(self, selected: Path | None = None) -> Dashboard:
        dispatches = self._dispatches()
        conversations = self._conversations()
        listed = ProjectList(self.stores.home).paths(lambda message: self._error("projects", message))
        read = [path for items in conversations.values() for item in items for path in item.projects]
        for path in [*listed, *read]:
            if self._sealed(path):
                self.paths.setdefault(repo_key(path), path)
        runs = self._runs(dispatches or [])
        for items in conversations.values():
            for item in items:
                item.projects = sorted({self.paths[key] for key in map(repo_key, item.projects) if key in self.paths})
        # A damaged row may be a run of any project.
        known = not any(problem.about == "runs" for problem in self.problems)
        guardians = self._guardians(conversations, dispatches or [])
        letters = self._letters()
        projects = self._projects(guardians, runs, letters, known=known)
        details = self._details(selected, letters) if selected is not None else None
        return Dashboard(read_at=self.now, guardians=guardians, projects=projects, runs=runs if dispatches is not None else None, problems=self.problems, project=details)

    def _problem(self, about: ProblemPlace, message: str, identifier: str | None = None, fix: str | None = None) -> None:
        problem = DashboardProblem(about=about, id=identifier, message=message, fix=fix)
        if problem not in self.problems:
            self.problems.append(problem)

    def _error(self, about: ProblemPlace, text: str, identifier: str | None = None) -> None:
        # Legion's own messages give the repair after a semicolon.
        message, _, fix = (part[:1].upper() + part[1:] for part in text.partition("; "))
        self._problem(about, message, identifier, fix or None)

    def _sealed(self, path: Path) -> bool:
        return Place(path, path, at_home=same_path(path, resolve_directory(self.stores.home))).sealed

    def _dispatches(self) -> list[Dispatch] | None:
        damaged: list[str] = []
        try:
            found = read_dispatches(self.stores.home, include_finished=True, busy_seconds=0, damaged=damaged)
        except (DispatchError, OSError, ValueError) as error:
            self._error("runs", str(error))
            return None
        for identifier in damaged:
            self._problem("runs", f"The record of run {identifier} is unreadable")
        return found

    def _runs(self, dispatches: list[Dispatch]) -> list[DashboardRun]:
        runs = []
        for run in dispatches:
            try:
                row = DashboardRun(
                    id=run.id,
                    guardian=run.caller,
                    project=self._run_project(run.repo),
                    task_key=run.task_key,
                    title=run.task or run.id,
                    intent=run.intent,
                    account=run.account,
                    tool=run.tool,
                    review=run.mode == "review",
                    state=run_state(run, self.now.timestamp()),
                    started=datetime.fromtimestamp(run.started_at, UTC) if run.started_at is not None else None,
                    ended=datetime.fromtimestamp(run.ended_at, UTC) if run.ended_at is not None else None,
                    expected_minutes=run.expected_minutes,
                )
            except (TypeError, ValueError):
                self._problem("runs", f"The record of run {run.id} is unreadable")
                continue
            runs.append(row)
        return runs

    def _run_project(self, repo: Path | None) -> Path | None:
        if repo is None:
            return None
        # Only a linked worktree needs Git to find its main checkout.
        main = find_place(repo, self.stores.home).main if (repo / ".git").is_file() else resolve_directory(repo)
        key = repo_key(main)
        if key not in self.paths:
            self.paths[key] = main
            if not self._sealed(main):
                self._problem("project", "Folder has no .legion", key)
        return self.paths[key]

    def _conversations(self) -> dict[str, list[DashboardConversation]]:
        def warn(message: str, guardian: str | None) -> None:
            self._error("guardian" if guardian else "sessions", message, guardian)

        found: dict[str, list[DashboardConversation]] = {}
        for item in open_conversations(self.stores.sessions, self.now, warn):
            projects: list[Path] = []
            try:
                projects = list(Reads(self.stores.sessions, item.launch).repositories())
            except (OSError, ValueError) as error:
                warn(str(error), item.session.guardian)
            conversation = item.conversation
            found.setdefault(item.session.guardian, []).append(
                DashboardConversation(
                    id=conversation.id,
                    session=item.session.id,
                    title=item.session.title,
                    account=conversation.account,
                    tool=conversation.tool,
                    last_activity=conversation.last_activity,
                    projects=projects,
                )
            )
        return found

    def _guardians(self, conversations: dict[str, list[DashboardConversation]], dispatches: list[Dispatch]) -> list[DashboardGuardian]:
        names: dict[str, str] = {}
        try:
            listing = self.stores.guardians.list_guardians()
        except (OSError, ValueError) as error:
            self._error("guardians", str(error))
        else:
            names = {identifier: guardian.name if guardian else identifier for identifier, guardian in listing.guardians.items()}
            for identifier, problem in listing.problems.items():
                names.setdefault(identifier, identifier)
                self._problem("guardian", problem["problem"], identifier, problem["fix"])
        newest: dict[str, float] = {}
        for run in dispatches:
            newest[run.caller] = max(newest.get(run.caller, 0), run.ended_at or run.started_at or run.requested_at)
        for identifier, items in conversations.items():
            newest[identifier] = max(newest.get(identifier, 0), *(item.last_activity.timestamp() for item in items))
        # The ID stands in for a Guardian that is deleted.
        order = sorted(names.keys() | newest.keys(), key=lambda identifier: (-newest.get(identifier, 0), names.get(identifier, identifier).casefold()))
        return [DashboardGuardian(id=identifier, name=names.get(identifier, identifier), conversations=conversations.get(identifier, [])) for identifier in order]

    def _letters(self) -> list[InboxRow] | None:
        try:
            return self.letters().letters
        except PostError as error:
            if error.code == "unavailable":
                self._problem("letters", "Not available, the Legion service is stopped", fix=str(error))
            else:
                self._problem("letters", f"Not available, {error}")
            return None

    def _projects(self, guardians: list[DashboardGuardian], runs: list[DashboardRun], letters: list[InboxRow] | None, *, known: bool) -> list[DashboardProject]:
        # The projects under work and their newest activity.
        busy: dict[Path, datetime] = {}
        active = [(path, item.last_activity) for guardian in guardians for item in guardian.conversations if self.now - item.last_activity < RECENT for path in item.projects]
        active += [(run.project, run.started or self.now) for run in runs if run.project and run.state in UNDER_WORK]
        for path, at in active:
            busy[path] = max(busy.get(path, at), at)
        waiting = Counter(repo_key(row.destination.repository) for row in letters or [] if row.destination.repository)
        same_name = Counter(path.name.casefold() for path in self.paths.values())
        projects = []
        for key, path in self.paths.items():
            heading = headings(path)
            for problem in heading.problems:
                self._problem("project", problem, key)
            projects.append(
                DashboardProject(
                    id=key,
                    path=path,
                    name=f"{path.parent.name}/{path.name}" if same_name[path.name.casefold()] > 1 else path.name,
                    under_work=True if path in busy else False if known else None,
                    goal=heading.goal,
                    milestone=heading.milestone,
                    letters=waiting[key] if letters is not None else None,
                )
            )
        return sorted(projects, key=lambda project: (-busy[project.path].timestamp() if project.path in busy else 0, project.name.casefold()))

    def _details(self, folder: Path, letters: list[InboxRow] | None) -> ProjectDetails:
        path = find_place(folder, self.stores.home).main
        key = repo_key(path)
        if key not in self.paths:
            raise ValueError(MISSING_REPOSITORY_SETUP)
        roadmap, backlog = goals_list(path), backlog_list(path)
        for problem in [*roadmap.problems, *backlog.problems]:
            self._problem("project", problem, key)
        mine = [row for row in letters if row.destination.repository and repo_key(row.destination.repository) == key] if letters is not None else None
        return ProjectDetails(id=key, roadmap=roadmap, letters=mine, backlog=len(backlog.items))
