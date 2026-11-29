# Offline voice setup

Use the [Legion home](../../legion-overseer/references/task-loop.md#run-command) for `<home>`. Create `<home>/.legion/temp/voice` for the local scripts, generated audio, packages and models. The shell settings below keep uv's cache in `uv-cache/`, any Python uv manages for voice in `python/`, and the Hugging Face cache in `hf/`.

## Prerequisites

Check `uv --version` and `ffmpeg -version`. For missing uv, show the [official uv install instructions](https://docs.astral.sh/uv/getting-started/installation/) for the owner's system. For missing ffmpeg, show the matching install hint.

| Platform | Install hint |
| --- | --- |
| Windows (WinGet) | `winget install --id Gyan.FFmpeg --exact` |
| macOS (Homebrew) | `brew install ffmpeg` |
| Debian or Ubuntu | `sudo apt install ffmpeg` |

For another Linux distribution, use its package manager. [FFmpeg downloads](https://ffmpeg.org/download.html)

The scripts use Python 3.12 or newer. If there is no compatible Python, include uv's Python download in the work the owner approves.

## Voice shell

Use these settings in the shell that runs the scripts. Save only the scripts needed for [hearing](hearing.md) or [speaking](speaking.md) in the voice folder.

**POSIX shell**

```sh
cd '<home>/.legion/temp/voice'
export UV_CACHE_DIR="$PWD/uv-cache"
export UV_PYTHON_INSTALL_DIR="$PWD/python"
export HF_HOME="$PWD/hf"
```

**PowerShell**

```powershell
Set-Location '<home>\.legion\temp\voice'
$env:UV_CACHE_DIR = Join-Path $PWD 'uv-cache'
$env:UV_PYTHON_INSTALL_DIR = Join-Path $PWD 'python'
$env:UV_PYTHON_INSTALL_REGISTRY = 'false'
$env:HF_HOME = Join-Path $PWD 'hf'
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONUTF8 = '1'
```

The first run can download packages and, for hearing, the Whisper model. After the files are cached, add `--offline` to `uv run` and set `HF_HUB_OFFLINE=1` in the same shell. [uv environment variables](https://docs.astral.sh/uv/reference/environment/) · [Hugging Face offline mode](https://huggingface.co/docs/huggingface_hub/en/package_reference/environment_variables#hfhuboffline)
