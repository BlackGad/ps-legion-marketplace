# Playable demo

A mock of the interactive `legion` pages described in [Guardians and their context](../guardians.md), [Post](../post.md) and [Console output](../console.md). Accounts, limits, bots and sessions are invented. It starts no tool, sends no message and opens no connection. It keeps what you enter in two `*-state.json` files in this folder, which Git ignores.

This folder is temporary. Remove it when `legion` has these pages. The documents decide where the demo and a document differ, and no product code imports from here.

## Start

You need [uv](https://docs.astral.sh/uv/). The first start downloads Python 3.12 if needed, and the libraries. Nothing is installed into the repository.

```powershell
.\demo.cmd
```

On Linux and macOS, from this folder:

```sh
uv run --no-project --python 3.12 --with-requirements requirements.txt python legion.py
```

| Command | What it does |
| --- | --- |
| `.\demo.cmd` | The interactive pages |
| `.\demo.cmd sample` | Replaces the demo data with two Guardians, three sessions and some channels |
| `.\demo.cmd reset` | Clears the demo data, like on a new computer |
| `.\demo.cmd limits` | The limits table as a plain command |
| `.\demo.cmd mcp overseer` | What a chat gets when the owner says "start overseer" |
| `.\demo.cmd post` | Channels as plain commands |

Do not type a real bot token. Any text works.

## Not in the demo

- `--json`, `--no-color`, and the layout for a very narrow window
- Renaming a session from a chat
- Letters for a repository, and delegating to another Guardian
- Changing the token of a bot, and two keys working at the same time

## Check

`check.py` and `check_legion.py` play the pages with scripted keys and use their own temporary data:

```sh
uv run --no-project --python 3.12 --with-requirements requirements.txt python check.py
```
