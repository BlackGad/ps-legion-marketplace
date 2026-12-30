# Packs

Make a pack when a report, its evidence, notes or useful links belong together and someone will want to find them later. Give the pack a short title and give each file a name that says what it holds. Put links in a Markdown file with words that say what each link opens. Keep secrets and private data out of the pack.

Use `artifacts` in the project's chat for work that belongs to the project. Use `scope: guardian` without a project for work that belongs to this Guardian across projects. Pass the call ID as `session` for changes and for the Guardian's own list.

Use `create` with a title, then `add_file` with an absolute local path or with a name and text. Use `list` to find the pack ID and exact file names. Reuse a tag from `tagsInUse` when it fits. Set `pinned` when the owner asks.

When the owner agrees to a drawing or finding, save it in a project pack and [attach it to the work](strategy-writes.md#add). Update the same artifact when the agreement changes.

Before deleting an artifact directly, list it by ID and name its users when you ask the owner. If the answer omits `usedBy`, keep the artifact until you can check its users. Ask the owner before removing a file. Deletion is final because Legion keeps no copy. When Legion names a damaged pack, stop changing it and show the owner the problem and the folder so they can repair it.

## Take your artifact into a project

- List the artifact in your own scope with its ID. Keep its folder, file names, title, description, tags and pin.
- In the project's chat, create a project artifact with the same title, description, tags and pin.
- Add each file by its absolute path from the source folder. Keep its file name.
- List the new artifact and check that every file is there. If a copy was interrupted, finish the same artifact.
- Attach the new ID to the project work. If the write is stale, read the work again and reuse the new artifact.
- Keep your copy when you will reuse it. For a move, delete the source only after the copy is checked and the owner has agreed to remove it.
