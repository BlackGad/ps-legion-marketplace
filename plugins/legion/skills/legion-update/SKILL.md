---
name: legion-update
description: Use when the owner asks about legion updates or wants to update legion, or the session notice says a newer legion is available; never in member mode.
---

# Update legion

Never use this skill in member mode. Plain updates work without repository setup or an overseer lease. A session notice offers an update. The owner authorizes the update.

Speak to the owner in plain words. Show a command only when they ask for it or must run it themselves.

Keep the update and recovery moving by dispatching the cheapest authorized member with the capability to prepare the update, summarize release notes, run smoke checks and verify the result. Use the overseer's [dispatch checklist](../legion-overseer/references/task-loop.md#dispatch-checklist), and supply the release information, allowed checks and safe copies of relevant evidence in the member's assigned worktree. Use the normal [member host boundary](../legion-member/SKILL.md#host-safety). The overseer handles the work directly if no authorized member is usable. The overseer retains the owner's approval, the restart, the lease and delivery to the owner.

1. Run a fresh check, even after a session notice, using [commands.md](references/commands.md).
2. Tell the owner the installed and available versions. If no newer version is available, say so and stop. If the check fails, explain that the versions could not be confirmed; use the fallback in the reference without claiming a version you could not read.
3. Before asking to restart your own launched overseer session, let running members finish or record them and their next steps in the handoff. Wait for their sessions to close before running self-update. Use the owner's yes if they already gave it, or ask whether they want to update. If they decline, stop. For a self-update, save the handoff, keep the lease, and tell the owner on every channel that you are about to restart. Use the [self-update procedure](references/commands.md#update-your-launched-overseer-session). Let Legion stop and restart you.
4. When you come back, take the lease as described in [commands.md](references/commands.md). Read the handoff and update result, collect the member's smoke-check and verification evidence, and report on the console and every connected channel. Continue the saved work after reporting. If the restart is refused, follow the manual recovery in the reference. For a plain update, follow the terminal and result instructions in the reference. After it succeeds, ask the owner to run `legion` in the repository.
