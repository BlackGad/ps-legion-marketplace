# Codex CLI installation hint

When `codex` is missing, run `legion tool install --tool codex` to inspect status and the platform-specific official install command internally. Show commands only when requested or when the owner must run them themselves. Ask the owner whether to install Codex CLI; Only after an explicit yes, run the same command with `--yes`; it checks installed state before changing anything. If the owner declines, stop the account flow for this session.

If installation reports a new terminal is needed for PATH, ask the owner to open one and recheck status. Then repeat the setup step in [accounts.md](accounts.md): setup installs legion before login, and the owner logs in themselves when its table says `log in`. Never read credentials or tokens.

If winget is unavailable or fails, follow the [method choice](../../legion-repository/references/tools.md).

## Platform methods and integrity

On Windows, Node is not required. The default/`--method winget` uses `OpenAI.Codex`. Explicit `--method msi` and `--method zip` both run the official [install.ps1](https://chatgpt.com/codex/install.ps1), which redirects to `https://releases.openai.com/codex/install.ps1`. The vendor manages `%LOCALAPPDATA%/Programs/OpenAI/Codex/bin` and its PATH entry; no administrator is needed.

The official script verifies payload SHA-256 using release metadata asset `digest` and package checksums.

On macOS and Linux, no Node.js is needed. After approval the recipe runs the official standalone installer from the [Codex README](https://github.com/openai/codex#installing-and-running-codex-cli), `curl -fsSL https://chatgpt.com/codex/install.sh | sh`, with `CODEX_NON_INTERACTIVE=1` so it never asks. It runs as one `bash -c` command with empty input and `pipefail`, so a failed download fails the install and the caller's terminal input is never read; bash must be present.

For a container account, the tool Dockerfile installs Codex from the official Linux musl release bundle for x86-64 or ARM64. It places `codex` and its code-mode host in `/usr/local/bin` alongside the exec server when the bundle declares one. An HTTP 404 for the bundle selects the standalone binary. Other download or archive errors stop the build.

The Dockerfile uses the `rust-v<version>` release tag when given the detected host version in `TOOL_VERSION` and checks it against the `codex-cli <version>` output line. If the host command is absent and no verified image matches, it uses GitHub's latest release. [Codex release assets](https://github.com/openai/codex/releases/latest)
