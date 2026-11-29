# Draft pull request

Why: the owner should see at once that work has started, what it is for and how far it is, without asking. Question it answers: where does the owner look for progress? Keep: one draft PR or MR per branch of work, opened at once, whose description is a live progress page. Done looks like: the page matches the handoff after every task change, and the PR is marked ready only when it is ready to merge.

## Forge

Read `git remote get-url origin`. A host of github.com (or a GitHub Enterprise host) is GitHub (`gh`); a GitLab host is GitLab (`glab`); `dev.azure.com`, `visualstudio.com` or a `_git` path is Azure DevOps (`az repos`). If the forge is unknown, the CLI is missing or it is not logged in, tell the owner once what is missing and continue without a draft. Never log in or install for the owner without their yes.

## Open

After the branch exists: if it has no commit of its own, make an empty start commit (`git commit --allow-empty -m "chore: start <purpose>"`). Run `legion check push --repo <repo> --base <base> --body <page>` (it fails on an attribution trailer or footer and on a foreign author), then push and open the draft with the progress page as its description.

| Forge | Open as draft |
| --- | --- |
| GitHub | `gh pr create --draft --base <base> --title "<conventional subject>" --body-file <page>` |
| GitLab | `glab mr create --draft --target-branch <base> --title "<conventional subject>" --description "$(cat <page>)"` |
| GitLab (PowerShell) | `glab mr create --draft --target-branch <base> --title "<conventional subject>" --description (Get-Content -Raw <page>)` |
| Azure DevOps | `az repos pr create --draft true --target-branch <base> --title "<conventional subject>" --description "$(cat <page>)"` |
| Azure DevOps (PowerShell) | `az repos pr create --draft true --target-branch <base> --title "<conventional subject>" --description (Get-Content -Raw <page>)` |

The title is a conventional commit subject. Keep the page file under `.legion/temp/`.

## Progress page

The description is the purpose in one or two plain sentences, then the numbered task checklist (see [task numbering](../SKILL.md#terms-and-work-size)). Edit it at every task change: started, finished, added, dropped. Write the page file, then update:

| Forge | Update the description |
| --- | --- |
| GitHub | `gh pr edit <pr> --body-file <page>` |
| GitLab | `glab mr update <mr> --description "$(cat <page>)"` |
| GitLab (PowerShell) | `glab mr update <mr> --description (Get-Content -Raw <page>)` |
| Azure DevOps | `az repos pr update --id <pr> --description "$(cat <page>)"` |
| Azure DevOps (PowerShell) | `az repos pr update --id <pr> --description (Get-Content -Raw <page>)` |

This is an edit, never a push, so it starts no CI run. Task commits stay local until the next authorized push, as [pending results](pending-results.md) says. Run the same push check on the page before every write.

## Ready

Mark ready only when the branch is ready to merge: gates green and the required review complete. The owner merges.

| Forge | Mark ready |
| --- | --- |
| GitHub | `gh pr ready <pr>` |
| GitLab | `glab mr update <mr> --ready` |
| Azure DevOps | `az repos pr update --id <pr> --draft false` |
