from functools import partial
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from legion.core._place import find_place
from legion.core._home import repo_key
from legion.host._post_client import PostClient
from legion.mcp._inbox_tools import with_post
from legion.mcp._paging import (
    Page,
    PageBudget,
    PageNumber,
    folder_key_of,
    paged,
)
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext, chat_folder, page_launch
from legion.services.artifacts import Packs, guardian_packs, project_packs
from legion.services.artifacts._keep_letter import keep_letter, letter_home
from legion.services.post.letters import PostError
from legion.services.repository._repository import MISSING_REPOSITORY_SETUP, require_launch
from legion.services.strategy._read import artifact_owner, project_artifact_users

Action = Literal["list", "create", "keep", "set", "delete", "add_file", "rename_file", "replace_file", "remove_file"]
_FIELDS = {"title", "description", "tags", "pinned"}
ARGUMENTS = {
    "list": (set(), {"id", "page", "tag"}),
    "create": ({"title"}, _FIELDS - {"title"}),
    "keep": ({"letter_id"}, set()),
    "set": ({"id"}, _FIELDS),
    "delete": ({"id"}, set()),
    "add_file": ({"id"}, {"path", "name", "text"}),
    "rename_file": ({"id", "name", "new_name"}, set()),
    "replace_file": ({"id", "name"}, {"path", "text"}),
    "remove_file": ({"id", "name"}, set()),
}


def _list_with_users(packs: Packs, identifier: str | None, project: Path | None) -> dict[str, object]:
    result = packs.list(identifier)
    if identifier is not None:
        users = project_artifact_users(project) if project is not None else {}
        if users is not None:
            result["usedBy"] = [artifact_owner(user).model_dump() for user in users.get(identifier, [])]
    return result


def _keep(ctx: ToolContext, packs: Packs, owner: str, letter_id: str | None) -> dict[str, object]:
    assert letter_id is not None

    def save(post: PostClient) -> dict[str, object]:
        read = partial(post.read, letter_id, show_emojis=False)
        letter = read()
        home = letter_home(letter.envelope)
        if not letter.manifest.parts or home is None:
            raise PostError("Nothing is at this address.", code="missing")
        if home != owner:
            if home.startswith("guardian:"):
                raise ValueError("This letter belongs with its Guardian. Use scope guardian in that Guardian's session.")
            raise ValueError("This letter belongs in its project. Use scope repo and choose that project.")
        return keep_letter(packs, letter, ctx.stores.guardians.guardian_name, partial(post.save, letter_id), read)

    return with_post(ctx, save)


def add_artifacts_tool(server: FastMCP) -> None:
    @server.tool(
        description=(
            "Keep related files together as artifacts of a project (scope repo, the default) or for yourself (scope guardian, without repo). "
            "list gives artifact IDs, exact file names, tags in use and the folder. Listing one artifact also gives usedBy when the work can be read. "
            "create needs a title. set changes only the fields you pass. "
            "An empty description or tag list clears that field. add_file and replace_file take either an absolute local path or text. "
            "For text in add_file, also give a name. "
            "A file name may be a path with /, at most three folders deep; a folder exists through its files. "
            "keep needs letter_id. It copies a letter you can read with its files into its project or your own artifacts, and repeating it gives the same artifact. "
            "set, delete and file actions need id (list takes it to show one artifact). rename_file, replace_file and remove_file need the file's exact name, "
            "rename_file also new_name; add_file with path may omit name. "
            "Deleting, replacing or removing is final. Ask the owner before deleting an artifact or removing a file. tag only continues a paged list."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    )
    async def artifacts(
        ctx: ToolContext,
        action: Action,
        scope: Literal["repo", "guardian"] = "repo",
        repo: str | None = None,
        id: str | None = None,
        letter_id: str | None = None,
        title: str | None = None,
        description: str | None = None,
        tags: list[str] | None = None,
        pinned: bool | None = None,
        path: str | None = None,
        name: str | None = None,
        new_name: str | None = None,
        text: str | None = None,
        page: PageNumber = 1,
        tag: str | None = None,
        max_tokens: PageBudget = None,
    ) -> dict[str, object] | Page:
        caller = ctx.caller
        folder = Path(repo) if repo is not None else chat_folder(caller)
        if scope == "guardian" and repo is not None:
            raise ValueError("A Guardian's own artifacts belong to no project. Leave out repo, or use scope repo.")
        home = ctx.stores.home
        if action != "list" or scope == "guardian":
            caller = require_launch(caller, folder if scope == "repo" else None)
        main = None
        if scope == "guardian":
            assert caller is not None
            packs = guardian_packs(home, caller.guardian)
            key = caller.guardian
        else:
            place = await finish_in_thread(partial(find_place, folder, home))
            if not place.sealed:
                raise ValueError(MISSING_REPOSITORY_SETUP)
            main = place.main
            packs = project_packs(main)
            key = await folder_key_of(main)

        if action == "list":

            async def produce() -> dict[str, object]:
                return await finish_in_thread(partial(_list_with_users, packs, id, main))

            return await paged("artifacts", produce, home=home, scope=[action, id, scope, key, page_launch(caller)], page=page, tag=tag, max_tokens=max_tokens)
        fields = {"title": title, "description": description, "tags": tags, "pinned": pinned}
        if action == "create":
            return await finish_in_thread(partial(packs.create, **fields))
        if action == "keep":
            owner = f"guardian:{key}" if main is None else repo_key(main)
            return await finish_in_thread(partial(_keep, ctx, packs, owner, letter_id))
        assert id is not None
        assert caller is not None
        if action == "set":
            return await finish_in_thread(partial(packs.change, id, **fields))
        if action == "delete":
            return await finish_in_thread(partial(packs.delete, id))
        if action in ("add_file", "replace_file"):
            return await finish_in_thread(partial(packs.put_file, id, name, path=path, text=text, home=home, guardian=caller.guardian, adding=action == "add_file"))
        assert name is not None
        if action == "rename_file":
            assert new_name is not None
            return await finish_in_thread(partial(packs.rename_file, id, name, new_name))
        return await finish_in_thread(partial(packs.remove_file, id, name))
