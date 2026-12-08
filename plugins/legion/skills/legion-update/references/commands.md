# Update commands

Run the forced check:

```text
legion update --check --force
```

The result includes the installed and available versions and the update command, `legion update`. "Installed" is the version of the legion plugin that the `legion` command was installed from. Use the versions in the owner conversation; keep the command internal unless the owner asks for it or must run it themselves. The forced check bypasses the daily session-start cache. Checks read the `stable` branch of `BlackGad/ps-legion-marketplace`, which moves only with a published release. `legion update` follows the track the install was added with; to switch between release and main, uninstall, then install.

Update covers registered accounts and the default folders of stock CLIs on PATH. Status lists these default folders as outlanders. Before asking for approval, read `skills/legion-<tool>/SKILL.md` and its plugin/update reference for each targeted tool. Stop if the tool skill is missing. Explain the documented update scope, including whether it can refresh other marketplaces in a target folder.

## Update your launched overseer session

From the repository, after saving the handoff and notifying the owner, run:

```text
legion update --self --yes
```

On Copilot, add `--session-id <id>` using the current conversation ID from `/session id`. Legion checks the lease holder, saved launch and registered launcher before queuing the update. After applying the update, the worker uses the installed Legion command to reopen the same conversation with the saved Guardian and account. On Windows, Legion opens a Windows Terminal tab if `wt` is on PATH and the tab arguments contain no semicolons. It opens a minimized console if Terminal is skipped or `wt` reports a launch failure. If `wt` exits successfully without a startup acknowledgment from the tab, the request times out and the current overseer stays open. The repository must still name that Guardian. Leave the lease in place and let Legion stop the session. The launcher exits successfully for the planned stop.

Take the lease from the relaunched session as described in [takeover](../../legion-overseer/references/takeover.md). Then read `.legion/temp/self-update.log` and report the result line on every connected channel. A command failure names the command in that line, and the local log also holds its exit code and the last output lines. The worker ends stalled child commands. An update failure still leads to a relaunch when the old session has stopped. The worker records whether the replacement takes the lease within 90 seconds and exits after checking it. On a relaunch failure it tries the saved Telegram or Teams channel if the Guardian still owns it and records the delivery result. Teams notices are sent only after the old launch has stopped. Worker diagnostics, including import errors during startup, are in `<home>/.legion/temp/self-update.err`. The command prints `Checking installed tools for changes...` and a `checked:` line per probe; the check gives up after about 90 seconds in total (a catalog download can add its own short limit) and reports that it timed out while the overseer keeps running. If the command prints `skip: self-update (already current)`, report it and continue in the current session. If the request is refused, report the reason and any listed process IDs in the current session. For manual recovery, open Legion in the same repository and read the handoff and result.

## Plain owner update

On Windows, after the owner's yes, tell them to close the Legion session, run `legion update` from a terminal, then run `legion` in the repository. The update refuses before making changes if it finds a registered ancestor. The owner runs the update themselves.

On macOS and Linux, after the owner's yes, run `legion update --yes`. The flag skips the single `Apply? [y/N]` question for the whole plan, including missing plugin copies. Restart the starting session afterwards to load the new skills.

If the check fails, explain the failed check and offer the bootstrap update from the technical reference's Installer parameters section. It still requires the owner's yes. On Windows, give the owner the PowerShell command to run in a terminal after closing the Legion session.

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main/install.ps1))) -Update
```

The bootstrap announces preparation, then runs `legion update` through uv. Use `--update` after `sh -s --` on macOS and Linux. The update shows the plan and asks for confirmation in the terminal. If the owner declines, the prompt to retry names `-Yes`, the PowerShell bootstrap flag.

Before asking for approval, run `legion update --dry-run` and relay each dispatch warning to the owner. Warnings appear when the update plan has changes. The preview and approved update print a `checked:` line per finished tool command. If a command times out, report the command named in the `timed out:` line and the final result. During application, the result also says earlier steps may already be applied and it is safe to run the update again. On Windows the approved update runs in a terminal outside the session. Elsewhere it runs with `--yes`. An approved plain update gives registered sessions and starting or running dispatches with a recorded process identity up to 30 seconds to exit. The preview and stop wait also include verified runners that survived a previous force-stop, even after the dispatch is closed. The update attempts to end those runners again and refuses while they survive, giving their dispatch IDs and PIDs. It records surviving dispatches whose runner identities match the journal as stopped before attempting to end their process trees, including those of unregistered runners. Read each outcome with `legion wait <id>`, settle any outstanding SSH result with `legion collect <id>`, and close it with `dispatch_close` while holding the dispatch repository's current lease. Codex must send the request's thread ID. A force-stopped local run retires its worktree. Rerun it from its brief under a new dispatch ID in a fresh worktree. Self-update refuses if dispatch runners remain and leaves the runners and their journal rows intact. If Legion reports sessions still running, ask the owner to close them and run it again.

Update stops idle Contained build containers as well as running members. If cleanup is pending, retry shortly while startup finishes or once the same Docker engine is available. If the recorded engine and its containers are permanently gone, ask the owner to run `legion forget-container <id> --engine-gone` from a host terminal for each affected dispatch ID, then retry update.

Uninstall, purge and their dry runs name active dispatches and refuse removal. Let those dispatches finish before retrying. See [uninstall and purge](../../../../../docs/reference.md#uninstall).

The bootstrap and the installed command on macOS and Linux display uv's progress and the result in the terminal. A failed foreground uv install exits with status 1. On Windows, the installed command can schedule its own replacement after it exits. The terminal shows the log path and asks the owner to restart after replacement succeeds. Check `<home>/.legion/temp/uv-tool.log` for the uv exit code or a handover error before reporting success. `legion status` flags a failed handover and points to the log. An update with no work says Legion is already up to date and exits without a question. If the owner selects a checkout with `--source`, the plan names that checkout and applies content changes at the same version. A failed target has a `failed: <reason>` result row. Other targets continue, and uv uses the newest successful copy. Read the final result and the table before reporting success.
