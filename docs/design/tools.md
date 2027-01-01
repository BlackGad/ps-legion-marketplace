# Tools, roles and accounts

This spec says what any agent tool must be and do for Legion, how to tell
whether a tool fits, and how to add one. What one tool supports is
declared in its own skill, and the design of each tool says how it does it:
[Claude Code](claude-code.md), [Codex](codex.md) and
[Copilot CLI](copilot-cli.md).

**Built.** The manifest describes each role. Starts and wakes go through
the skill's scripts, and the Options page changes the tool's options. See
[Tool roles, scripts and options](tool-roles.md).

## What a tool is to Legion

A tool is a program Legion starts by a command, with an account's profile
folder in one environment variable. It takes one or both roles: the
overseer, the interactive session that talks to the owner, or a member,
an unattended run that does one task. Everything specific to one tool
lives in its skill, `plugins/legion/skills/legion-<id>/`. Shared code
reads that skill and does not decide by tool name, except for the gaps
under [The boundary](#the-boundary). A tool declares its
roles; Legion trusts the declaration and runs no live capability check.
A missing optional feature degrades to a plain fallback.

```mermaid
flowchart LR
    subgraph skill["Tool skill: skills/legion-id/"]
        T["tool.json<br/>descriptor"]
        P["account.py<br/>account and launch settings"]
        W["overseer.py<br/>window start"]
        B["member.py<br/>member start"]
        L["limits.py<br/>quota reader"]
        H["hooks/name.json<br/>hook template"]
        R["SKILL.md and references/"]
    end
    G["tools/generate.py"] -->|validates| T
    G --> C["tools.json<br/>catalog"]
    H -->|copied by the generator| N["plugin hooks/"]
    I["Plugin lifecycle"] -->|reads| C
    A["Accounts and launcher"] -->|reads| T
    A -->|imports modes and profile| P
    A -->|runs over stdin| W
    D["Dispatch"] -->|runs over stdin| B
    Q["Limits"] -->|imports| L
    Tool["The tool"] -->|loads| N
    Tool -->|startup| SS["session_start.py"]
    Tool -->|turn end| TE["legion _turn-end"]
    Tool -->|starts| M["legion mcp"]
    Agent["Agent in the tool"] -->|reads| R
```

## Can I add this tool?

This spec changes as tools are added: each new tool tests it, and the
same pull request corrects it.

Check every row for each role you want. If a required row fails, look for
another way to meet the same need first; otherwise the tool cannot take
that role today. See
[If it does not fit](#if-it-does-not-fit). The same rules hold for every
form of tool, including a desktop app.

**Not built.** A tool whose chats the owner opens has the overseer role
without an executable or profile. The rows about starting a process and an
interactive session then do not apply. See
[desktop apps](tool-roles.md#desktop-apps).

| Need | Role | Required | Without it |
| --- | --- | --- | --- |
| An executable that Legion starts as a child process: a bare name on `PATH`, or a path an account registers | Both | Yes | No. Every launch, install check, sign-in and plugin step runs a command. |
| One environment variable that selects the account's profile folder | Both | Yes | No. Not built: a tool that reads only one fixed folder, used as a single account; see [One fixed profile](#one-fixed-profile). Not supported: switching accounts through a variable all programs share, such as `HOME`. |
| An executable name and a profile variable that no other tool in the catalog uses | Both | Yes | No. Not supported: two tools sharing either, such as a desktop app beside its command-line sibling. Install finds a tool by its command, and every launch clears all tools' profile variables before setting the account's. |
| An install check: a command that exits 0 without opening a window | Both | Yes | No. Install runs it to see that the tool works. A desktop app qualifies when its executable has such a command, for example `--version`. |
| The started process lives as long as the session | Overseer | Yes | No. A start that hands off to another process and exits ends the Guardian receipt. |
| Legion can put its skills into the account's profile, at its own version, and update and remove them there | Both | Yes | No. Today this needs plugin commands: add, remove and list a marketplace; install, uninstall and list plugins, with JSON listings; a marketplace row that shows its source. Update commands may be absent. Not built: a tool without these commands that loads skills another way, such as from a folder; see [Skills without a plugin](#skills-without-a-plugin). |
| The tool loads Legion's skills by itself | Both | Yes | No. The session cannot follow the overseer or member workflow. |
| The session can call Legion's MCP tools with its launch ID | Overseer | Yes | No. It cannot dispatch. Either the tool starts Legion's MCP server on this machine over standard input and output, connected in the tool's own way (a plugin, a settings file or an app's local connector), or the agent runs `legion mcp <tool>` in its shell. The launch ID comes from the inherited environment, or for the server from launch arguments the account code adds (`LAUNCH_OVERRIDES`). Not supported: a connector that runs on the provider's servers, which cannot reach this machine. |
| A shell the agent can run commands in | Overseer | Yes | No. Waits and the context fallback run in the shell. |
| An interactive session started in the selected folder, with a way to deliver a first prompt | Overseer | Yes | Legion starts it in that folder and the skill passes `start overseer`, which asks the model to call the `overseer` tool. |
| A headless mode: runs one task and exits without prompts | Member | Yes | No. A run that waits for approval never ends. |
| The agent writes the report file named in its prompt | Member | Yes | No. Legion collects that file or the start reply's fallback. |
| An exit status that tells failure from success | Member | Yes | No. A tool that exits 0 after a refused action reports success. |
| A version reply to `--version` | Both | No | Install skips the version check and no minimum version can be enforced. |
| A quota reply from a process | Both | No | Point the reader at a command that exits without a window, such as the install check, and report `no limit readout`. Capacity shows as unknown, which does not block dispatch. |
| A rules file the tool reads by itself | Both | No | The agent must read repository instructions without help; Legion never writes imports. |
| A session-start hook | Both | No | An overseer can attach by calling `overseer({})`. A member follows the staged brief. |
| A turn-end hook | Overseer | No | The overseer uses foreground waits. |
| Reopen a saved session | Both | No | A fresh session takes over with the brief. |
| Session name and Inbox wake | Overseer | No | The overseer reads letters in Inbox. The tool cannot name the session or wake it. |
| Container or SSH placement | Member | No | The member runs on this machine. |

A quick test: if the tool fails any "Yes" row for a role and you have no
other way to meet the need, stop before writing a skill for that role.

## If it does not fit

A required row names a need, not the only way to meet it. Some gaps can
be closed with a special approach, such as the shell in place of an MCP
server. Describe the approach in the tool's skill, show that it works on
the real tool, and add it to the table. Shared code gets no branch for one
tool. When no approach works, ask the maintainers for the missing shared
contract:

1. Name the smallest contract that is missing, in neutral words: "a tool
   whose profile is chosen by a command-line flag", not the product name.
2. Attach the evidence: the tool version, the system, the exact commands,
   exit codes and sanitized replies, and what you tried.
3. Say which roles it would unlock and which rows of the table above stay
   unmet.

The "Not built" and "Not supported" lines in this spec name the known
gaps. "Not built" means a shared contract that would work but does not
exist. "Not supported" means the current design rules it out.

### Skills without a plugin

A plugin is how Legion delivers its skills today, not a goal in itself. A
tool that loads skills another way needs a shared contract that is not
built. It must keep what the plugin gives:

- the skills in each account's profile match the installed Legion version;
- install, status and update can tell whether they are there and current;
- uninstall removes them and nothing else.

Hooks and the MCP server are optional for such a tool, as in the table
above. Until this is built, `plugin` is required in `tool.json`.

### One fixed profile

Some tools read one fixed folder for each login on the computer and
cannot be pointed at another. Legion already installs its plugin into a
tool's default folder when the stock command is on `PATH`, but treats it
as the owner's own installation, not as an account: the launcher does not
offer it and dispatch cannot name it. The missing shared contract is a
tool that declares no profile variable and may have one account on this
machine, which is that default folder. It would have limits the owner
must accept:

- one account of that tool on this machine; more need a container or a
  worker, where the skill supports them;
- Legion's sessions share the owner's login, settings, history and limits
  in that tool;
- removing the account forgets it and leaves the installation alone.

## Words

| Word | Means |
| --- | --- |
| Tool | The agent program Legion works through, whatever its form. |
| Skill | The one folder in the plugin that describes a tool to Legion and to agents. |
| Account | The owner's login in one tool, with its own profile folder and one place where it runs. See [Accounts](#accounts). |
| Profile | The account's folder. The tool finds it through the variable named in `configEnv`. |
| Overseer | The interactive session that talks to the owner, plans and dispatches. |
| Member | An unattended run that does one task in a private checkout and writes a report ([member boundary](members.md)). |
| Guardian | A named overseer, with its own profile and handoff. Several can oversee one repository. A Guardian needs its own launch to change a roadmap or dispatch. |
| Launch ID | A random ID Legion gives one overseer launch, in `LEGION_LAUNCH_ID`. |
| Receipt | A file under Legion's home, named by the launch ID, that proves the launch is the Guardian's. It exists while the launched process runs. |
| Conversation ID | The tool's own ID for a session, saved to reopen it later. For members it is called the session ID. |
| Staged brief | The task file Legion writes for a member, named in `LEGION_TASK`, beside the report path. |
| Fallback | The file Legion collects as the report when the member did not write one. |
| MCP tool | One of Legion's own functions that a session calls, such as `dispatch`. |

## Roles

Each supported role has a section in `tool.json`. The Guardian launcher
and pairing offer local accounts whose overseer section declares `start`.
Dispatch refuses a tool without `member` before it prepares fresh or
resumed work. Plain `legion run` serves setup and diagnostics whatever the
roles.

### Overseer

| Required | Why |
| --- | --- |
| Interactive session with the chosen local account in the repository | The owner needs an ongoing conversation in the right repository. |
| Read Legion skills and repository instructions | The session follows the overseer workflow and local rules. |
| Receipt and launch ID reaching Legion's MCP tools | They prove which session may coordinate the repository. |
| Read the context pack and takeover brief | The overseer needs the current rules, handoff and work status. |
| A shell, and Legion's MCP tools | Shell commands manage waits. The MCP tools start dispatches with the caller's identity, through the server or through `legion mcp <tool>` in the shell. |

| Optional | Without it |
| --- | --- |
| Legion's MCP server in the tool | The agent runs `legion mcp <tool>` in its shell: the same tools, checks and answers. The tool's permission settings then see shell commands instead of separate read and write tools. |
| Session-start hook | The `start overseer` prompt asks the model to call `overseer`; the launch identifies the session. |
| Conversation ID | The receipt identifies the Guardian on its own; the chat cannot be reopened. |
| Turn-end hook | The overseer uses foreground waits. |
| Channels and pairing | The owner works at the console. |
| Inbox wake | The overseer reads stored messages directly. |
| Reopen a saved conversation | A fresh session takes over with the brief. |
| Session naming | The session has no name. |

**How an overseer session starts.**

```mermaid
sequenceDiagram
    participant O as Owner
    participant L as Legion launcher
    participant T as Tool process
    participant S as session_start.py
    participant M as legion mcp
    O->>L: legion (repository, Guardian, account)
    L->>L: Pick a local overseer account, new launch ID
    L->>L: Write the receipt for this launch
    L->>T: command + args, cwd = repository,<br/>profile in configEnv, LEGION_LAUNCH_ID, LEGION_HOME
    T->>S: Optional startup hook
    S-->>T: Call ID, thread ID recorded
    T->>M: Start Legion's MCP server with LEGION_LAUNCH_ID,<br/>or run legion mcp in the shell
    T->>M: overseer, with call ID if supplied
    M->>M: Check the live launch and its session
    M-->>T: Base context
    T-->>L: Process exits
    L->>L: Remove the receipt
```

The skill's [start script](tool-roles.md#a-window-opens) orders the owner's words,
the prompt and any arguments the tool needs.
Windows get `start overseer`.
Legion prepends any `LAUNCH_OVERRIDES` and waits on the process. The receipt
and Guardian registration last until it exits, and an update stops it.

A launch gets a receipt when it is an overseer launch, or a direct
`legion run` whose first argument (before any `=`) is empty or in
`INTERACTIVE_MODES`. In both, a token in `NONINTERACTIVE_MODES` before
`--` drops the receipt and `LAUNCH_OVERRIDES`. Members never get one.

The start script checks whether the requested chat can be reopened and returns
its arguments and chat ID. On a fresh start, Legion records an ID when the
script chooses one. `hooks.threadEvidence` lets matching hook events record
the current ID, which comes back as `thread` on the next launch. A
`startup` event or an event without a source only fills an empty record.
A continued session that has to open a new chat shows `hooks.hint` if
supplied.

### Member

| Required | Why |
| --- | --- |
| Headless execution | The process runs one task and exits without prompts, and the supervisor can stop it. |
| Staged brief, role variables and attachments | They give the member its task and boundaries. |
| Read Legion skills and repository rules | The member follows the task workflow within its scope. |
| Work in the private checkout with the selected account | Reviews preserve the checkout. Builds change files within scope. |
| Write the staged report | Legion collects the report from the assigned path. |
| Exit status | Legion uses it with the stop and quota results to settle the run. |

| Optional | Without it |
| --- | --- |
| Separate final-answer file | The start reply names the captured output or the report itself as the fallback. |
| Session-start hook | The staged brief activates member mode. Members need no MCP tool from Legion. |
| Container or SSH placement | The member runs on this machine. |
| Resume | Each task starts fresh. |

**How a member run goes.**

```mermaid
sequenceDiagram
    participant C as Overseer
    participant L as Legion
    participant P as member.py
    participant M as Member process
    C->>L: dispatch (MCP)
    L->>L: Role, resume record, local or SSH version checks
    L->>P: stdin {call, run, model, effort, resume, options, writable}
    P-->>L: {args, stdin, fallback, session}
    L->>L: Container checks, stage attachments,<br/>check the fallback, start the runner
    L->>L: Runner: sign-in and quota checks, then stage<br/>the brief and private checkout
    L->>M: command + args, cwd = checkout, profile in configEnv,<br/>LEGION_ROLE=member, LEGION_TASK, LEGION_INBOX
    M->>M: Optional startup hook prints member text
    M-->>L: Writes the report, exits
    L->>L: Session ID from the start reply or the output, limit hits from limits.py
    C->>L: wait, then collect
    C->>L: Later: dispatch with resume = that dispatch ID
    L->>P: stdin with resume = its recorded session ID
    P-->>L: args that reopen the session, session echoed
```

A member script that cannot serve a request (an unsupported resume or model)
exits nonzero. Dispatch refuses with `<tool> plan failed:` and the first line
of its error output, up to 200 characters, or `exit <code>` when there is
none. Resume names a settled earlier dispatch with a recorded UUID
session, on the same account, worker and checkout, and not a review
checkout Legion created. Resume keeps that dispatch’s task key. For a
build in a folder Legion created, leave out the worktree to reuse it. Nothing falls
back to a fresh run silently.

### How tools may differ

| Variation | What Legion does |
| --- | --- |
| A member takes its brief on standard input, or from a file its prompt names | The start reply supplies the input mode and any folder grant. |
| The final answer lands in a separate file, or in the captured output | Legion collects the start reply's fallback. |
| The session ID is reported in output, or chosen by Legion up front | Legion reads it through `OUTPUT_STREAM` or `reported_session_id`, or records the ID from the start reply and accepts only that one back. |
| A session can be named at start only, or also on reopen | Legion supplies the name and the start script adds it where the tool accepts it. |
| Hooks are approved automatically, or by a one-time owner step | Legion shows `hooks.hint` during setup. |
| Limits come from a usage request, a server mode or a headless session | Legion runs the skill's reader under its own deadline. |
| A limit hit shows on standard output or on error output | `OUTPUT_STREAM` or `stderr_hit` recognizes it. |
| A sign-in is proven by a login file or by a live identity check | A container account needs the declared login file. A tool with a live check is pinned at container or worker sign-in and compared before each run. |
| The tool reads one rules file and imports another | Repository setup picks the authoritative file from the descriptors. |

## Accounts

An account is the owner's login in one tool. It has its own profile
folder and one place where it runs: this machine, a container or an SSH
worker. One tool can have many accounts side by side, for example two
logins on two subscriptions.

| Place | Overseer | Member |
| --- | --- | --- |
| This machine | Yes | Yes |
| Container | No | Yes, when the skill allows containers |
| SSH worker | No | Yes, on the systems the skill lists |

An account can lead a Guardian from the launcher when it runs on this
machine and its tool's overseer section declares `start`. A
Foundry account is a local account that reaches models through the
owner's Azure Foundry deployments, paid per use; it has its own sign-in
check.

**Signing in.** The owner signs in, in their own terminal, where the
account runs. Legion prints the sign-in command: on this machine it
opens the tool bare with the account's profile; in a container or on a
worker it runs `signinArgs`. Legion leaves the login to the tool. It does
not copy, store or print a login, and never answers the tool's questions
about where to keep one. A quota check may use the account's own login to
ask its provider for usage. A local status row shows `sign-in needed`
when the ready file is absent on a system in `localLoginFileOnlyOn`.
See [first Guardian guidance](commands.md#status-shows-problems) for
the next step. For a container
account Legion requires the `loginFiles.ready` file when declared.
Container and worker sign-in records the identity from the skill's live
check (`check_login_stdio`), and the runner compares it before each run,
unless the tool proves sign-in by file presence alone
(`identityEnvironment.localPresenceOnly` with `loginFiles.ready`).

**Shared limits.** Accounts signed in to the same subscription share its
limits. Legion groups accounts whose quota checks report the same
verified identity, shows them together and counts the members running
across the pool. A spent window on one account blocks a pool mate only
when the mate's own reading shows it too.

**Choosing an account.** The launcher offers local accounts whose tool can
oversee and marks the one this Guardian used last in the folder.
Continuing a session keeps its latest account unless the owner picks another. For a
member, the overseer follows the owner's notes first, then current limits,
the member role and the account's place. Legion refuses an account that
cannot take the role or run in its place, and stops a run on an account
whose limit is spent. The owner approves paid use and is asked when a rule
conflicts with limits or placement.

**Add, rename, remove.** Adding prepares the folder and the Legion plugin,
installs a missing tool after the owner's yes, and prints the sign-in
command. Renaming keeps the folder; an SSH account is removed and added
again instead. Removing forgets the account, its pool and sign-in check,
and keeps its folder. The overseer repairs old names in the owner's notes.

Commands are in the [reference](../reference.md#manage-accounts-and-placement),
and profile and placement mechanics in
[Accounts and `legion run`](../../DESIGN.md#accounts-and-legion-run).

## The boundary

**In the tool's skill:** facts and formats of one tool. The descriptor,
member start, account settings, the quota reader, hook templates, an
optional container image recipe and plain-words operations.

**In Legion:** everything that behaves the same for every tool: the
catalog, accounts and profiles, install and plugin lifecycle, dispatch and
runs in every placement, deadlines and process cleanup, startup context,
turn-end reminders and repository rules.


Not built: neutral worker and bootstrap code. The SSH worker protocol, its
deploy step and the install bootstraps list the supported tools by name. A
local tool needs no change there; a tool for SSH workers does.

Not built: a neutral container version check. The image check script
holds each tool's version banner instead of reading the descriptor.

## When something is missing

| Case | What Legion does |
| --- | --- |
| Tool missing | Launch and dispatch refuse with "`<tool>` is not installed" and the fixing command. A limits check reports "tool missing". |
| Tool too old | With a version banner, install and update check the command on `PATH`; when it is too old or unreadable, they skip the accounts that use it and go on with accounts that register their own command. Dispatch checks the member's executable and refuses with "older than `<minimum>`; update it and dispatch again", or "cannot read the version". |
| Role not declared | Automatic selection skips the account. An explicit request is refused: "cannot oversee this repository" or "cannot run as a member". |
| Account in another place | A launch or direct run on a container or SSH account is refused, naming where it runs. |
| Signed out | The detailed limits list shows the reason. For a container or worker account with a live check, the runner stops before staging and names `legion account signin <id>`. |
| Limit reached | A spent window with a known reset stops the run before the member starts: "limit reached on `<account>`, resets `<time>`". A hit during a run is recorded on that run only, with reset `unknown` when the tool gives none. |
| Member script refuses | Dispatch refuses with `<tool> plan failed:` and the first line of the script's error output, as under [Member](#member). |

## Add a tool

Pick the path for the roles you declare; for both, do both paths. Each
path starts from the smallest skill that works, then a checklist. Items
marked *optional* say what happens when you leave them out. Tests build
the examples below as written (see [Tests](#tests)). Copy the
offline Sample Studio fixture:
[descriptor](../../tests/fixtures/tools/legion-fixture/tool.json),
[member start](../../tests/fixtures/tools/legion-fixture/member.py),
[reader](../../tests/fixtures/tools/legion-fixture/limits.py),
[hook](../../tests/fixtures/tools/legion-fixture/hooks/sample-hooks.json),
[formats](../../tests/fixtures/tools/legion-fixture/formats.json).
The running example is a made-up tool, Quill: command `quill`, ID `quill`,
folder and skill name `legion-quill`, profile variable `QUILL_HOME`.

First record the tool in `tests/fixtures/tools/legion-<id>/formats.json`
and a short `README.md`: the version and systems, every command you use
with its exit code and sanitized reply, and the features it lacks. Tests
read two keys: `listings` (replies keyed by the space-joined arguments
without the executable) and `event` (a startup event). Keep everything
else in the README. Then write `tests/python/legion/test_quill.py`
failing, and make it pass one checklist item at a time.

### Shared part (both paths)

Use the shared fields below in `tool.json`. Add the section for the role
your tool supports and use values for that tool.

```json
{
  "schemaVersion": 1,
  "id": "quill",
  "displayName": "Quill",
  "accountColor": "#64B878",
  "accountColor16": "green",
  "command": "quill",
  "configEnv": "QUILL_HOME",
  "signinArgs": ["login"],
  "loginFiles": {},
  "foundry": null,
  "install": {
    "check": ["quill", "--version"],
    "hint": "Install Quill from its website.",
    "windows": null,
    "macos": {"needs": [], "commands": [], "docs": "https://example.com/quill/install"},
    "linux": {"needs": [], "commands": [], "docs": "https://example.com/quill/install"}
  },
  "plugin": {
    "marketplaceAdd": ["plugin", "marketplace", "add", "{source}"],
    "marketplaceAddRef": ["plugin", "marketplace", "add", "{source}@{ref}"],
    "marketplaceRemove": ["plugin", "marketplace", "remove", "ps-legion-marketplace"],
    "marketplaceUpdate": ["plugin", "marketplace", "update", "ps-legion-marketplace"],
    "marketplaceList": ["plugin", "marketplace", "list", "--json"],
    "install": ["plugin", "install", "legion@ps-legion-marketplace"],
    "uninstall": ["plugin", "uninstall", "legion@ps-legion-marketplace"],
    "update": ["plugin", "update", "legion@ps-legion-marketplace"],
    "list": ["plugin", "list", "--json"],
    "marketplaceListing": {"format": "json", "nameField": "name"},
    "listing": {"format": "json", "idField": "id", "enabledField": "enabled"},
    "installedRoot": "plugins/cache/legion"
  },
  "hooks": {"hint": ""}
}
```

`limits.py`, when the tool has no quota reply (capacity shows unknown):

```python
from legion.services.limits.limit_probes import Measurement, ProbeError

LABEL = "Quill"
TABLE_WINDOWS = [[], [], []]
WINDOW_SCOPES = {}
ARGUMENTS = ("--version",)
FRAMED = False


def read_pipe(pipe) -> Measurement:
    raise ProbeError("no limit readout")
```

The probe runs `command + ARGUMENTS` in a scratch folder with the
account's profile, and Legion stops it at its deadline; it must exit by
itself without opening a window, so the install check serves. A
`ProbeError` reason is one of Legion's fixed reasons (`CheckFailure` in
[the limits models](../../plugins/legion/src/legion/services/limits/_models.py)),
such as `not signed in` or `no limit readout`. Not built: quota without a
process.

`SKILL.md`, front matter `name: legion-quill` and a description starting
with `Use when`, linking `references/install.md`, `accounts.md`,
`limits.md`, `run.md` and, unless `install.md` covers the plugin, `plugins.md`. Keep commands, paths and flags in
the references.

Shared checklist:

- [ ] **Names.** `id` is lowercase letters, digits and hyphens, starting
  with a letter; the folder and the `SKILL.md` `name` are `legion-<id>`.
  The generator rejects a duplicate ID or a
  [helper](../../plugins/legion/helpers.json) ID. Check by hand that no
  other tool in the [catalog](../../plugins/legion/tools.json) uses your
  `command` or `configEnv`, ignoring case; nothing checks it for you.
- [ ] **Install.** `install.check` must exit 0 without opening a window. A
  system with empty `commands` shows its `docs` as a manual install;
  `windows: null` says "no Windows install". Not supported: declaring a
  system unsupported.
- [ ] **Version** *(optional)*. Set `versionBanner` with `{version}` to
  check `command --version`; `versionCheckArgs` go before `--version`.
  Without a banner, install skips the version check.
- [ ] **Plugin.** Fill `plugin` from the recorded replies. Legion must
  find the installed copy: set `plugin.installedRoot`, or export
  `installed_manifests`. Each marketplace row must show its source: a
  `path` to the checkout, or `owner/repo` with a `ref`, which
  `marketplace_ref` can supply. Reuse the repository's marketplace
  registration of `./plugins/legion` and the existing
  [plugin manifests](../../plugins/legion) when the tool accepts their
  format. Add a marketplace or plugin manifest only for another path or
  format, pointing at `skills/`, the generated hooks and `.mcp.json`, and
  set `plugin.manifestPath`.
- [ ] **Profile** *(optional)*. Export `PROFILE = None` from `account.py`
  unless setup must edit a file in the profile; see
  [account.py exports](#accountpy-exports).
- [ ] **Launch modes.** Export `INTERACTIVE_MODES` and
  `NONINTERACTIVE_MODES` from `account.py`; both may be empty.
- [ ] **Sign-in.** Set `signinArgs` and `loginFiles`. Leave `loginFiles`
  `{}` when no file proves a sign-in. Not built: a live sign-in check on this
  machine other than the quota check.
- [ ] **Quota** *(optional)*. Read the real reply in `read_pipe`; raise
  `ProbeError("not signed in")` when it shows a signed-out account. The
  probe sees standard output only: for a tool that reports sign-in on its
  error output or exit code, `probe_command` runs a helper that turns it
  into a reply.
- [ ] **Rules file** *(optional)*. Set `hooks.rulesFile` for a file the tool reads by itself.
  Set `hooks.importPrefix` for repository setup to detect references between rules files.
  Set `hooks.expandsRuleImports` to `true` only when the tool is confirmed to load those imports.
- [ ] **Startup hook** *(optional)*. Without it, ship no template.
  With it, follow [Hook payloads](#hook-payloads) and set `hooks.hint` to
  any first-run approval step. Name the template like
  `quill-hooks.json`: lowercase letters, digits and hyphens, starting with
  a letter, and unique across all skills. The generator publishes it in
  the plugin's `hooks/` folder. Not built: publishing it anywhere else,
  such as the plugin root.
- [ ] **Docs.** See [Docs to update](#docs-to-update).

### Overseer only

Merge into the shared `tool.json`:

```json
{"overseer": {"script": "overseer.py", "options": "overseer.options.json", "capabilities": ["start", "wake"]}}
```

Put these settings in `account.py`:

```python
INTERACTIVE_MODES = ()
NONINTERACTIVE_MODES = set()
PROFILE = None
```

Put the start call in `overseer.py`. The generator writes the options schema from its class.
This example opens a fresh chat with an ID and uses a command to wake it. Keep `NONINTERACTIVE_MODES` tokens out of the returned arguments so the window gets a receipt.

```python
import json
import sys
from uuid import uuid4

from pydantic import BaseModel


class OverseerOptions(BaseModel):
    pass


if __name__ == "__main__":
    request = json.load(sys.stdin)
    if request.get("call") == "wake":
        print(json.dumps({"args": ["queue", "--thread", request["thread"], "--message", request["message"]]}))
        sys.exit(0)
    if request.get("call") != "start":
        sys.exit("expected a start or wake call")
    OverseerOptions.model_validate(request["options"])
    thread = str(uuid4())
    args = [*request["arguments"], "--session-id", thread, "--prompt", request["prompt"]]
    print(json.dumps({"args": args, "thread": thread}))
```

- [ ] **Launch.** A real launch opens a session in the repository that
  reads the prompt `start overseer`, attaches with `overseer`, reads the
  base and place context, then runs `dispatch`.
- [ ] **Legion's MCP tools.** With a server: the tool's MCP configuration
  passes `LEGION_LAUNCH_ID` through (`.mcp.json` uses
  `${LEGION_LAUNCH_ID:-}`). If the tool does not expand environment
  variables there, export `LAUNCH_OVERRIDES` from `account.py`. Without a
  server: the agent's shell keeps `LEGION_LAUNCH_ID`, finds `legion` on
  `PATH`, and `legion mcp status -p view takeover` answers for this launch;
  say in `references/run.md` that the session uses the shell form.
- [ ] **Turn end** *(optional)*. Set `hooks.turnEnd` and a stop hook that
  pipes the event to `legion _turn-end`. Without it: foreground waits.
- [ ] **Reopen** *(optional)*. Check `thread` in the script and return the tool's
  reopen arguments when the chat is available. Declare `hooks.threadEvidence`
  when the tool reports its ID at startup.
- [ ] **Naming** *(optional)*. Use `name` in the script where the tool accepts it.
- [ ] **Wake for letters** *(optional)*. Declare `wake` in the overseer section when the skill can signal a launched chat. Supply the chat ID in the start reply or through a startup hook with `hooks.threadEvidence`. Follow the [wake contract](tool-roles.md#something-arrived) and check it in the real tool.
- [ ] **Tests.** Role in the skill descriptor; a launch gets a receipt
  and `LEGION_LAUNCH_ID`; dispatch refuses the tool as a member. See
  [Tests](#tests).

Leave out the member section, member resume, `stderr_hit`, `unavailable_model`,
`OUTPUT_STREAM`, placement and their tests.

### Member only

Merge into the shared `tool.json`:

```json
{"member": {"script": "member.py", "options": "member.options.json", "capabilities": []}}
```

In `account.py`, set the launch modes and profile:

```python
INTERACTIVE_MODES = ()
NONINTERACTIVE_MODES = {"--headless"}
PROFILE = None
```

In `member.py`, answer the dispatch:

```python
import json
import sys
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal

from pydantic import BaseModel, Field


class MemberOptions(BaseModel):
    mode: Literal["Full access", "Limited"] = Field("Full access", title="Mode", description="What a member may write on this computer.")


def start(request: dict, options: MemberOptions) -> dict:
    if request["resume"] is not None:
        sys.exit("resume is not supported")
    run = request["run"]
    folder = PurePosixPath(run) if run.startswith("/") else PureWindowsPath(run)
    prompt = f"Read the task in {folder / 'brief.md'} and write the report to {folder / 'out' / 'report.md'}."
    effort = ["--effort", request["effort"]] if request.get("effort") else []
    return {"args": ["--headless", prompt, *effort], "stdin": "none", "fallback": "report"}


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        if not isinstance(request, dict) or request.get("call") != "start":
            sys.exit("expected a start call")
        reply = start(request, MemberOptions.model_validate(request["options"]))
    except (KeyError, ValueError, TypeError):
        sys.exit("invalid start request")
    json.dump(reply, sys.stdout)
```

- [ ] **Start.** Follow [the member start call](tool-roles.md#a-member-starts).
  The member starts in the staged repository and reads the staged brief
  for task details and attachments.
- [ ] **Options.** Follow [Options](tool-roles.md#options). Every member tool declares `mode` with exactly `Full access` and `Limited`, defaulting to `Full access`.
- [ ] **Local limits.** Apply the tool's limits only when `mode` is `Limited` and `writable` is present. Return `limited: true` when the limits apply. Check fresh and continued starts and try real builds on each supported system before release. [Member limits](safety.md)
- [ ] **Report.** A real run writes the report at the given path and
  exits. Not built: turning the tool's own result envelope into the
  report after exit.
- [ ] **Exit status.** A refused action must give a nonzero exit. Not
  supported: a tool that exits 0 after failing.
- [ ] **Resume** *(optional)*. `resume` carries the session ID recorded
  for the earlier dispatch. Echo it in `session` and pass it to the tool;
  or set `memberResume` and supply a fresh UUID. Without it: refuse resume
  as above. Not supported: a session ID that is not a UUID.
- [ ] **Limit hits and model errors** *(optional)*. `stderr_hit`,
  `OUTPUT_STREAM`, `unavailable_model`. Without them: a hit shows as a
  general failure.
- [ ] **Minimum version** *(optional)*. `minimumMemberVersion`, which
  needs `versionBanner`.
- [ ] **Placement** *(optional)*. Start local. For containers add a skill
  `Dockerfile` on the shared
  [base](../../plugins/legion/containment/Dockerfile.base). Declare
  `container`, set `versionBanner` and export `probe_guest`. For SSH, see
  the [placement rules](../reference.md#member-placement). The worker
  protocol must list the tool. Both placements need real guest checks first.
- [ ] **Tests.** The fresh arguments and resume refusal or
  reopen, a real report write, and selection refusing the account as an
  overseer. See [Tests](#tests).

Leave out the overseer section, turn end, thread evidence, naming and Inbox wake.

### Build and verify

Run from the repository root:

1. Set an absolute `UV_PROJECT_ENVIRONMENT` outside the plugin, such as
   `$env:UV_PROJECT_ENVIRONMENT = Join-Path $PWD '.legion/temp/python/env'`.
2. `uv run --project plugins/legion python tools/generate.py`, then the
   same with `--check`. This updates `tools.json`, copies hooks and
   regenerates role options and editor schemas. Review schema changes when you edit a
   descriptor model.
3. `uv run --project plugins/legion --frozen --extra mcp --group dev pytest --no-cov tests/python/legion/test_quill.py`.
4. `uv run --no-project python tools/check.py`.
5. The process tests that apply ([Tests](#tests)), with the same
   `uv run --project plugins/legion --frozen --extra mcp --extra host --group dev pytest`,
   `-m integration` and `LEGION_TEST_PWSH` set to the absolute `pwsh` path.
6. The same `pytest -rxX tests/python/legion/test_adding_cli.py`: zero
   `XFAIL` or `XPASS`.
7. The same `pytest -m wheel tests/python/test_wheel.py`.
8. For a real tool, add [installed-client cases](../../tests/integration/run.py)
   and [CI](../../.github/workflows/integration.yml) entries for each
   supported system, covering the plugin lifecycle, skill and hook
   discovery, plugin-root expansion and every supported run path. Not built: installed-client cases for a desktop app.
   Until they exist, a desktop tool is ready to submit when steps 1 to 7
   pass and the fixture README records, for each supported system, one
   real launch through `legion` that reads `context` and dispatches, plus
   the plugin install, update and uninstall.

## Reference

### Descriptor fields

The [schema](../../plugins/legion/schemas/tool.schema.json) is the
authority. Roles: **O** overseer, **M** member, **O, M** both.

| Field | Need | Roles | Meaning |
| --- | --- | --- | --- |
| `schemaVersion`, `id`, `command`, `configEnv` | Required | O, M | `1`, the ID, a bare executable name and the profile variable. |
| `overseer`, `member` | At least one | O, M | Each role section names its script, options schema and capabilities. |
| `signinArgs` | Required | O, M | Sign-in arguments in a container or on a worker; `[]` starts the tool bare. On this machine sign-in always starts it bare. |
| `loginFiles`, `loginFiles.ready`, `loginFiles.link` | Required (`{}` if none) | O, M | `ready`: a file in the profile that proves sign-in, checked for container accounts. `link`: a file refused if it is a filesystem link, checked before each run in a container or on a worker. |
| `foundry` | Required | O, M | `null` without Foundry support. |
| `install`, `install.check`, `install.hint`, `install.windows`, `install.macos`, `install.linux` | Required | O, M | Check command (first word is the executable), owner hint, and a recipe per system; `windows` may be `null`. |
| `install.macos.needs`, `install.macos.commands`, `install.macos.docs`, `install.linux.needs`, `install.linux.commands`, `install.linux.docs` | Required | O, M | Helper IDs, commands as argument arrays (empty for manual), documentation link. The same recipe runs on supported SSH workers. |
| `install.windows.wingetId`, `install.windows.portableCommand`, `install.windows.download`, `install.windows.npmWhenAvailable` | Windows recipe | O, M | The first three are required for a recipe; the download forms are in the schema. |
| `plugin`, `plugin.marketplaceAdd`, `plugin.marketplaceAddRef`, `plugin.marketplaceRemove`, `plugin.marketplaceUpdate`, `plugin.marketplaceList` | Required | O, M | Arguments without the executable. `{source}` is the checkout path or the published source; `{ref}` is `main`, `stable` or a tag. `marketplaceAdd` serves a local checkout, `marketplaceAddRef` the rest. `marketplaceUpdate` may be `[]`. |
| `plugin.install`, `plugin.uninstall`, `plugin.update`, `plugin.list` | Required | O, M | Name the marketplace `ps-legion-marketplace` and the plugin `legion@ps-legion-marketplace`, or `legion` with `marketplaceField`. Legion reuses install, uninstall and marketplace removal for the optional wiki plugin by swapping these whole words. `update` may be `[]`; `{marketplace}` works only in `list`. |
| `plugin.marketplaceListing`, `plugin.listing`, `plugin.marketplaceListing.format`, `plugin.marketplaceListing.nameField`, `plugin.listing.format`, `plugin.listing.idField`, `plugin.listing.enabledField` | Required | O, M | `json` and the row keys. The enabled value is a boolean. A plugin row's `version`, when present, must match the installed manifest. |
| `plugin.marketplaceListing.collectionField`, `plugin.marketplaceListing.rootField`, `plugin.listing.collectionField`, `plugin.listing.marketplaceField` | Nested listings | O, M | A dotted path to the array of rows; the row key holding the source root; the row key holding the marketplace. |
| `plugin.defaultConfigDir`, `plugin.listingEnv` | Tool needs them | O, M | Default profile folder and extra environment for listings. |
| `plugin.installedRoot`, `plugin.manifestPath`, `plugin.rootEnv` | `installedRoot` unless `installed_manifests` | O, M | Cache path relative to the profile, searched for copies; manifest path in each copy (`plugin.json` by default); the plugin root variable the hook command uses. |
| `hooks`, `hooks.hint` | Required | O, M | The first-run hook approval step, or `""`. |
| `hooks.approve` | The owner must approve the hooks | O | The words after "approve them" in the warning that the hooks did not run. |
| `hooks.approvalManifest` | Hook approval | O | The plugin manifest that names the hook file to check for approval after an update. Defaults to `plugin.manifestPath`. |
| `hooks.rulesFile`, `hooks.importPrefix` | Tool reads a rules file | O, M | Filename and literal import prefix including its trailing space. Repository setup uses the prefix to detect references between rules files. |
| `hooks.expandsRuleImports` | Tool expands rules imports | O | Defaults to false. Without it, a rules file reached only by an import comes in full in place context. |
| `hooks.turnEnd` | Turn-end hook | O | `[field, value]` that marks the stop event. |
| `hooks.threadEvidence` | A session event reports a conversation ID | O | `[field, value, idField]`. Separate matching values with `\|`. The latest matching event records the ID, except that a `startup` event or an event without a source only fills an empty record. |
| `displayName` | Full tool name | O, M | Owner-facing name in setup and version messages. Defaults to the tool ID. |
| `mcpClientAliases` | MCP client reports a name outside its tool ID | O | Extra lowercase names for identifying an open chat. The name matches the tool ID or alias exactly, or starts with it followed by a space or hyphen. |
| `accountColor`, `accountColor16` | Account colours | O | RGB colour and its 16-colour equivalent. The console uses them for the tool's account names and dots. |
| `icon`, `iconText` | Subscription icon | O | A bare SVG filename in the tool's own skill folder and a single terminal character one cell wide. The SVG uses its own colours in the browser. The terminal uses the tool's account colour. An unavailable or invalid picture or character falls back to the tool's initial. |
| `versionBanner`, `versionCheckArgs` | Version check | O, M | Pattern with `{version}` for the `--version` reply; flags before `--version`. Without it, install skips the version probe of the command on `PATH`. |
| `minimumMemberVersion` | Older releases lack a feature | O, M | Install and update check the command on `PATH` against it, whatever the roles; dispatch checks the member's executable. Needs `versionBanner`. |
| `identityEnvironment.prefixes`, `identityEnvironment.reserved`, `identityEnvironment.clearOnLaunch` | Tool reads identity from the environment | O, M | `prefixes`: names removed from this tool's launches; account probes remove every tool's prefixes. `reserved` and `clearOnLaunch`: names removed from every launch. |
| `identityEnvironment.configVariable`, `identityEnvironment.directory`, `identityEnvironment.probeDefaults` | Probe needs a scratch identity | O, M | A second identity variable set to a scratch folder named `directory` during probes, and fixed values for probes. |
| `identityEnvironment.grantPrefixes`, `identityEnvironment.guestDefaults`, `identityEnvironment.localPresenceOnly`, `identityEnvironment.requiresTerminal` | Container or worker | M | Names owners may not grant to containers; guest values; a file-presence sign-in check with `loginFiles.ready`; sign-in needs a terminal. |
| `localLoginFileOnlyOn` | Local status | M | Host systems where `loginFiles.ready` is the only sign-in store. |
| `accountSettings`, `allowRules` | `PROFILE` uses them | O, M | Profile settings or permission rules. |
| `foundry.deploymentPrefix`, `foundry.aliases`, `foundry.preferredToken` | Foundry | O, M | Deployment prefix, aliases, preferred token. |
| `memberResume.directory`, `memberResume.argumentPrefix` | Legion-chosen member IDs | M | Session folder in the profile and the exact argument prefix. |
| `member.capabilities` | Placement beyond local | M | Declare `container` with `versionBanner` and `probe_guest`. For tools in the worker protocol, the host and worker check the `ssh-<system>` capabilities. See [the platform evidence](../../DESIGN.md#copilot-members). |

### account.py exports

Legion loads `account.py` for its constants and functions.

| Export | Called | Contract |
| --- | --- | --- |
| `INTERACTIVE_MODES: tuple[str, ...]` | Every direct run | First arguments that get a receipt. Example: `("chat",)`. |
| `NONINTERACTIVE_MODES: set[str]` | Direct and overseer launches | Tokens before `--` that deny a receipt. Example: `{"--print"}`. |
| `PROFILE: tuple \| None` | Account setup | `None`, or `(scope, filename, encoding, read_error, describe)`. `scope` is `"local"` (this machine only) or `"worker"` (container and SSH only). `filename` is a bare name in the profile, not a login file. `describe(path, text, tool)` gets the decoded text or `None`, and returns `(new_bytes or None, actions, notices)`. |
| `reported_session_id(line) -> str \| None` | Each output line | Reads a session ID from output; the first one wins. When the start reply supplies no ID, a valid `OUTPUT_STREAM` ID wins over it. Example: return the `id` of a JSON line with `"type": "session"`. |
| `LAUNCH_OVERRIDES: tuple[str, ...]` | Receipt launches | Argument templates put first, formatted with `{LEGION_LAUNCH_ID}` and `{LEGION_HOME}` as JSON strings. Example: `("--mcp-env=LEGION_LAUNCH_ID={LEGION_LAUNCH_ID}",)`. |
| `installed_manifests(folder, cache, plugin_id, manifest)` | Plugin checks | Returns `(root, manifest paths)`, or `None` to search `installedRoot`. |
| `marketplace_ref(folder, marketplace) -> str` | Plugin checks | The ref the tool recorded, when its marketplace row has none. |
| `FALLBACK_MANIFEST: str` | Stale-skill check | Another manifest path in the loaded plugin root, used when `manifestPath` is missing. |
| `FOUNDRY` recipe | Foundry accounts | Only when `foundry` is not `null`. Any of: `environment(provider, aliases)` returns `(variables, names to clear)`; `render_config(provider, text, find_az, resource)` returns text, with `config_file` and `config_error`; `render_temporary(provider, token)` returns bytes, with `temporary_prefix`, `temporary_suffix` and `temporary_env`. |

#### The member start call

See [A member starts](tool-roles.md#a-member-starts) for the request and
answer. Legion runs the script in the requesting checkout. Map `effort`
to the tool's argument on both fresh starts and resumes. With
`memberResume`, the script returns a new UUID on fresh starts. Legion checks
that resume arguments use `argumentPrefix + session`.

The member's environment adds `LEGION_ROLE=member`, `LEGION_TASK` (the
brief), `LEGION_PRIVATE_CHECKOUT=1` and `LEGION_INBOX` when there are
attachments.

### limits.py exports

`limits.py` is imported inside Legion, so top-level Legion imports work,
as the fixture shows. Import `LimitRow`, `Measurement` and `ProbeError`
from `legion.services.limits.limit_probes`.

| Export | Called | Contract |
| --- | --- | --- |
| `LABEL: str` | Limits and login guidance | Short tool name. |
| `PLAN_LABELS: dict[str, str]` | Limits headings | Optional names for known subscription levels, keyed by the lowercase values reported by the tool. Without a match, the heading shows the tool name alone. |
| `TABLE_WINDOWS: list` | Default limits table | Three sequences of row window names for 5 hours, Week and Month. For example, `[["5h"], ["weekly"], []]` shows a short and weekly window. |
| `WINDOW_SCOPES: dict` | Default limits table | Limit IDs map to allowed windows. A value of `None` allows every window for that ID. Rows without a limit ID always pass. `TABLE_WINDOWS` then selects the windows to display. |
| `ARGUMENTS: tuple[str, ...]` | Probe | Arguments after the command. A local probe runs in a scratch folder with the account's profile selected and identity prefixes cleared. |
| `FRAMED: bool` | Probe | `True` for `Content-Length` framed JSON, `False` for one JSON object per line. |
| `read_pipe(pipe) -> Measurement` | Probe | `pipe.send(obj)` and `pipe.receive()` exchange JSON on standard output; error output is discarded. Raise `ProbeError(reason)`. |
| `PROBE_IDENTITY_PREFIXES: tuple[str, ...]` | Probe | Extra prefixes to clear. |
| `probe_command(command, deadline) -> list[str]` | Probe | Gets the `AccountCommand` and a monotonic deadline; returns words to run instead of `command + ARGUMENTS`, such as a helper script. |
| `local_provider(profile) -> bool` | Limits | True means a local model: no probe, shown as "local · no limit". |
| `stderr_hit(line, now, zone, previous) -> Hit \| None` | Member error lines | A limit hit, `Hit(reset_at, terminal=True)`. |
| `OUTPUT_STREAM: str` | Member output | Name of a skill module whose `OutputStream` class follows `OutputReader` in [the skill loader](../../plugins/legion/src/legion/core/_skill_limits.py): it reads output lines, may set `session_id`, and reports a terminal `Hit`, which fails the run even with exit 0. |
| `unavailable_model(stderr: bytes) -> bool` | Member settlement | True when the bounded error tail names an unknown model. |
| `check_login_stdio(words, environment, cwd, deadline, *, stop_requested)` | Container and worker | A live sign-in check, which may run a status command. Returns the verified identity tuple, or `None` when signed out. |
| `probe_guest(program, seconds) -> None` | Container | Serves the quota probe over stdio inside the container. |

A small reader for a one-line JSON reply:

```python
import time
from legion.services.limits.limit_probes import LimitRow, Measurement, ProbeError


def read_pipe(pipe) -> Measurement:
    reply = pipe.receive()
    if reply.get("signedIn") is False:
        raise ProbeError("not signed in")
    rows = [LimitRow(window="5h", used=f"{reply['used']}%", status="ok")]
    return Measurement(rows=rows, observed_at=time.time(), blocks={})
```

`blocks` maps `None` (the whole account) or a model ID to the reset
`datetime` of a spent window; a percentage alone blocks nothing. A
measurement needs rows unless it sets
`unlimited=True`. Pass `identity=` only when verified. Unknown capacity
lets dispatch go ahead.

### Hook payloads

Hooks live in the skill's `hooks/<name>.json`, in the tool's own format;
the generator publishes them in the [plugin's hooks](../../plugins/legion/hooks)
and checks `plugin.rootEnv`. It copies hook scripts beside their manifests and extensions to the plugin's `extensions/` folder.

**Startup.** The command runs `session_start.py --format text` or
`--format context-json` from the plugin root, offline:

```sh
uv run --no-project --no-python-downloads --offline --quiet --python ">=3.12" "${QUILL_PLUGIN_ROOT}/hooks/session_start.py" --format text
```

Standard input is an optional JSON event.
`context-json` prints `{"additionalContext": text}` or `{}`. For a Guardian
launch other than pairing it prints the `overseer` call ID and records `threadEvidence`.
Resume, clear, fork, new and compact events clear that session's context reads. A member receives the member text.

A tool may send a start event after shortening a conversation. Not every tool does. Every Guardian is instructed to reread the base and current place after compaction.

**Turn end.** The stop hook runs `legion _turn-end || echo '{}'` with a
timeout of about 5 seconds; the command itself answers within 3. Standard
input is one JSON object:

| Key | Fixed or configured | Meaning |
| --- | --- | --- |
| The `hooks.turnEnd` field | Configured | Must equal its value, for example `"hook_event_name": "Stop"`. |
| `stop_hook_active` (boolean) | Fixed | Must be `false`; anything else skips. |
| `agent_id` (string) | Fixed | When present and nonempty, skips. |
| `cwd` (path) | Fixed, optional | The repository. |

The hook uses `LEGION_LAUNCH_ID` from its environment to find a Legion launch. The reply is `{}`, `{"decision": "block", "reason": ...}`
naming runs to wait for or collect, an unsaved story or handoff after finished work, a context reread or stale skills, or
`{"systemMessage": ...}` for pairing. A tool
whose stop event or reply uses other fixed keys gets no reminders. Not
built: a mapping for those keys.

### Tests

Follow the [test style checks](../../tests/python/test_style.py); scope
patches with `pytest.MonkeyPatch.context()`.

| Test | Roles | Model |
| --- | --- | --- |
| Account, modes, member start and limits | O, M | `shipped_tool("quill", tmp_path, monkeypatch)` in [launcher_fakes.py](../../tests/python/legion/launcher_fakes.py). For quota, replace `_shared.open_stdio` with a fake yielding `send`, `receive` and `framed`. |
| Recorded replies | O, M | `write_shim` from [fake_cli.py](../../tests/python/legion/fake_cli.py) with `FAKE_CLI_LISTING_FORMATS` set to your `formats.json`. |
| Plugin lifecycle | O, M | `test_discovery` in [test_adding_cli.py](../../tests/python/legion/test_adding_cli.py). |
| Catalog and hook round trip | O, M | `test_fixture_generation_round_trip` in [test_adding_cli.py](../../tests/python/legion/test_adding_cli.py), with the `generator` fixture from [test_tools_index.py](../../tests/python/legion/test_tools_index.py). |
| The examples on this page | O, M | `test_page_overseer_example` and `test_page_member_example` in [test_adding_cli.py](../../tests/python/legion/test_adding_cli.py) build Quill from the code blocks above. Both check generation, plugin install with a fake tool, the unknown quota result and refusal of the other role. The overseer test checks the launch arguments, launch ID and wake for a fresh chat. The member test checks dispatch admission of the fresh arguments, stdin and report, and the resume refusal. The [wheel check](../../tests/python/test_wheel.py) packages each example. |
| Startup hook process test | O, M, with a hook | [test_hook_commands.py](../../tests/python/legion/test_hook_commands.py). |
| Turn-end process test | O, with turn end | [test_turn_end_hook.py](../../tests/python/legion/test_turn_end_hook.py). |
| Member start process test | M | [test_dispatch_plans.py](../../tests/python/legion/test_dispatch_plans.py): fresh arguments, stdin, fallback, and resume or its refusal. |

[`legion-fourth`](../../tests/fixtures/tools/legion-fourth) is a
descriptor fixture for generator tests. Keep both fixtures out of the
shipped catalog and wheel.

### Docs to update

| File | Where |
| --- | --- |
| `docs/design/<tool>.md` | How the tool does each thing that Legion needs, in the order of [Claude Code](claude-code.md) |
| [docs/reference.md](../reference.md) | Install, account and plugin links under [Prerequisites and CLI guides](../reference.md#prerequisites-and-cli-guides), a [Skills](../reference.md#skills) row, and the sentences with `can take over later` (O), `lists the supported coding CLIs` and `Outstanding waits or results` (O, with turn end). |
| [AI.md](../../AI.md) | The `Register accounts for` bullet; the turn-end hook list (O, with turn end). |
| [DESIGN.md](../../DESIGN.md) | The tool list under [The idea](../../DESIGN.md#the-idea); [Session-start hook](../../DESIGN.md#session-start-hook) (with a hook) and [Turn-end hook](../../DESIGN.md#turn-end-hook) (with turn end). |
| [README.md](../../README.md) | Only if what Legion offers or the quick start changes. |

## Related designs

- [Tool roles, scripts and options](tool-roles.md) for the approved role
  sections, script calls and options.
- How each supported tool does it: [Claude Code](claude-code.md),
  [Codex](codex.md) and [Copilot CLI](copilot-cli.md).
- [The member boundary](members.md) for what a member may reach.
- [Commands and answers](commands.md) for the shell bridge.
