import re
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from functools import cache, partial
from pathlib import Path
from stat import S_ISDIR

from legion.core._home import repo_key, resolve_directory, same_path
from legion.core._place import Place, find_place
from legion.core._strategy_models import (
    TIMESTAMP_ID_PATTERN,
    Goal,
    GoalList,
    Milestone,
)
from legion.core._text import text_tag
from legion.services.artifacts._address import artifact_address, document_address
from legion.services.artifacts._file_kinds import READ_FAILED, file_kind, file_text
from legion.services.artifacts._packs import Packs, guardian_packs, project_packs
from legion.services.artifacts._project_docs import list_documents
from legion.services.dashboard._item_detail import backlog_words, opened_words
from legion.services.dashboard._models import (
    Dashboard,
    DashboardBacklogItem,
    DashboardConversation,
    DashboardGuardian,
    DashboardLetter,
    DashboardNeed,
    DashboardProblem,
    DashboardProject,
    DashboardRun,
    ProblemPlace,
    ProjectDetails,
)
from legion.services.dispatch import DispatchError, read_dispatches
from legion.services.dispatch._run_state import UNDER_WORK, run_state
from legion.services.post.letters import InboxListing, InboxRow, PostError
from legion.services.repository._project_list import ProjectList
from legion.services.repository._repository import MISSING_REPOSITORY_SETUP
from legion.services.sessions._open_conversations import open_conversations
from legion.services.sessions._reads import Reads
from legion.services.sessions._session import RECENT
from legion.services.sessions._session_handoff import needs_you_lines
from legion.services.stores import Stores
from legion.services.strategy._read import (
    artifact_users,
    backlog_list,
    closed_list,
    current_milestone,
    current_roadmap,
    goals_list,
    headings,
    history_outline,
)

_CONFIRMED_FOR = timedelta(days=7)


LETTER_START = 600  # How much of a letter's text comes with its row.
PROJECT_PAGES = ("goals", "backlog", "documents", "artifacts", "history")


class UnknownDashboardPageError(ValueError):
    pass


