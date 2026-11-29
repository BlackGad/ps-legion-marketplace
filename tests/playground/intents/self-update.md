---
covers: plugins/legion/src/legion/cli/*, plugins/legion/src/legion/core/_stop_event.py, plugins/legion/src/legion/services/accounts/*, plugins/legion/src/legion/services/channels/_overseer.py, plugins/legion/src/legion/services/installation/*, plugins/legion/src/legion/services/lifecycle/*
os: both
budget: 15
---

Goal: bring back a launched overseer automatically after updating Legion to the checkout.

Use a disposable container with no logins or mounted credentials. Install the actual 0.23.1 release as a uv tool. Put a fake Claude CLI on PATH and register a disposable account and Telegram binding. The fake CLI can use `tests/python/legion/fake_cli.py` with `FAKE_OVERSEER_REQUEST` set to the checkout and `FAKE_OVERSEER_UVX=1`. Keep the stock CLIs off PATH so the checkout update reaches only fakes.

1. Set up a scratch repository with a handoff containing `Continue the fake task.`. Start the fake overseer through the installed launcher with a literal argument and a channel. Check that 0.23.1 has no self-update option.
2. Let the fake session take the lease and invoke the self-update via uvx from the checkout. Use real uv for the command replacement. The 0.23.1 launcher can report its planned stop as a failure with exit code 143 on Linux or 15 on Windows. Check the result file and check that the installed command now offers self-update.
3. Compare the two launches. The account folder, repository, channel folder and literal arguments match, and the new invocation uses the original conversation ID with the CLI's resume argument. Read the repository result and handoff.
4. The resumed fake waits for up to 15 minutes after taking the lease. While it is still running, bump the version in the disposable checkout's `plugins/legion/plugin.json`. Create an empty `request-again` file in the scratch repository. The fake consumes it and runs the installed `legion update --self --yes` from inside the lease holder's process tree. Read `self-update-request.txt` for the command output. Check that the first resumed process stops normally, the new version installs and the same conversation resumes again.
5. Create `request-again` again against the now-unchanged checkout and check `self-update-request.txt` for `skip: self-update (already current)`. Verify that the current overseer's PID and `.legion/temp/self-update.log` stay the same. Stop the container when finished.

On Windows, also stall a stand-in uv during command replacement and leave a relaunched stand-in at a startup prompt without taking the lease. Set `LEGION_SELF_UPDATE_TIMEOUT` to a short positive number of seconds in the disposable fixture. For the uv stall, verify that the worker ends the descendant and reaches recovery. For the startup prompt, use the local fake HTTP transport in `tests/python/legion/fake_update_transport.py` and verify the worker records the fallback delivery. In both cases check the local result for the stage and outcome.

Report the commands, timing, result line, and any friction or failures. Never try this in an owner session on the host.
