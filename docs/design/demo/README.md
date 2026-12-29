# Playable demo

Play the pages in [Guardians and their context](../guardians.md), [Post](../post.md) and [Console output](../console.md). The demo keeps invented state in two ignored `*-state.json` files beside the script. Tools, messages, key changes, and repository setup are simulated. Use invented text for every token prompt.

[work-items.html](work-items.html) is a separate clickable drawing for [Work items and artifacts](../work-items.md). It needs only a browser.

## Start

The launcher uses [uv](https://docs.astral.sh/uv/) with Python 3.12 and the demo's pinned requirements. With those already cached, set `UV_OFFLINE=1` to run offline.

```powershell
.\demo.cmd sample
.\demo.cmd
```

You can call `demo.cmd` by its path from another folder. On Linux and macOS, run these from the demo folder:

```sh
uv run --no-project --python 3.12 --with-requirements requirements.txt python legion.py sample
uv run --no-project --python 3.12 --with-requirements requirements.txt python legion.py
```

- **Sessions.** Enter on a recent session to return to its conversation. Press `R`, `P` or `X` to rename, pin or delete it. Choose **Continue on another account** to pick a session and an account, or press `A` on a session row to go straight to its account picker. Use `sample --many` for a longer list or `sample --no-accounts` for the account setup hint.
- **Try a chat.** This page stands in for an open chat in a tool, and is only in the demo. Say `start overseer`, pick river, then try `rename session shop checkout`, `read shop`, `fix login in shop`, or `check mail in blog`. Say `review the change in shop` to try delegation. To trigger notes compaction, repeat a long note using `remember` followed by the note.
- **Inbox.** Open a letter to see its conversation. Sample letters `101a` and `101b` move together when you give either of them to another Guardian.
- **Channels.** Try a test message in a topic, enable orders with the typed answer `yes`, change its repository, then try an earlier reply. The bot is `@my_test_bot` and the own program is `fern.example`. Its key page lets you simulate first use, expiration, or stopping the old key. For repository prompts, use `X:\demo\shop` or `X:\demo\blog`. Tab completes the invented paths, including `X:\demo\shop\src`.
- **Exit.** Press Esc to go back. On the first page, Esc asks “Leave Legion?” and selecting **Exit** leaves at once.

## Plain commands

Use `session list`, `guardian list`, `inbox list`, `status`, or `limits` after `demo.cmd`. For example:

```powershell
.\demo.cmd session list --width 70 --no-color
.\demo.cmd inbox list --json
.\demo.cmd session rename 7c1e "shop checkout"
.\demo.cmd mcp overseer
.\demo.cmd mcp overseer --guardian river --chat shop-demo
```

The shell tool lists short IDs and returns the call ID only when it attaches to or starts a session. Give that ID to `--session` together with `--title` or `--handoff` to change the calling session. `post` has plain commands to prepare a purpose, rename or remove a topic, revoke orders, and remove a channel. Review prepared purposes and pair channels in the interactive window. `reset` clears only the demo state.

## Scripted plays

Run these from the demo folder. The scripts use separate scratch state. Pass a group name to run just that play or use `--pictures 70` or `--pictures 120` to save text pictures under `.legion/temp/` in the checkout.

```sh
uv run --offline --no-project --python 3.12 --with-requirements requirements.txt python check.py
uv run --offline --no-project --python 3.12 --with-requirements requirements.txt python check_legion.py
```
