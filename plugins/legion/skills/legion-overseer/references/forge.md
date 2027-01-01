# Draft pull request

Why: the owner should see at once that work has started, what it is for and how far it is, without asking. Question it answers: where does the owner look for progress? Keep: one draft PR or MR per branch of work, opened at once, whose description is a live progress page. Done looks like: the page matches the handoff after every task change, and the PR is marked ready only when it is ready to merge.

## Forge

Read `git remote get-url origin`. A host of github.com (or a GitHub Enterprise host) is GitHub (`gh`); a GitLab host is GitLab (`glab`); `dev.azure.com`, `visualstudio.com` or a `_git` path is Azure DevOps (`az repos`). If the forge is unknown, the CLI is missing or it is not logged in, tell the owner once what is missing and continue without a draft. Never log in or install for the owner without their yes.

## Open

After the branch exists, check the Git identity. If the branch has no commit of its own, make an empty start commit (`git commit --allow-empty -m "chore: start <purpose>"`). [Check the commits and page](#check-commit-attribution) before pushing and opening the draft with the progress page as its description.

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

This is an edit, never a push, so it starts no CI run. Task commits stay local until the next authorized push, as [pending results](pending-results.md) says. Before every write, read the whole page for the [footer](#check-commit-attribution); the commits need a new check only when there are new ones.

## Check commit attribution

Run these in the repository you are publishing. Replace `<base>` with the fetched target branch, normally `origin/main`; for a stacked branch, use the branch below it.

```text
git config user.email
git rev-parse --verify --end-of-options '<base>^{commit}'
git --no-pager log --no-notes --no-show-signature --format='%h %ae%n%(trailers:key=Co-Authored-By,unfold=true)%n%B' '<base>..HEAD' --
```

Stop if the email is missing or blank, the base is unknown, or a command fails. For every commit, compare the author address on its first line with the configured address. The next field, read by Git's trailer parser, must be empty. Read each commit message and the entire proposed pull request body before publishing. Look for any line starting with `Generated with`, ignoring case, leading whitespace and an optional 🤖 prefix. Resolve any findings before pushing or writing the body.

## Ready

Mark ready only when the branch is ready to merge: gates green and the required review complete. The owner merges. When you mark it ready, add the merge under `## Needs you` with `Answers: Done | Not now` and save the handoff. Follow [Owner questions](communication.md#owner-questions) when the answer arrives.

| Forge | Mark ready |
| --- | --- |
| GitHub | `gh pr ready <pr>` |
| GitLab | `glab mr update <mr> --ready` |
| Azure DevOps | `az repos pr update --id <pr> --draft false` |
