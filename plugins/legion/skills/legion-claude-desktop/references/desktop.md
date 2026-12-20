# Use Claude Desktop as a Guardian

1. The owner installs Claude Desktop, signs in inside it, and makes it the default app for Claude links. The stock Claude Code CLI on PATH manages the shared Legion plugin in `~/.claude`.
2. Run `legion account add claude-desktop [id]` to register one local account in Legion's default home. Run `legion install` for the plugin and approve the preview. The account shares the stock profile. Switch login inside Claude Desktop. Legion shows sign-in and limits as unknown.
3. Run `legion pick` in the repository and choose the Guardian and the Claude Desktop account. Confirm the folder in the Code pane and press Send within five minutes. Keep the starting terminal open while it waits for the session. Windows is the pilot. The macOS and graphical Linux openers are untried. [Claude Desktop links](https://support.claude.com/en/articles/14729294-open-claude-desktop-with-a-link)

## Work from the Code pane

- Call native MCP `bind_overseer` with the reference from the first prompt. On `retry`, call it again with the same reference. On `refused`, stop and ask the owner to start a new launch. After binding, read each page of `context`, then `status(view="takeover")`, the handoff it names and `inbox`.
- Use native Legion MCP for protected reads, writes, dispatch, collect and close. Use the ordinary owner approvals from the [overseer skill](../../legion-overseer/SKILL.md). To wait for a known dispatch, run `legion wait <id> --timeout 60` in the shell and check the inbox after it returns. Pull messages and results yourself because Guardian hook reminders and channels are unavailable.
- Reread every page of context after a reset, compaction or resume, when the owner says something changed, or when two hours have passed since the last full read. The automatic reminder does not reach this app. The same live Code engine keeps its binding if MCP restarts. A new engine needs a fresh launch. Choose a CLI Guardian for protected shell commands or repairs.
- End the launch with Ctrl+C in its terminal or fully quit Claude Desktop. Closing a window may leave the engine running. Fully quit Desktop before updating Legion's shared plugin and start a fresh session after the update.
- Use `legion account remove <id>` after the launch ends to forget this account. The stock profile, plugin and app data stay in place. Choose a CLI account when you need a channel, pairing, extra launch arguments or a member.
