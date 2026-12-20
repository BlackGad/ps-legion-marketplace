# Copilot CLI installation hint

Local member dispatch requires Copilot CLI 1.0.125 or later. If Legion cannot read the version, check the selected account's executable. If the version is too old, update the CLI with the owner's approval, then dispatch again.

For a new profile, start with [account setup](accounts.md). It shows one plan for the profile and any missing prerequisites.

For a program-only install, use `legion tool install --tool copilot` to preview the install method and check whether Copilot CLI is already installed. Show commands when requested or when the owner needs to run them. Offer Node.js only where the platform recipe requires it. Apply the same command with `--yes` only after the owner approves the plan. If the owner declines, stop the install and any account setup waiting on it for this session.

If installation reports a new terminal is needed for PATH, ask the owner to open one and recheck status. If an account setup is waiting, return to [legion-personalisation](../../legion-personalisation/SKILL.md) to finish it before the owner logs in. Only the owner signs in. Never read credentials or tokens.

If setup cannot install legion, after the owner's yes, run `legion run --account <id> -- plugin marketplace add BlackGad/ps-legion-marketplace#stable`, then `legion run --account <id> -- plugin install legion@ps-legion-marketplace`.

If winget is unavailable or fails, use [legion-personalisation](../../legion-personalisation/SKILL.md) for choosing, previewing and approving a Windows CLI retry. If the wiki plugin is absent, use [legion-knowledge](../../legion-knowledge/SKILL.md) for the Markdown fallback.

## Container image

The packaged Linux image uses the official release for the detected host version, or latest if the host command is absent. It verifies the download against the release's `SHA256SUMS.txt` and needs no Node.js. Legion refuses an image older than 1.0.125 before reserving a run. The container uses the dedicated account at `COPILOT_HOME=/member/account` and an empty GitHub CLI config directory.

## Platform methods and integrity

On Windows, when Node is already available, the recipe uses `npm install -g @github/copilot` before any explicit method, including `winget`, `msi` or `zip`. This route delegates package integrity to npm. Without Node, native Windows methods do not require it: winget uses `GitHub.Copilot`, `msi` downloads `copilot-x64.msi`, and `zip` downloads `copilot-win32-x64.zip`.

The native downloads use the [github/copilot-cli releases](https://github.com/github/copilot-cli/releases) latest API at `https://api.github.com/repos/github/copilot-cli/releases/latest`. Asset `browser_download_url` supplies the URL and `digest` supplies `sha256:<hex>`. A missing hash stops installation. A mismatch deletes the download before execution or extraction. The MSI uses `/qn /norestart ALLUSERS=""` to install into the user's local app data without elevation. The ZIP has `copilot.exe` at its root and is extracted to `~/.legion/tools/copilot/`. Legion adds that folder once to the user PATH. Open a new terminal afterwards.

On macOS and Linux the recipe needs Node.js and runs `npm install -g @github/copilot`. Ask before installing that prerequisite; failure stops the approved install.

## SSH worker CLI

Preview `legion remote deploy <alias> --tool copilot` and ask the owner to approve the plan before applying it. Other tools can be included with their own `--tool` flags. Windows workers use the official ZIP, verified by its SHA-256 digest and installed under `~/.legion/tools/copilot`. Deploy refreshes that copy and checks its version. Linux and macOS workers use npm and require Node.js 22 or later and npm on the SSH PATH, with a writable global install folder and its `bin` folder on PATH. If the check fails, ask the owner to set up the prerequisites for the worker login, then preview again. Copilot accounts and member runs over SSH require Windows. Use a Legion build on both sides that supports Windows Copilot placement.
