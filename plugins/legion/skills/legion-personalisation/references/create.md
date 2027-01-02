# Set up, add or remove accounts

Use [legion-overseer](../../legion-overseer/SKILL.md) to read account settings and existing workers and to dispatch work.

“Secured”, “isolated”, “sandboxed”, “safe” and “contained” mean a local container. “Simple”, “generic”, “default” and an unqualified account request mean local. “Remote” or “add my spare PC” means SSH. Ask for the tool or worker alias if unclear. Use a unique account ID that does not conflict with an installed command. Configure an account's CLI program through its tool skill.

## Approve setup

Give the owner one actionable plan in plain words. One local account can lead the work and run members. Ask which supported tool the owner wants for their first account and ask once for approval of the installs on the displayed plan. Reuse approval already given for those installs. A local or container add that needs no install can proceed on the owner's add request. An SSH add or deploy needs the owner's yes to the preview. Explain any blocker and report setup as incomplete if a required install fails or is declined.

## Account commands

With no accounts, **New session** points to `legion account add`. Install and `legion account add` show the tools and prerequisites, with an example when a tool is found or its install recipe can start. Use `legion account add <tool> <name>` with a label that starts with a lowercase letter and uses lowercase letters, digits and hyphens. An unknown tool gets the list and, when Legion recognizes the tool at the start of the word, a corrected command.

The owner can also choose **Status → + Add an account** in the Legion menu. The menu shows the tools and the local add plan. After the owner approves and adds the account, it opens sign-in and returns to Status. For a tool that shares one sign-in, the existing account's choices include switching accounts. Legion asks before signing out when the tool supports it, or shows the owner how to sign out inside the tool.

If the name is unusable, the owner can edit it or press F2 to take the suggested name. Ctrl+C ends the current step and returns to Status.

Before the first Guardian exists, `legion status` tells the owner how to add an eligible local account or open their project in Legion. Use the printed commands with their `--home` option if shown. If status includes a sign-in command, the owner can use it if they still need to sign in. The first `legion` in their project asks the questions it needs to help create their Guardian.

For a Guardian that needs its name and duty, start that Guardian in a terminal. The launcher offers defaults and keeps the existing Guardian ID. See the [launcher guide](launcher.md).

1. Preview `legion account add <tool> [<id>]` for a local account, append `--container default` for Legion's default container or `--container <name>` for a named environment, or append `--remote <alias>` for SSH. Use closed input to read the preview without applying. Legion shows any pending settings and notes files, profile work and missing prerequisites. It picks a free ID when the owner leaves it open.
2. For a container, tell the owner it needs two programs besides Docker (Docker Desktop is enough for the engine). The first is the Dev Container CLI, `devcontainer`. Legion uses it to create a fresh container for each run. The second is Node.js 22.12 or newer, which that CLI needs. If either is missing, offer the install, `npm install -g @devcontainers/cli` or the Node.js LTS installer, and run it only after the owner's yes. Then confirm `devcontainer --version` works. Have the owner follow any other prerequisite instructions addressed to them and preview the same add again. On native Linux, use a UID 1000 login and a local Docker engine without user namespace remapping. When ready to apply, run the exact printed apply command with its ID and approval code. At an interactive terminal, one `y` at `Apply? [y/N]` applies the displayed plan. An empty or closed answer declines. If an add fails, follow the printed guidance. Leave the occupied folder in place.
   For a container account, Legion prepares the tool's default image at first sign-in even for a named environment.
