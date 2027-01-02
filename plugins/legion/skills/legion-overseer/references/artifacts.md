# Artifacts

## Before deciding

Artifacts can already hold the answer, an approved detail or finished research, so read them before you ask the owner or research again. For a question, first find the item in the goals and backlog reads, with `all=true` for finished work. If none fits, list the project's artifacts and your own.

Use [goal or backlog show](read-tools.md#strategy) to see the item's artifacts and those of its parents. Scan titles and descriptions first and open only the files that bear on the question, using the returned folders and file names. Name the artifacts you used in the answer or brief. A member cannot open artifact folders, so [attach the files it needs](task-loop.md#dispatch-attachments) to the brief.

Follow the owner's newest words first, then the approved artifact, then research. When an artifact no longer fits, tell the owner what does not fit and update that same artifact to what is now agreed. Reuse finished research and check only what may have changed. If a needed file is missing or damaged, tell the owner and leave any conclusion that depends on it open.

## Save for later

Save a report and its evidence, a drawing, a decision, notes or useful links when someone will open them again, as soon as they are made or the owner agrees to them. Say in the description what the owner agreed to. [Attach them to the item](strategy-writes.md#add) when there is one. Leave scratch and raw logs in temp and take lessons to the [knowledge hub](../../legion-knowledge/SKILL.md). Keep secrets and private data out.

To keep a readable letter and its files, call `artifacts` with `action: keep` and its `letter_id`. Use the letter's project or your own Guardian scope if it belongs to you. The files keep their folders. The text goes in `letter.txt`. A repeat returns the existing artifact.

To hand over an artifact's files, [send its ID in a letter](inbox.md).

Use `artifacts` in the project's chat for project work. For reports, designs and research without a project or whose project is still unclear, use `scope: guardian`. For each artifact of your own, keep one line in your handoff, or in your Guardian notes when it must outlive the work, with its title, ID and when to open it. Keep the content in the artifact. Pass the call ID as `session` for changes and for the Guardian's own list.

Use `create` with a short title and a description, then `add_file` with an absolute local path or with a descriptive name and text. Put links in a Markdown file with words that say what each link opens. Use `list` for the artifact ID and exact file names. When files belong in groups, give a name with its folders, such as `drawings/phone/menu.html`, at most three deep. Reuse a tag from `tagsInUse` when it fits. Set `pinned` when the owner asks.

When the owner opens an HTML file in the dashboard, its inline scripts run in a closed frame.

In the browser, fenced Mermaid blocks in Markdown and `.mmd` and `.mermaid` text files open as diagrams with a **Source** switch.

## Cleanup

Legion keeps no copy of a deleted artifact or file, so delete only what the owner chooses and keep the rest. Ask before removing a file.

When filing outside close-out or a backlog sweep returns a nonempty `unusedArtifacts` list, show the whole list and ask once which artifacts to delete. At close-out or in a backlog sweep, collect the lists from all filings and add your own artifacts that neither your Guardian notes nor your handoffs point to. If there are candidates, ask once at the end of the sweep or, when there is no sweep, at the end of close-out.

Before deleting an artifact on any other occasion, list it by ID and name its users when you ask. If the answer omits `usedBy`, keep the artifact until you can check its users.

When Legion names a damaged artifact, stop changing it and show the owner the problem and the folder so they can repair it.

## Take your artifact into a project

- List the artifact in your own scope with its ID. Keep its folder, file names, title, description, tags and pin.
- In the project's chat, create a project artifact with the same title, description, tags and pin.
- Add each file by its absolute path from the source folder. Keep its file name; for a file in a folder, give that whole path as `name`.
- List the new artifact and check that every file is there. If a copy was interrupted, finish the same artifact.
- Attach the new ID to the project work. If the write is stale, read the work again and reuse the new artifact.
- Keep your copy when you will reuse it. For a move, delete the source only after the copy is checked and the owner has agreed to remove it.