class DashboardReader:
    # Reads the facts once without repairing them, allowing a short wait for a busy journal.
    def __init__(self, stores: Stores, letters: Callable[[], InboxListing], text: Callable[[str], str] | None = None) -> None:
        self.stores = stores
        self.letters = letters  # The letters that need the owner.
        self.text = text  # The text of one letter, as the Inbox opens it.
        self.now = datetime.now(UTC)
        self.problems: list[DashboardProblem] = []
        self.paths: dict[str, Path] = {}  # The main checkout of each project by its ID.

    def read(self, selected: Path | None = None, *, place: str = "") -> Dashboard:
        runs, conversations, known = self._places()
        owner = place.partition("/")[0] if selected is None and place.startswith("guardian:") else ""
        key = self._selected_id(selected) if selected is not None else self._project_id("" if owner else place)
        self._members(conversations, runs or [])
        needs = self._handoffs(conversations)
        guardians = self._guardians(conversations, runs or [], needs)
        packs = self._guardian_page_packs(owner, place, guardians) if owner else None
        inbox = self._letters()
        letters: dict[str, list[InboxRow]] | None = None
        summaries = None
        if inbox is not None:
            names = {guardian.id: guardian.name for guardian in guardians}
            letters = defaultdict(list)
            summaries = []
            for row in inbox.letters:
                project = repo_key(row.destination.repository) if row.destination.repository else None
                if project:
                    letters[project].append(row)
                sender = row.source_name or row.topic_name or ""
                if row.source and row.source.guardian:
                    sender = names.get(row.source.guardian, row.source.guardian)
                elif row.source and row.source.repository:
                    sender = row.source.repository.name
                reason = row.reason
                if row.attention and row.attention.kind == "taken" and row.taken_guardian:
                    reason = row.attention.text(names.get(row.taken_guardian, row.taken_guardian))
                start, more = self._start(row.letter_id)
                summary = DashboardLetter(
                    id=row.letter_id,
                    first_line=row.first_line,
                    start=start,
                    more=more,
                    project=project,
                    guardian=row.destination.guardian or row.taken_guardian,
                    sender=sender,
                    saved_at=row.saved_at,
                    reason=reason,
                )
                summaries.append(summary)
        projects, details = self._projects(guardians, runs or [], letters, key, known=known, place=place if selected is None else "")
        if details and len(parts := place.split("/", 2)) == 3 and parts[:2] == [details.id, "goals"]:
            details.opened_work = parts[2]
            details.opened_words = opened_words(self.paths[details.id], details.roadmap, parts[2])
        self._name_projects(needs, projects, conversations)
        artifacts: dict[str, object] = {}
        opened = None
        documents = None
        address = artifact_address(place) if selected is None else None
        if details is not None:
            owner = details.id
            packs = self.packs_of(owner)
            if selected is None and (document := document_address(place)):
                main = self.paths[owner]
                documents = list_documents(main)
                if not documents.failed:
                    opened = self._opened_file(place, document[1], lambda: documents.file(document[1]).read(main))
        if packs is not None:
            try:
                artifacts = packs.list(versions=True)
            except ValueError as error:
                artifacts = {"problems": [{"message": str(error)}]}
            except OSError:
                artifacts = {"problems": [{"message": READ_FAILED}]}
            if address:
                _, pack, name = address
                opened = self._opened_file(place, name, lambda: packs.read(pack, name))
        return Dashboard(
            read_at=self.now,
            guardians=guardians,
            needs=needs,
            letters=summaries,
            projects=projects,
            runs=runs,
            problems=self.problems,
            known=known,
            project=details,
            artifact_owner=owner if packs is not None else "",
            artifacts=artifacts,
            artifact_file=opened,
            project_documents=documents,
        )

    @staticmethod
    def _opened_file(place: str, name: str, read: Callable[[], tuple[bytes | None, str | None]]) -> tuple[str, str | None, str | None] | None:
        if not name or file_kind(name) not in {"text", "markdown"}:
            return None
        try:
            data, problem = read()
        except FileNotFoundError:
            return None
        except OSError:
            return place, None, READ_FAILED
        if data is None:
            return place, None, problem
        return place, *file_text(data)

    def _places(self) -> tuple[list[DashboardRun] | None, dict[str, list[DashboardConversation]], bool]:
        self.launched: dict[str, str] = {}  # The launch IDs stay private.
        self.closed_activity: list[DashboardRun] = []
        runs = self._runs()
        conversations = self._conversations()
        known = not self.problems
        self._find_projects(runs or [], [item for items in conversations.values() for item in items])
        return runs, conversations, known

    def packs_of(self, owner: str) -> Packs:
        if owner.startswith("guardian:"):
            identifier = owner.removeprefix("guardian:")
            try:
                listing = self.stores.guardians.list_guardians()
            except ValueError as error:
                raise OSError(READ_FAILED) from error
            if identifier in listing.guardians:
                return guardian_packs(self.stores.home, identifier)
            if identifier in listing.problems:
                try:
                    self.stores.guardians.guardian_profile(identifier).lstat()
                except (FileNotFoundError, NotADirectoryError):
                    pass
                except ValueError as error:
                    raise OSError(READ_FAILED) from error
                else:
                    raise OSError(READ_FAILED)
            raise UnknownDashboardPageError("This page is no longer available.")
        return project_packs(self.project_of(owner))

    def project_of(self, owner: str) -> Path:
        if not self.paths:
            self._places()
        self._project_id(f"{owner}/artifacts")
        return self.paths[owner]

    def _guardian_page_packs(self, owner: str, place: str, guardians: list[DashboardGuardian]) -> Packs | None:
        if place == owner and any(item.id == owner.removeprefix("guardian:") for item in guardians):
            # A run can keep a Guardian's overview available after deletion.
            with suppress(UnknownDashboardPageError, OSError):
                return self.packs_of(owner)
            return None
        if place == owner or artifact_address(place):
            return self.packs_of(owner)
        raise UnknownDashboardPageError("This page is no longer available.")

    def _problem(self, about: ProblemPlace, message: str, identifier: str | None = None, fix: str | None = None, *, roadmap: bool = False) -> None:
        problem = DashboardProblem(about=about, id=identifier, message=message, fix=fix, roadmap=roadmap)
        if problem not in self.problems:
            self.problems.append(problem)

    def _error(self, about: ProblemPlace, text: str, identifier: str | None = None) -> None:
        # Legion's own messages give the repair after a semicolon.
        message, _, fix = (part[:1].upper() + part[1:] for part in text.partition("; "))
        self._problem(about, message, identifier, fix or None)

    def _sealed(self, path: Path) -> bool:
        return Place(path, path, at_home=same_path(path, resolve_directory(self.stores.home))).sealed

    def _runs(self) -> list[DashboardRun] | None:
        damaged: list[str] = []
        try:
            dispatches = read_dispatches(self.stores.home, include_finished=True, include_closed=True, busy_seconds=1, damaged=damaged)
        except (DispatchError, OSError, ValueError) as error:
            self._error("runs", str(error))
            return None
        # Only a linked worktree needs Git to find its main checkout.
        main_checkout = cache(lambda repo: find_place(repo, self.stores.home).main if (repo / ".git").is_file() else resolve_directory(repo))
        runs = []
        for run in dispatches:
            self.launched[run.id] = run.launch_id
            closed = run.closed_at is not None
            if closed and run.state in ("starting", "running"):
                damaged.append(run.id)
                continue
            try:
                if run.repo is not None and not run.repo.is_absolute():
                    raise ValueError("a project without its full path")
                if closed and (not run.task_key or run.repo is None):
                    continue
                (self.closed_activity if closed else runs).append(
                    DashboardRun(
                        id=run.id,
                        guardian=run.caller,
                        project=main_checkout(run.repo) if run.repo is not None else None,
                        task_key=run.task_key,
                        title=run.task if run.task and run.task.strip() else "Untitled run",
                        kind=run.kind,
                        intent=run.intent,
                        account=run.account,
                        model=run.model,
                        effort=run.effort,
                        tool=run.tool,
                        state=run_state(run, self.now.timestamp()),
                        requested=datetime.fromtimestamp(run.requested_at, UTC),
                        started=datetime.fromtimestamp(run.started_at, UTC) if run.started_at is not None else None,
                        ended=datetime.fromtimestamp(run.ended_at, UTC) if run.ended_at is not None else None,
                        expected_minutes=run.expected_minutes,
                    )
                )
            except (OSError, OverflowError, TypeError, ValueError):
                if not closed or run.ended_at is None:
                    damaged.append(run.id)
        for identifier in damaged:
            self._problem("runs", f"The record of run {identifier} is damaged")
        return runs

    def _find_projects(self, runs: list[DashboardRun], conversations: list[DashboardConversation]) -> None:
        listed = ProjectList(self.stores.home).paths(lambda message: self._error("projects", message))
        for path in [*listed, *(path for item in conversations for path in item.projects)]:
            if self._sealed(path):
                self.paths.setdefault(repo_key(path), path)
        for run in runs:
            if run.project is not None:
                key = repo_key(run.project)
                if key not in self.paths and not self._sealed(run.project):
                    self._problem("project", "Folder has no .legion", key)
                run.project = self.paths.setdefault(key, run.project)
        for item in conversations:
            item.projects = sorted({self.paths[key] for key in map(repo_key, item.projects) if key in self.paths})

    def _conversations(self) -> dict[str, list[DashboardConversation]]:
        found: dict[str, list[DashboardConversation]] = {}
        for item in open_conversations(self.stores.sessions, self.now, partial(self._error, "sessions")):
            projects: list[Path] = []
            damaged: list[str] = []
            try:
                projects = list(Reads(self.stores.sessions, item.launch).repositories(damaged))
            except (OSError, ValueError) as error:
                damaged.append(str(error))
            for message in damaged:
                self._error("sessions", message, item.session.guardian)
            found.setdefault(item.session.guardian, []).append(
                DashboardConversation(
                    id=item.conversation.id,
                    session=item.session.id,
                    title=item.session.title,
                    account=item.conversation.account,
                    tool=item.conversation.tool,
                    last_activity=item.conversation.last_activity,
                    projects=projects,
                    launch=item.launch.launch_id,
                    window=not item.launch.open_chat,
                    working=item.launch.working,
                    story=item.launch.story or None,
                    story_at=datetime.fromtimestamp(item.launch.story_at, UTC) if item.launch.story else None,
                )
            )
        return found

    def _members(self, conversations: dict[str, list[DashboardConversation]], runs: list[DashboardRun]) -> None:
        for chat in (chat for items in conversations.values() for chat in items if chat.window):
            chat.members = [run.id for run in runs if run.state in UNDER_WORK and self.launched[run.id] == chat.launch]

    # Reads what each session saved.
    def _handoffs(self, conversations: dict[str, list[DashboardConversation]]) -> list[DashboardNeed]:
        open_chats: dict[str, list[DashboardConversation]] = defaultdict(list)
        owners: dict[str, str] = {}
        for guardian, items in conversations.items():
            for item in items:
                open_chats[item.session].append(item)
                owners[item.session] = guardian
        needs: list[DashboardNeed] = []
        for session in self.stores.sessions.session_ids():
            try:
                needs.extend(self._handoff(session, open_chats.get(session, []), owners.get(session)))
            except (OSError, OverflowError, ValueError) as error:
                if not self.stores.sessions.session_removed(session):
                    self._error("sessions", str(error))
        return sorted(needs, key=lambda need: need.confirmed, reverse=True)

    def question(self, identifier: str) -> DashboardNeed | None:
        session = identifier.partition(":")[0]
        if session in self.stores.sessions.session_ids():
            with suppress(FileNotFoundError):
                return next((need for need in self._handoff(session, [], None) if need.id == identifier), None)
        return None

    def _handoff(self, session: str, chats: list[DashboardConversation], guardian: str | None) -> list[DashboardNeed]:
        store = self.stores.sessions
        handoff = store.read_handoff(session)
        if handoff.state == "missing" or store.session_removed(session):
            return []
        # A handoff that the save would refuse can still be read for its lines. A part of one could change a link.
        if handoff.text is None or not handoff.whole:
            self._error("sessions", handoff.message)
            return []
        lines = needs_you_lines(handoff.text)
        if not lines:
            return []
        guardian = guardian or store.read(session).guardian
        confirmed = datetime.fromtimestamp(handoff.path.stat().st_mtime, UTC)
        seen: Counter[str] = Counter()  # Tells equal bullets apart.
        found = []
        for line in lines:
            content = f"{line.text}\n{line.details}\n{line.link}"
            if line.answers:
                content += f"\n{line.answers!r}"
            seen[content] += 1
            need = DashboardNeed(
                id=f"{session}:{text_tag(f'{content}\n{seen[content]}')[:12]}",
                session=session,
                guardian=guardian,
                project=None,
                text=line.text,
                details=line.details,
                link=line.link,
                answers=list(line.answers),
                confirmed=confirmed,
                chat_closed=not chats,
                older=self.now - confirmed > _CONFIRMED_FOR,
            )
            found.append(need)
        return found

    def _name_projects(self, needs: list[DashboardNeed], projects: list[DashboardProject], conversations: dict[str, list[DashboardConversation]]) -> None:
        names: dict[str, list[str]] = defaultdict(list)
        for project in projects:
            names[project.name.casefold()].append(project.id)
        project_ids = {project.path: project.id for project in projects}
        session_projects: dict[str, set[str]] = defaultdict(set)
        for chats in conversations.values():
            for chat in chats:
                session_projects[chat.session].update(project_ids[path] for path in chat.projects)
        for need in needs:
            name, _, rest = need.text.partition(": ")
            matches = names.get(name.casefold(), [])
            if rest and len(matches) == 1:
                need.project, need.text = matches[0], rest
            elif (candidates := session_projects.get(need.session)) and len(candidates) == 1:
                need.project = next(iter(candidates))

    def _guardians(self, conversations: dict[str, list[DashboardConversation]], runs: list[DashboardRun], needs: list[DashboardNeed]) -> list[DashboardGuardian]:
        names: dict[str, str] = {}
        try:
            listing = self.stores.guardians.list_guardians()
        except (OSError, ValueError) as error:
            self._error("guardians", str(error))
        else:
            names = {identifier: guardian.name if guardian else identifier for identifier, guardian in listing.guardians.items()}
            for identifier, problem in listing.problems.items():
                self._problem("guardian", problem["problem"], identifier, problem["fix"])
        newest: dict[str, float] = {}
        active = [(run.guardian, run.ended or run.started or run.requested) for run in runs]
        for identifier, at in [*active, *((identifier, item.last_activity) for identifier, items in conversations.items() for item in items if item.window)]:
            newest[identifier] = max(newest.get(identifier, 0), at.timestamp())
        # The ID stands in for a Guardian that is deleted.
        damaged = {problem.id for problem in self.problems if problem.about in ("guardian", "sessions") and problem.id}
        identifiers = names.keys() | newest.keys() | conversations.keys() | damaged | {need.guardian for need in needs}
        order = sorted(identifiers, key=lambda identifier: (-newest.get(identifier, 0), names.get(identifier, identifier).casefold()))
        return [DashboardGuardian(id=identifier, name=names.get(identifier, identifier or "Unassigned"), conversations=conversations.get(identifier, [])) for identifier in order]

    def letter_text(self, letter_id: str) -> str | None:
        # The whole text of a letter that the dashboard lists, None for any other. Reading takes nothing.
        if all(row.letter_id != letter_id for row in self.letters().letters):
            return None
        return self._plain_text(letter_id)

    def _plain_text(self, letter_id: str) -> str:
        assert self.text is not None
        return self.text(letter_id).replace("\r\n", "\n")

    def _start(self, letter_id: str) -> tuple[str | None, bool]:
        if self.text is None:
            return None, False
        try:
            text = self._plain_text(letter_id)
        except PostError:  # Gone since the list, or damaged: the row stays without its text.
            return None, False
        return text[:LETTER_START], len(text) > LETTER_START

    def _letters(self) -> InboxListing | None:
        try:
            return self.letters()
        except PostError as error:
            # A refusal has its own class. It is an answer, so the service is not stopped.
            stopped = error.code == "unavailable" and type(error) is PostError
            self._problem("letters", f"Not available, {'the Legion service is stopped' if stopped else error}", fix=str(error) if stopped else None)
            return None

    def _projects(
        self, guardians: list[DashboardGuardian], runs: list[DashboardRun], letters: dict[str, list[InboxRow]] | None, selected: str | None, *, known: bool, place: str
    ) -> tuple[list[DashboardProject], ProjectDetails | None]:
        # The projects under work and their newest activity.
        busy: dict[Path, datetime] = {}
        active = [(path, item.last_activity) for guardian in guardians for item in guardian.conversations if item.window and self.now - item.last_activity < RECENT for path in item.projects]
        active += [(run.project, run.started or run.requested) for run in runs if run.project and run.state in UNDER_WORK]
        task_runs: dict[Path, list[DashboardRun]] = defaultdict(list)
        for run in [*runs, *self.closed_activity]:
            if run.project is not None and run.task_key and (run.state in UNDER_WORK or run.ended is not None):
                task_runs[run.project].append(run)
        for path, at in active:
            busy[path] = max(busy.get(path, at), at)
        same_name = Counter(path.name.casefold() for path in self.paths.values())
        projects = []
        details = None
        for key, path in self.paths.items():
            linked = task_runs.get(path, [])
            roadmap = goals_list(path) if key == selected or linked else None
            reading = roadmap or headings(path)
            standalone = reading.milestones
            activity = self._milestone_activity(reading.goals, standalone, linked)
            running = [item for run, item in activity if run.state in UNDER_WORK]
            work = self._goals_in_work(reading.goals, running)
            lead = work[0][0] if work else None
            opened = [*(item for parent in reading.goals if parent.status not in ("done", "dropped", "paused") for item in parent.milestones or []), *standalone]
            in_progress = [item for item in opened if item.status in ("active", "waiting")]
            milestones: dict[tuple[str, str], tuple[Milestone, bool]] = {}
            for run, item in activity:
                if run.state in UNDER_WORK or item in in_progress:
                    milestones.setdefault((item.goal_id, item.id), (item, run.state in UNDER_WORK))
            for item in in_progress:
                milestones.setdefault((item.goal_id, item.id), (item, False))
            ordered = list(milestones.values())
            current = ordered[0][0] if ordered else None
            goal = next((parent for parent in reading.goals if parent.id == current.goal_id), None) if current else lead
            for problem in reading.problems:
                self._problem("project", problem, key, roadmap=True)
            if key == selected and roadmap is not None:
                details = self._details(key, roadmap, ordered, work, letters, place)
            projects.append(
                DashboardProject(
                    id=key,
                    path=path,
                    name=f"{path.parent.name}/{path.name}" if same_name[path.name.casefold()] > 1 else path.name,
                    under_work=True if path in busy else False if known else None,
                    goal=goal.title if goal else None,
                    milestone=current.title if current else None,
                    letters=len(letters[key]) if letters is not None else None,
                )
            )
        return sorted(projects, key=lambda project: (-busy[project.path].timestamp() if project.path in busy else 0, project.name.casefold())), details

    def _milestone_activity(self, goals: list[Goal], standalone: list[Milestone], runs: list[DashboardRun]) -> list[tuple[DashboardRun, Milestone]]:
        if not runs:
            return []
        # A dispatch only holds milestone/task. Repeated milestone IDs cannot identify a parent.
        milestones = [*standalone, *(item for goal in goals for item in goal.milestones or [])]
        occurrences = Counter(item.id for item in milestones)
        closed = {goal.id for goal in goals if goal.status in ("done", "dropped")}
        linked = {
            f"{item.id}/{task.id}": item for item in milestones if item.goal_id not in closed and item.status not in ("done", "dropped") and occurrences[item.id] == 1 for task in item.tasks or []
        }
        recent = sorted(runs, key=lambda item: (item.state in UNDER_WORK, item.ended or item.started or item.requested), reverse=True)
        return [(run, linked[run.task_key]) for run in recent if run.task_key is not None and run.task_key in linked]

    def _goals_in_work(self, goals: list[Goal], running: list[Milestone]) -> list[tuple[Goal, Milestone | None]]:
        work: dict[str, tuple[Goal, Milestone | None]] = {}
        active = {goal.id: goal for goal in goals if goal.status in ("active", "waiting")}
        for item in running:
            if goal := active.get(item.goal_id):
                work.setdefault(goal.id, (goal, item))
        if not work:
            lead, milestone = current_roadmap(goals)
            if lead and lead.status in ("active", "waiting"):
                work[lead.id] = lead, milestone
        for status in ("active", "waiting"):
            for goal in goals:
                if goal.status == status and goal.id not in work:
                    work[goal.id] = goal, current_milestone(goal)
        return list(work.values())

    def _project_id(self, place: str) -> str | None:
        if not place:
            return None
        key, *page = place.split("/", 2)
        path = self.paths.get(key)
        opened = len(page) == 2 and (
            page[0] == "history"
            or (page[0] == "goals" and page[1].startswith(("goal:", "milestone:", "task:")))
            or (page[0] == "backlog" and re.fullmatch(TIMESTAMP_ID_PATTERN, page[1].removeprefix("backlog:")))
        )
        if page and not (opened or artifact_address(place) or document_address(place) or (len(page) == 1 and page[0] in PROJECT_PAGES)):
            raise UnknownDashboardPageError("This page is no longer available.")
        if path is not None:
            if self._sealed(path):
                return key
            if not page:
                # An existing folder named by a run can have an overview without a roadmap.
                try:
                    if S_ISDIR(path.stat().st_mode):
                        return None
                except (FileNotFoundError, NotADirectoryError):
                    pass
        elif any(problem.about == "projects" for problem in self.problems):
            raise OSError(READ_FAILED)
        raise UnknownDashboardPageError("This page is no longer available.")

    def _selected_id(self, folder: Path) -> str:
        path = find_place(folder, self.stores.home).main
        key = repo_key(path)
        if not self._sealed(path):
            raise ValueError(MISSING_REPOSITORY_SETUP)
        if key not in self.paths:
            raise ValueError("No Guardian has read this project yet.")
        return key

    def _details(
        self, key: str, roadmap: GoalList, milestones: list[tuple[Milestone, bool]], work: list[tuple[Goal, Milestone | None]], letters: dict[str, list[InboxRow]] | None, place: str
    ) -> ProjectDetails:
        path = self.paths[key]
        backlog = backlog_list(path)
        for problem in backlog.problems:
            self._problem("project", problem, key, roadmap=True)
        _, _, page = place.partition("/")
        page, separator, name = page.partition("/")
        opened_backlog = next((item for item in backlog.items if item.id == name.removeprefix("backlog:")), None) if page == "backlog" and separator else None
        history = closed_list(path, roadmap, name=name if separator else None) if page == "history" else None
        artifact_history = closed_list(path) if page == "artifacts" else None
        if closed := history or artifact_history:
            for problem in closed.problems:
                self._problem("project", problem, key)
        if history and history.opened and history.opened.problem:
            file = f"history/{history.opened.name}"
            problem = history.opened.problem
            if not problem.startswith(f"{file}: ") and any(item.file == file for item in history.items):
                problem = f"{file}: {problem}"
            self._problem("project", problem, key)
        return ProjectDetails(
            id=key,
            roadmap=roadmap,
            milestones_in_work=milestones,
            letters=letters[key] if letters is not None else None,
            backlog=len(backlog.items),
            backlog_items=[DashboardBacklogItem(id=item.id, title=item.title, reason=item.reason, status=item.status) for item in backlog.items],
            goals_in_work=[goal.id for goal, _ in work],
            current_milestones={goal.id: milestone for goal, milestone in work if milestone is not None},
            milestone_history=history.milestones if history else history_outline(path, roadmap),
            history_count=len(history.items) if history else None,
            history=history,
            artifact_uses=artifact_users(roadmap, backlog.items, artifact_history.items if artifact_history else []),
            backlog_problems=backlog.problems,
            opened_backlog=opened_backlog,
            opened_words=backlog_words(path, opened_backlog) if opened_backlog else {},
        )