3. If the default Windows CLI install offers another method, follow [Retry a Windows CLI install](#retry-a-windows-cli-install) and preview account setup again when the CLI is available. When setup is ready for sign-in, the owner runs `legion account signin <id>`. After local subscription sign-in, Legion reports what the account's limit reader could confirm. The tool's account guide says what proves sign-in. If Legion reports a missing or changed identity, have the owner sign in again.
4. Use `legion install` for whole-home repairs. The owner can also choose **Repair** under **Legion views** on Start, or on the Status page. Install covers plugins, settings, missing notes, registered local profile repairs, the command, PATH and its version record. If settings are missing and install can restore the last good copy, Start and Status offer Repair in place of first-account guidance. For damaged settings, it keeps the original and offers to remove unknown fields, restore the good copy or start with defaults, depending on what it finds. Preview with `--dry-run` and follow [setup approval](#approve-setup) before applying with `--yes`. Add scopes that work to the selected account profile. The tool's account guide explains which profile entries Legion prepares. Install skips entries already in place. If it reports a linked profile file, have the owner replace the link with a regular file and repeat install. Put `--home <home>` before the verb to use an alternate home. Expand `~/` against that home.
5. Remove an account with `legion account remove <id>` (add `--forget` for a lost worker) and rename it with `legion account rename <id> <new-id>`. Rename and remove keep any dedicated config folder and print its location. A fixed profile stays with the tool. Removal clears the verified sign-in pin when Legion knows the binding. Ask before changing or deleting that folder. For Foundry account creation and changes, use [model mapping](foundry-models.md). To remove Legion itself, use `legion uninstall`, then read the results table and any reported handover log. The table names the Legion plugin setup removed from each CLI folder. Use `legion uninstall --purge` when the owner asks to remove the `.legion` data folder after uv succeeds. Purge always asks separately about the knowledge hub. The standard CLI folders can still contain caches managed by their CLIs.

When install reports that the installed command is unavailable on PATH, follow the printed instructions. If an account blocks `legion install --no-knowledge`, knowledge stays on. Fix or remove the named account and repeat the command.

When install creates personalisation in the owner's terminal, the owner chooses local member access after approving the plan. Full access is preselected. Everything works and agents can change all that the owner can. Under Limited, agents write only in their own places, as far as their tool can keep this, and some work may fail. With `--yes` or without a terminal, install reports Full access and leaves the choice unset. The owner can change it under Options → Local members → Access. A repeat install or update skips the question.

The install plan includes starting the Legion service at login when setup is needed and login start is available. If the command lacks the service or its libraries, the plan includes replacing the command even at the same version. Legion prints one skip line when login start is unavailable. A direct `legion service register` exits 11 in that case. If Legion prints a service registration warning, tell the owner to run the retry command from their login session. It includes `--home` for a custom home. If only registration is needed, their open sessions stay open. Uninstall stops if it cannot remove an existing service from login start.

### Retry a Windows CLI install

When winget is unavailable or the default install fails and Legion offers alternatives, use the selected tool skill for supported methods and exceptions. Ask the owner whether to stop or choose a method. Preview the chosen method with `legion tool install --tool <tool> --method <method>` without downloading anything. Show what the preview will do and retry with the same method and `--yes` only after the owner's explicit yes. A refusal stops the install and any account setup waiting on it for this session. Ask before installing any prerequisite. Recheck installation as the tool guide describes.

### SSH worker accounts

Use the [Remote workers checklist](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#remote-workers) for prerequisites, sign-in, recovery and removal.

Give the owner `legion remote setup <alias>` to run in their own terminal. They run the printed command as the REMOTE administrator and confirm the host key fingerprint. Wait for them to confirm SSH works before previewing account add or deploy.

- Add with `legion account add <tool> [<id>] --remote <alias>`. Give the owner the command under `Next: sign in to your account`. Prepare or update with `legion remote deploy <alias>`.
- If deploy lists an account only on the worker, use the add command with its ID to keep it. To drop it, add it first and then run `legion account remove <id>`. If deploy says an account is missing from the worker's list, check the worker. Restore any existing account as a standard local account of the same tool in `~/.legion/agents/<id>`. Use `legion account remove <id> --forget` only if the account is gone from the worker. Then rerun deploy.
- “Update the remote machine” means deploy to the named worker or the only enrolled worker. Ask which worker if several fit.
- Preview with closed input. After the owner's yes, run the exact `Apply with:` command. If work remains and approval no longer matches, show the new preview and ask again. An already-current add reports a skip.
- If the preview refuses the worker identity, give the owner the refusal and its next step before asking for approval.
- If deploy reports different account lists, show which side has each account and use the recovery commands it prints.
- If the preview names a refused SSH setting, check the host and system-wide SSH config. Follow the [SSH configuration guidance](https://github.com/BlackGad/ps-legion-marketplace/blob/main/docs/reference.md#resolve-an-ssh-configuration-refusal).
- After sign-in, the owner supplies the tool version if the overseer asks for it. Dispatch the owner's first task or use the [worker check brief](worker-check.md) on the new account. Wait for the task and collect its result.

For any ready account, reuse the printed ID. Tell the owner what opens and where the login stays, then put the printed sign-in command on its own line. Share the selected tool's provider sign-in instructions for Foundry.
