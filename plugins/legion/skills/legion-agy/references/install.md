# Install Antigravity CLI

If the CLI is missing, `legion account add agy agy-a` shows the installer and asks before running it. For standalone installation, preview with `legion tool install --tool agy` and add `--yes` after the owner approves. On Windows the recipe uses WinGet. If WinGet is unavailable, the owner can choose Google's PowerShell installer with `legion tool install --tool agy --method zip --yes`. On macOS and Linux the recipe runs [Google's shell installer](https://antigravity.google/cli/install.sh).

Use `agy --version` to check the installation. Dispatch requires 1.6.7 or later. Have the owner update an older installation before retrying. Then [register the account](accounts.md).
