# Install Antigravity CLI

On macOS and Linux, `legion tool install --tool agy` shows the owner the installation command when the CLI is missing, even with `--yes`. Leave it for the owner to run. Legion has no Windows installer for Antigravity.

```sh
curl -fsSL https://antigravity.google/cli/install.sh | bash
```

Registration, sign-in, dispatch and quota checks require stock `agy` 1.5.30 or later on PATH. `agy --version` must print just the version number. If the check fails, ask the owner to check the installation on PATH and update it if needed, then retry the original command. Legion installs no plugin in Antigravity.
