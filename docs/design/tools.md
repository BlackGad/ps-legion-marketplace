# Tools, roles and accounts

Legion does its work through agent tools. This spec says what any tool
must be and do for Legion: which roles it can take, what each role needs,
where tools may differ, and what an account is. What one tool supports is
declared in its own skill: the descriptor `tool.json`, its scripts and its
references.

## Intent

- **One skill per tool.** Everything specific to one tool lives in its skill,
  `plugins/legion/skills/legion-<id>/`: how to start it, read its replies,
  check its quota, install it and sign in.
- **Neutral shared code.** Legion's Python app and the general skills
  read the skill's descriptor and scripts. They do not decide by tool name.
- **Roles are declared, not probed.** A tool says which roles it takes.
  Launch and dispatch trust that declaration and run no live capability
  check.
- **Missing optional features degrade, not fail.** Each optional feature
  has a plain fallback, listed below.

## Words

| Word | Means |
| --- | --- |
| Tool | The agent program Legion works through, whatever its form: a command-line program or a desktop app. The supported tools are all command-line programs (CLIs). |
| Skill | The one folder in the plugin that describes a tool to Legion and to agents. |
| Account | The owner's login in one tool, with its own profile folder and one place where it runs. See [Accounts](#accounts). |
| MCP tool | One of Legion's own functions that a session calls, such as `dispatch`. |

Not built: desktop apps without a command-line entry. Legion starts every
tool by its command and arguments, for the overseer and for members. The
places that need one are listed under
[Not built for desktop apps](#not-built-for-desktop-apps).

## Roles

A tool takes one or both roles. It lists them in `roles` in its skill's
`tool.json`, as a nonempty list of distinct values from `overseer` and
`member`.

- The **overseer** is the interactive session that talks to the owner,
  plans and dispatches work.
- A **member** is an unattended run that does one task and writes a report
  ([member boundary](members.md)).

The Guardian launcher offers only accounts whose tool declares `overseer`,
including for pairing. Dispatch refuses a tool without `member` before it
prepares fresh or resumed work. Plain `legion run` serves setup and
diagnostics whatever the roles.

A tool must meet the required features of every role it declares. Its
skill or the Legion launcher handles the parts the tool does not. Optional
features are checked when they are used. The shared descriptor fields
`command`, `signinArgs`, `plugin`, `hooks` and `install` apply to every
role. Descriptor validation checks the role list and requires
`overseerArgs` for a tool that declares `overseer`; an empty list means the
default interactive invocation. A member-only tool may omit it.

Test each declared role, and verify the real client in the installed-client
checks.

### Overseer

An app, including a desktop app, needs a Guardian launch path and must
start through the launcher to receive the Guardian receipt that authorizes
repository changes.

| Required feature | Why |
| --- | --- |
| Interactive session with the chosen local account and repository | The owner needs an ongoing conversation in the right repository. |
| Read Legion skills and repository instructions | The session follows the overseer workflow and local rules. |
| Guardian receipt and launch identity | They establish which session may coordinate the repository. |
| Read the context pack and takeover brief | The overseer needs the current rules, handoff and work status. |
| Shell and Legion MCP access | Shell commands manage waits, and MCP starts dispatches with the caller's identity. |

| Optional feature | Without it |
| --- | --- |
| Session-start hook | The Guardian reads its context through MCP or `legion mcp context`. The hook gives that instruction at session start and after a supported reset. |
| Conversation-specific identity | The launch receipt identifies the Guardian on its own. |
| Turn-end reminders and completion notifications | The overseer uses foreground waits. |
| External channels and pairing | The owner works at the console. |
| Inbox nudge or enqueue | The overseer reads stored messages directly. |
| Reopen a saved conversation | A fresh session takes over with the brief. |
| Session naming | The session has no name to help the owner identify it. |

### Member

| Required feature | Why |
| --- | --- |
| Headless execution | The process runs one task and exits without interaction or approval prompts, and the supervisor can stop it. |
| Staged brief, role markers and task inputs | The brief and supplied inputs give the member its task and boundaries. |
| Read Legion skills and repository rules | The member must follow the task workflow within its assigned scope. |
| Work in the private checkout with the selected account | Reviews preserve the checkout and builds can write and commit within scope. |
| Write the staged report file | Legion collects the report from the assigned output path. |
| Process exit status | Legion uses it with the stop and quota results to determine success. |

| Optional feature | Without it |
| --- | --- |
| Separate final-answer fallback | The launch plan names the captured output or the staged report as its fallback path. |
| Session-start hook | The staged task activates member mode. Members need no MCP tool from Legion; the brief or inbox supplies strategy evidence. |
| Native client sandbox, container or SSH support | The member runs locally. Each additional placement has its own rules. |
| Resume | Each task starts fresh, which needs no previous session. Resume needs a matching settled run. |

### How tools may differ

A tool may meet a feature in its own way. Its skill says which way, and
Legion follows it.

| Variation | What Legion does |
| --- | --- |
| How a member takes its brief: on standard input, or from a file its prompt names | Legion stages the brief and passes the input the launch plan asks for. A tool that must be granted access to the run folder gets that grant from its plan. |
| Where the final answer lands: a separate file, or the captured output | Legion collects the file the plan names as the fallback. |
| How a session gets its ID: reported in the tool's output, or chosen by Legion up front | Legion reads a reported ID through the skill, or records the ID the plan supplies and accepts only that one back. |
| How a session is reopened: by a saved transcript, a reported thread or a saved session folder | The skill's plan checks the evidence. Without it, Legion starts a fresh session. |
| Whether a session can be named, at start only or also on reopen | Legion passes the name where the descriptor allows it, and starts the session unnamed otherwise. |
| How hooks are approved: automatically or by a one-time owner step | Legion shows the skill's approval hint during setup. |
| How limits are read: a usage request with the account's login, a server mode or a headless session | Legion runs the skill's quota reader under its own deadline and shows unknown capacity when the check fails. |
| Where a limit hit shows: the tool's output stream or its error output | The skill's reader recognizes the hit, and Legion records it on that run. |
| Whether an unavailable model is recognized | A recognized error gets a fixed reason naming the model; anything else is a general failure. |
| How a sign-in is proven: a login file is present, or a live check of the identity | Legion checks the file, or checks and pins the identity before each container or worker run. |
| Whether a minimum version is declared | Legion refuses an older version at install, update and dispatch. |
| Which rules file the tool reads, and how it imports another | Repository setup picks the authoritative rules file from the descriptors. |
| Where it can run: this machine, containers, listed SSH systems | Legion admits an account only in a place the skill declares. |
| Which channel kinds it supports | Each channel skill holds one reference per supported tool. |

## Accounts

An account is the owner's login in one tool. It has its own profile
folder, which the tool's own variable points to, and one place where it
runs: this machine, a container or an SSH worker. One tool can have many
accounts side by side, for example two logins on two subscriptions.

| Place | Overseer | Member |
| --- | --- | --- |
| This machine | Yes | Yes |
| Container | No | Yes, when the tool's skill allows containers |
| SSH worker | No | Yes, on the systems the tool's skill lists |

Only an account on this machine can lead an overseer or own a channel.
Container and SSH accounts run members only. A Foundry account is a local
account that reaches models through the owner's Azure Foundry
deployments, paid per use, instead of a subscription.

**Signing in.** The owner signs in, in their own terminal, where the
account runs. Legion opens the tool with the account's folder and leaves
the login to the tool. It does not copy, store or print a login, and it
never answers the tool's questions about where to keep one. One exception
reads a login without keeping it: a tool's quota check may use the
account's own login to ask its provider for usage, as the tool's skill
says. For accounts in a
container or on a worker, Legion checks the sign-in before each run, by
the login file or by a live check, as the tool's skill says.

**Shared limits.** Accounts signed in to the same subscription share its
limits. Legion remembers which accounts form one pool, shows them
together, and counts the members running across the pool. A spent window
on one account blocks a pool mate only when the mate's own reading shows
it too.

**Choosing an account.** The launcher offers local accounts whose tool can
oversee, and reuses the one saved for this repository and Guardian. For a
member, the overseer chooses. It follows the owner's notes first: rules on
placement, exclusions, account purposes, protected accounts and paid use.
Then it uses current limits, the tool's member role and where the account
can run. Legion refuses an account that cannot take the role or cannot
run in its place, and stops a run on an account whose limit is spent. The owner decides the rules, approves paid use
and is asked when a rule conflicts with limits or placement.

**Add, rename, remove.** Adding prepares the folder and the Legion plugin,
installs a missing tool after the owner's yes, and prints the sign-in
command.
Renaming changes the account's name and keeps its folder; an SSH account
is removed and added again instead. Removing forgets the account and its
remembered pool and sign-in check, and keeps its folder. It waits for a
container account's runs to settle. The owner's notes may still name the
old account, and the overseer repairs that wording.

Commands are in the [reference](../reference.md#manage-accounts-and-placement),
and profiles, sign-in checks and placement mechanics in
[Accounts and `legion run`](../../DESIGN.md#accounts-and-legion-run).

## The boundary

```mermaid
flowchart LR
    subgraph Skill["Tool skill: legion-id"]
        Desc["tool.json<br/>descriptor"]
        Plan["plan.py<br/>launch plan"]
        Limits["limits.py<br/>quota and failures"]
        Hooks["hook template"]
        Words["SKILL.md and references"]
    end
    Legion["Legion app<br/>accounts, install, dispatch,<br/>runs, limits, hooks"] -->|reads| Desc
    Legion -->|runs or imports| Plan
    Legion -->|imports| Limits
    Agent["Agent in the tool"] -->|reads| Words
    Hooks -->|copied into| Plugin["plugin hooks"]
```

**In the tool's skill:** facts and formats that belong to one tool. The
descriptor holds the executable, profile variable, roles, sign-in, install
recipe, plugin commands, hook events, placement and optional fields such as
naming and inbox nudges. The launch plan builds the arguments for a run or
a reopen. The quota reader asks for quota and recognizes limit hits and
unavailable models. The container image recipe and the plain-words
operations also live here.

**In Legion:** everything that must behave the same for every tool. The
catalog, accounts and profiles, install and plugin lifecycle, dispatch
admission and runs in every placement, deadlines and process cleanup,
startup context, turn-end reminders and repository rules.

**In each channel skill:** one reference per tool it supports. A tool with
no reference there has no channel of that kind.

The rule: shared code reads the descriptor and names no tool.

Not built: neutral worker and bootstrap code. The worker protocol, its deploy
step and the install bootstraps list the supported tools by name, and some
of their checks apply to one tool only. A new tool needs a change there before it
can run on a worker.

Not built: container version check. The image check script holds each
tool's version banner itself instead of reading the descriptor.

## When something is missing

| Case | What Legion does |
| --- | --- |
| Tool missing | Launch and dispatch refuse with "`<tool>` is not installed" and the command that fixes it. A limits check reports "tool missing". A worker reports the missing program for that login. |
| Tool too old | Install and update check the command against the skill's version banner and any minimum version, skip a command that fails and fail the accounts that use it. Dispatch refuses with "older than `<minimum>`; update it and dispatch again". |
| Role not declared | Automatic selection skips the account. An explicit request is refused: "cannot oversee this repository" at launch, "cannot run as a member" at dispatch. |
| Account in another place | A launch or direct run on a container or SSH account is refused with a message naming where the account runs. |
| Signed out | A limits check shows the reason, such as "not signed in". Where the skill asks for a live login check, dispatch refuses before quota and staging and names `legion account signin <id>`. |
| Limit reached | The runner checks the account before staging. An exhausted window ends the run with "limit reached on `<account>`" and the reset time. A hit during the run is recorded on that run only. |

## Add a tool

This part is the guide for adding a tool skill. The running example is a
made-up tool, Quill (`quill`, ID `quill`). Replace `quill` with your ID.
Copy the offline Sample Studio fixture as a starting point:
[descriptor](../../tests/fixtures/tools/legion-fixture/tool.json),
[launch plan](../../tests/fixtures/tools/legion-fixture/plan.py),
[quota reader](../../tests/fixtures/tools/legion-fixture/limits.py),
[hook template](../../tests/fixtures/tools/legion-fixture/hooks/sample-hooks.json),
recorded [client formats](../../tests/fixtures/tools/legion-fixture/formats.json)
and the rehearsal [test_adding_cli.py](../../tests/python/legion/test_adding_cli.py).
The shipped skills in `plugins/legion/skills/` show other shapes. Keep
tool-specific code in the skill and use the tool's own marketplace and
plugin protocol.

Each checklist item and descriptor field says which roles need it:
**O** for overseer, **M** for member, **O, M** for both. A tool that
declares one role may skip the items for the other. An overseer-only tool
skips the unattended launch plan, member resume, limit-hit and model
readers, containers, SSH workers and their tests.

### The parts of a skill

| Part | File | Roles | What it gives Legion |
| --- | --- | --- | --- |
| Descriptor | `tool.json` | O, M | Static facts: executable, profile variable, roles, sign-in, install recipe, plugin commands, hook events, placement. |
| Launch plan | `plan.py` | O, M | Allowed launch modes and profile edits for every tool. For a member, the arguments for an unattended run or a resume. |
| Quota reader | `limits.py` | O, M | Display constants for every tool, and how to ask the tool for its quota and turn the reply into rows. For a member, limit hits and unavailable models. |
| Hook template | `hooks/<name>.json` | O, M | Optional startup and turn-end hooks in the tool's native format. |
| Image recipe | `Dockerfile` | M | Only for container members. |
| Instructions | `SKILL.md`, `references/` | O, M | Plain-words operations for agents, with commands kept in the references. |

```mermaid
flowchart LR
    subgraph skill["skills/legion-quill/"]
        T["tool.json<br/>descriptor"]
        P["plan.py<br/>launch plan"]
        L["limits.py<br/>quota reader"]
        H["hooks/quill-hooks.json<br/>hook template"]
        R["SKILL.md and references/<br/>instructions"]
    end
    G["tools/generate.py"] -->|validates| T
    G --> C["plugins/legion/tools.json<br/>catalog"]
    H -->|copied by generator| N["plugins/legion/hooks/<br/>native hook files"]
    A["Accounts, install<br/>and plugin setup"] -->|reads| C
    A -->|imports modes and profile| P
    D["Dispatch and resume"] -->|runs over stdin| P
    Q["Limits"] -->|imports| L
    CLI["Quill"] -->|loads hooks from| N
    CLI -->|startup| SS["session_start.py"]
    CLI -->|turn end| TE["legion _turn-end"]
    AG["Agent in Quill"] -->|reads| R
```

### How Legion uses the tool

Account, plugin and sign-in (O, M):

```mermaid
sequenceDiagram
    participant O as Owner
    participant L as Legion
    participant Q as Quill
    O->>L: legion account add quill
    L->>L: Read the entry in tools.json
    L->>Q: Run install.check
    Q-->>L: Reply checked against versionBanner
    L->>L: Create the profile folder, apply PROFILE from plan.py
    L->>Q: plugin.marketplaceAdd, then plugin.install (profile in configEnv)
    L->>Q: plugin.marketplaceList and plugin.list
    Q-->>L: JSON listings, legion row with its version
    L->>L: Check the installed manifest
    O->>Q: Sign in with signinArgs and configEnv
    L->>L: Check sign-in readiness
```

Dispatch, turn end, collect and resume. The coordinating session (O)
starts with `overseerArgs`. The unattended run (M) is the same tool or
another one:

```mermaid
sequenceDiagram
    participant C as Coordinating session (Quill)
    participant L as Legion
    participant P as plan.py
    participant M as Unattended run (Quill)
    C->>L: Dispatch request (MCP)
    L->>L: Check quota and admission
    L->>P: stdin {brief, report, worktree, run, model, resume}
    P-->>L: {args, stdin, fallback, session}
    L->>M: quill + args in the worktree, profile in configEnv
    M->>M: Startup hook runs session_start.py
    M-->>L: Writes the report (or fallback), exits, session ID recorded
    C->>L: Turn ends: hook pipes the stop event to legion _turn-end
    L->>L: Match the event and conversation, with stop_hook_active false and no agent_id
    L-->>C: {} or a block naming runs to wait for or collect
    C->>L: Collect the run
    C->>L: Later: dispatch with resume
    L->>P: stdin with resume set to the recorded session
    P-->>L: args that reopen that session
```

Quota check (O, M):

```mermaid
sequenceDiagram
    participant L as Legion limits
    participant R as limits.py
    participant Q as Quill
    L->>R: Import ARGUMENTS, FRAMED
    L->>Q: quill + ARGUMENTS over stdio, profile in descriptor configEnv, identity prefixes cleared
    L->>R: read_pipe(pipe)
    R->>Q: send() requests, if it is a server
    Q-->>R: receive() JSON replies
    R-->>L: Measurement(rows, observed_at, blocks) or ProbeError
    L->>L: Deadlines, cleanup, admission, bars from BAR_WINDOWS and BAR_SCOPES
```

### Steps

1. **Record the tool.** Write the version, tested systems, arguments, exit
   codes and sanitized replies to
   `tests/fixtures/tools/legion-<id>/formats.json` with a short
   `README.md`:
   - install and version commands, profile variable, sign-in arguments and
     file evidence, interactive arguments (O), unattended arguments and
     fresh and resume IDs and arguments (M), and the quota command and wire
     format;
   - marketplace and plugin commands, both listing shapes, cache and
     manifest paths, and the exported plugin root variable;
   - native startup and stop event names, the stop event's payload key and
     value, `"stop_hook_active": false`, the payload key for the
     conversation ID if present, the hook shell commands and output, the
     rules filename and the literal import prefix.
2. **Write a failing test**, `tests/python/legion/test_<id>.py`, and make it
   pass one checklist item at a time.
3. **Fill the descriptor, plan, reader, hooks and instructions** using the
   checklist and the field table.
4. **Update the docs** listed under "Docs to update".
5. **Build and verify** in the order given at the end.

### Checklist

- [ ] **Identity and naming (O, M).** One ID in the folder name,
  `tool.json` and the `name` in `SKILL.md`: lowercase letters, digits and
  hyphens, starting with a letter. Generation rejects duplicates and
  [helper recipe](../../plugins/legion/helpers.json) IDs; check `command`
  and `configEnv` for case-insensitive duplicates in the
  [catalog](../../plugins/legion/tools.json).
  *Test:* `test_catalog`, `test_eligibility`.
- [ ] **Roles (O, M).** Declare `roles` in `tool.json` and meet the
  [feature tables](#roles) for each declared role. Declaring `overseer`
  requires `overseerArgs`.
- [ ] **Install and version check (O, M).** Set `install` and any needed
  version fields. `install.check` must run and exit without opening a
  window. Without `versionBanner`, install skips the version check.
  *Test:* `test_version_probe_uses_the_skills_defaults`, `test_eligibility`.
- [ ] **Launch modes (O, M).** Every tool needs `plan.py`. Export
  `INTERACTIVE_MODES` (allowed first arguments or aliases) and
  `NONINTERACTIVE_MODES` (exact tokens checked before `--`). A bare
  invocation qualifies; either may be empty (`()` or `set()`). If
  `run --print` alone is unattended, put `run` in the tuple and `--print`
  in the set. Legion uses them to decide which launches get a receipt.
  *Test:* `test_modes` with a `shipped_tool` account and
  `run_account_result`.
- [ ] **Profile settings (O, M).** Export `PROFILE = None` from `plan.py`
  when setup needs no edit; otherwise follow the fixture plan. Add
  `accountSettings` or `allowRules` only if the profile reader uses them.
  *Test:* `test_profile`, `test_refuses_unknown_profile_scope`.
- [ ] **Sign-in readiness (O, M).** Set `signinArgs`, `loginFiles` and any
  `identityEnvironment` fields. When the quota reply shows sign-in, use
  `loginFiles: {}` and raise `ProbeError("not signed in")`. Test with
  `account_command`.
  *Test:* `test_identity`, `test_isolation`,
  `test_worker_signin_uses_only_the_selected_profile`.
- [ ] **Plugin install and discovery (O, M).** Fill `plugin`. For layouts
  the descriptor cannot express, export `installed_manifests` from
  `plan.py`. The tool must load the plugin's MCP server and pass it
  `LEGION_LAUNCH_ID` from its environment, or `plan.py` must export
  `LAUNCH_OVERRIDES` that pass the launch ID and home as arguments.
  *Test:* `test_discovery`, `test_stale_skills_use_descriptor_root_and_manifest`.
- [ ] **Quota (O, M).** Every tool needs `limits.py` with `LABEL`, `TITLE`,
  `ICON`, `BAR_WINDOWS`, `BAR_SCOPES`, `ARGUMENTS`, `FRAMED` and
  `read_pipe`; status and the limits view load them for every tool. See
  "Quota reader" below. Use `check_account` from `legion.services.limits`
  and `probe` from `legion.services.limits.limit_probes`.
  *Test:* `test_limits`, `test_limit_probe_reports_why_it_could_not_run`,
  `test_limit_probe_uses_the_skills_defaults`.
- [ ] **Rules file (O, M).** Set `hooks.rulesFile` and `hooks.importPrefix`
  where supported.
  *Test:* `test_rules_choice_from_descriptors`,
  `test_rules_choice_reads_changed_filename_and_prefix`.
- [ ] **Startup hook (O, M, optional).** If the tool supplies a startup
  hook, follow "Hook template" below and set `hooks.hint` to any required
  first-run approval step.
  *Test:* `test_fixture_generation_round_trip`, `test_conversation`, plus
  the process test `test_hook_commands.py`.
- [ ] **Turn end (O).** Configure `hooks.turnEnd` with the event field and
  the value the tool sends when a turn ends. In the hook, pipe the event to
  `legion _turn-end` and return `{}` if the command fails.
  *Test:* `test_conversation`, plus the process test `test_turn_end_hook.py`.
- [ ] **Launch thread evidence (O).** If the tool reports its thread on
  session start, declare `hooks.threadEvidence` and verify a second event
  leaves the first ID intact. Use `inboxQueueArgs` if the tool can notify
  that thread.
- [ ] **Overseer reopen and naming (O).** Export `overseer_session` from
  `plan.py` to reopen a saved conversation; a local interactive ID can be
  opaque. Set `overseerNameArgs` if the tool can name a session.
- [ ] **Unattended launch plan (M).** `plan.py` reads the stdin request
  (`brief`, `report`, `worktree`, `run`, `model`, `resume`; the last two
  may be `null`) and prints `args` without the executable, `stdin`
  (`"brief"` or `"none"`) and `fallback` (the report fallback path). It
  runs isolated: no sibling imports, no `PYTHONPATH`. An overseer-only
  tool needs no `__main__` entry, because dispatch refuses it first.
  *Test:* `test_fixture_prepares_local_member`, plus the process test
  `test_dispatch_plans.py`.
- [ ] **Member resume (M).** For resume, `plan.py` echoes the ID in
  `session` and passes it to the tool. Supply a fresh `session` only for a
  tool with caller-supplied UUIDs and set `memberResume`.
  *Test:* `test_resume`,
  `test_member_resume_requires_a_settled_uuid_in_the_same_checkout`.
- [ ] **Tool-specific failures (M).** Add `stderr_hit` (a limit hit on
  stderr) or `unavailable_model` to `limits.py`.
  *Test:* `test_selected_skill_reads_terminal_failure`,
  `test_selected_skill_reads_model_failure_at_settlement`.
- [ ] **Container and SSH placement (M, optional).** Start with local
  runs; see "Placement" below.
  *Test:* `test_container_admission_reads_packaged_placement`,
  `test_settings_intersect_ssh_evidence_with_the_protocol_roster`.
- [ ] **Foundry (O, M, optional).** Set `foundry` and export `FOUNDRY`
  from `plan.py`.
  *Test:* `test_provider`, `test_foundry_descriptor_without_recipe_is_refused`.
- [ ] **Channels (O, optional).** See "Channels" below.
- [ ] **Instructions (O, M).** `SKILL.md` and its references; see
  "Instructions" below.
  *Test:* [test_manifests.py](../../tests/python/repository/test_manifests.py).
- [ ] **Docs (O, M).** See "Docs to update" below.
  *Test:* review.

Not supported: sign-in verified only through a separate command such as
`whoami --json`.

### Not built for desktop apps

Each line names a place where Legion needs a command-line entry. A desktop
app that has one for all of them can take the roles its features allow.

- Not built: a start that hands off. Legion starts the tool as a child
  process and keeps the Guardian registration and receipt only while that
  process runs.
- Not built: a profile chosen another way. Each account's folder reaches
  the tool only through the variable in `configEnv`.
- Not built: a launch ID passed another way. The Legion MCP server learns
  the launch from the environment the tool inherits, or from launch
  arguments the plan adds.
- Not built: plugins managed only in an app window. Install, update,
  status and uninstall run the `plugin` commands and read their JSON
  listings.
- Not built: install, version and sign-in without a command. Legion runs
  `install.check`, the version banner check and `signinArgs` as commands.
- Not built: quota without a process. The limits check starts a process
  and reads its replies; a skill can only report the check as failed,
  which shows unknown capacity.

### Descriptor fields

Use the [descriptor schema](../../plugins/legion/schemas/tool.schema.json)
and the fixture descriptor as models.

| Field | Need | Roles | Meaning |
| --- | --- | --- | --- |
| `schemaVersion`, `id`, `command`, `configEnv` | Required | O, M | Version `1`, the short ID, a bare executable name and the tool's account-directory variable. The fixture uses `fixture`, `sample-cli` and `SAMPLE_HOME`. |
| `roles` | Required | O, M | A nonempty list of distinct roles, such as `["overseer", "member"]`. See [Roles](#roles). |
| `signinArgs` | Required | O, M | Sign-in arguments such as `["connect"]`. An empty list starts the tool directly. |
| `loginFiles`, `loginFiles.ready`, `loginFiles.link` | Required (`{}` if none) | O, M | Only two keys: `ready` names a sign-in file, for example `{"ready": "session.json"}`; `link` names a file Legion checks for filesystem links before reopening a run, for a tool whose login file can exist while it is signed out. |
| `inboxQueueArgs` | Optional | O | Arguments for a channel or inbox wake pointer. Use whole arguments `{session}` and `{pointer}` for the active thread and the message pointer. Omit for tools without notifications. |
| `foundry` | Required | O, M | Use `null` without Foundry support. |
| `overseerArgs` | Required for `overseer` | O | Arguments for an interactive coordinating session, such as `["studio"]`. Use `[]` if the default invocation opens that session. |
| `install`, `install.check`, `install.hint`, `install.windows`, `install.macos`, `install.linux` | Required | O, M | A check beginning with the executable basename, such as `["sample-cli", "--version"]`, an install hint, and a recipe per system. `install.windows` is `null` without an automatic recipe. |
| `install.macos.needs`, `install.macos.commands`, `install.macos.docs`, `install.linux.needs`, `install.linux.commands`, `install.linux.docs` | Required | O, M | Helper IDs, commands as argument arrays, and the install documentation. Empty command arrays can accompany manual instructions. |
| `plugin`, `plugin.marketplaceAdd`, `plugin.marketplaceAddRef`, `plugin.marketplaceRemove`, `plugin.marketplaceUpdate`, `plugin.marketplaceList` | Required | O, M | The tool's native marketplace arguments. The add commands use `{source}`; the pinned form also uses `{ref}`. |
| `plugin.install`, `plugin.uninstall`, `plugin.update`, `plugin.list`, `plugin.marketplaceListing`, `plugin.listing` | Required | O, M | Native plugin arguments and both JSON listings. The list command can use `{marketplace}`. Each installed row needs a literal `version` matching the manifest. |
| `plugin.marketplaceListing.format`, `plugin.marketplaceListing.nameField`, `plugin.listing.format`, `plugin.listing.idField`, `plugin.listing.enabledField` | Required | O, M | `json` and the keys observed in both replies. |
| `hooks`, `hooks.hint` | Required | O, M | The first-run hook approval step, or an empty hint if the tool needs none. |
| `versionBanner`, `versionCheckArgs`, `minimumMemberVersion` | When the banner or flags differ | O, M | A regular expression containing `{version}`; flags needed before `--version`, such as one that turns off automatic updates; a minimum when older releases lack features a run needs. |
| `install.windows.wingetId`, `install.windows.portableCommand`, `install.windows.download`, `install.windows.npmWhenAvailable` | Windows recipe | O, M | The first three are required for a recipe; choose the supported download form per entry from the schema. Add the npm path when the tool supports it. |
| `identityEnvironment.prefixes`, `identityEnvironment.configVariable`, `identityEnvironment.directory`, `identityEnvironment.reserved`, `identityEnvironment.clearOnLaunch` | Tool reads identity from the environment | O, M | Names and directory the tool uses for identity, plus names that need protection or clearing. The fixture declares `SAMPLE_LOGIN_`, `SAMPLE_LOGIN_DIR` and `sample-login`. |
| `identityEnvironment.probeDefaults` | Probe needs | O, M | Non-secret probe defaults. |
| `identityEnvironment.grantPrefixes` | A prefix is reserved for launch controls | M | Case-insensitive prefixes that Legion reserves for both container build and runtime grants across all packaged tools. |
| `identityEnvironment.guestDefaults`, `identityEnvironment.localPresenceOnly`, `identityEnvironment.requiresTerminal` | Container or worker needs | M | Non-secret guest defaults. `localPresenceOnly` with `loginFiles.ready` makes a file-presence check. `requiresTerminal` if sign-in needs a terminal. |
| `accountSettings`, `allowRules` | Profile reader uses them | O, M | Profile settings or permission rules. |
| `foundry.deploymentPrefix`, `foundry.aliases`, `foundry.preferredToken` | Foundry support | O, M | Deployment prefix and alias list; optionally prefer a token from a deployment name. |
| `overseerNameArgs.arguments`, `overseerNameArgs.onResume` | Session naming | O | An argument template such as `["--name", "{name}"]` and whether it applies on resume. |
| `memberResume.directory`, `memberResume.argumentPrefix` | Caller-supplied run IDs | M | The session directory and exact argument prefix. |
| `plugin.defaultConfigDir`, `plugin.listingEnv` | Tool needs them | O, M | The default profile and the environment for listings. |
| `plugin.installedRoot`, `plugin.manifestPath`, `plugin.rootEnv` | Versioned or nested cache | O, M | `installedRoot` is the cache path relative to the profile, for example `plugins/cache/marketplace/legion`. Each copy, including a version subfolder such as `1.2.3`, holds the manifest at `manifestPath` relative to that copy (`plugin.json` by default). `rootEnv` is the root variable the hook uses. |
| `plugin.marketplaceListing.collectionField`, `plugin.marketplaceListing.rootField`, `plugin.listing.collectionField`, `plugin.listing.marketplaceField` | Nested or split listings | O, M | Paths to nested arrays, such as `workspace.extensions`; the source root where reported; the marketplace column when plugin ID and marketplace come back separately. |
| `hooks.rulesFile`, `hooks.importPrefix` | Tool reads a rules file | O, M | The rules filename and literal import prefix, including the trailing space. |
| `hooks.turnEnd` | Turn-end reminders | O | `turnEnd` holds the event key and the required value. For example, `"turnEnd": ["hook_event_name", "Stop"]` matches `{"hook_event_name": "Stop", "stop_hook_active": false}`. |
| `hooks.threadEvidence` | Session-start hook supplies the thread ID | O | Give the event field, its required value and the field containing the thread ID, in that order. Legion records the first matching nonempty ID per Guardian launch for resume and live inbox nudges. Omit this when the launch plan supplies the ID up front. |
| `install.container`, `install.sshSystems` | Placement beyond local | M | Enable containers only after real guest checks pass. List only SSH systems with evidence. |

### Implementation notes

**Launch plan.** The fixture shows the `__main__` entry point (M), the
required `INTERACTIVE_MODES`, `NONINTERACTIVE_MODES` and `PROFILE`, and
optional `overseer_session` (O) and `FOUNDRY`. Other optional exports:
`reported_session_id` reads a session ID from output (O, M);
`installed_manifests` discovers installed copies and `marketplace_ref`
reads a pinned ref (O, M); `LAUNCH_OVERRIDES` prepends arguments to a
coordinating or interactive launch (O); `FALLBACK_MANIFEST` names an
alternate manifest to check during update (O, M).

**Quota reader.**

- List extra identity prefixes to clear during probes in
  `PROBE_IDENTITY_PREFIXES`. Legion uses the descriptor's `configEnv` to
  select the profile.
- Set `LABEL`, `TITLE`, `ICON` and `BAR_WINDOWS` (short window, week,
  month; each a tuple of accepted names or `None`). `BAR_SCOPES` maps
  limit IDs to allowed windows, or `None` for all windows; `{}` for bars
  from unscoped rows only.
- Set `ARGUMENTS` to the probe arguments. Inspect the raw wire output: an
  LSP-style `Content-Length` header and blank line mean `FRAMED = True`;
  one JSON object per line means `FRAMED = False`.
- A one-shot command can call `pipe.receive()` directly. A request and
  response server uses `Stdio.send()` and `receive()`, or
  `rpc(pipe, id, method, params)` from
  `legion.services.limits.limit_probes._shared`, which adds the `jsonrpc`
  envelope for framed pipes.
- `read_pipe(pipe: Stdio)` returns `Measurement(rows, observed_at, blocks)`.
  Time is in Unix seconds. `blocks` maps `None` (account-wide) or a model ID
  to a reset `datetime`; `{}` without a known block. Pass verified
  `identity=` if available. Report unknown measurements as unknown; Legion
  owns deadlines, cleanup and admission.
- Import `LimitRow`, `Measurement` and `ProbeError` from
  `legion.services.limits.limit_probes` and `Stdio` from its `_stdio`
  module. Keep Legion imports inside skill functions to avoid import
  cycles; for annotation-only types use `TYPE_CHECKING` and postponed
  annotations.
- For a tool whose quota comes from its own login or output, export
  `probe_command` to run a helper instead of the tool, and name a module
  with an `OutputStream` class in `OUTPUT_STREAM` (M).
- For a live login check in containers or on workers, export
  `check_login_stdio`; for a container probe, `probe_guest` (M).

**Hook template.** Put the template in the skill's `hooks/` with a unique
lowercase JSON filename that starts with a letter and uses letters, digits
and hyphens. The generator copies it into
[the plugin's hooks](../../plugins/legion/hooks) and checks
`plugin.rootEnv`. Use the event names and entry structure the tool
documents. Run `session_start.py` offline with `--format text` for plain
text or `--format context-json` for an `additionalContext` object. This
POSIX example uses entries keyed `SessionStart` and `Stop`:

```json
{"hooks": {
  "SessionStart": [{"hooks": [{"type": "command", "command": "uv run --no-project --no-python-downloads --offline --quiet --python \">=3.12\" \"${QUILL_PLUGIN_ROOT}/hooks/session_start.py\" --format text"}]}],
  "Stop": [{"hooks": [{"type": "command", "command": "legion _turn-end || echo '{}'", "timeout": 5}]}]
}}
```

On Windows use the shell and keys the tool supports, for example
`commandWindows` with `"$env:QUILL_PLUGIN_ROOT\hooks\session_start.py"` in
PowerShell (double the backslashes in JSON). The shipped templates show a
`commandWindows` key and separate `powershell` and `bash` keys.
[test_manifests.py](../../tests/python/repository/test_manifests.py) pins
the existing hook command strings.

**Manifests.** Reuse the existing marketplace registration of
`./plugins/legion` at the repository root and the plugin manifests under
`plugins/legion/` when the tool accepts one of their formats. Add a
marketplace or plugin manifest only if the tool requires a different path
or format. Point it at `skills/`, the generated hook and the MCP server
where required, and set `plugin.manifestPath`.

**Instructions.** The `SKILL.md` description starts with `Use when`, as
[test_manifests.py](../../tests/python/repository/test_manifests.py)
checks. Keep commands, paths and flags in the references. State there what
this tool supports: its placements, how it reopens and names sessions,
how it proves a sign-in and how it reads limits.

```markdown
---
name: legion-quill
description: Use when installing Quill, signing in, checking quota, running a session or managing the plugin.
---
# Quill tool
## Operations
- Install the tool. See references/install.md.
- Sign in to an account. See references/accounts.md.
- Check quota. See references/limits.md.
- Run or resume a session. See references/run.md.
- Manage the plugin and hooks. See references/plugins.md.
```

| Reference | Roles | Contents |
| --- | --- | --- |
| `references/accounts.md` | O, M | Profile path or variable, sign-in command and sign-in check. |
| `references/install.md` | O, M | Prerequisites, approved install and version-check commands per supported system, any manual steps, and the supported placements. |
| `references/limits.md` | O, M | Quota check command; the windows, resets, and signed-out or unavailable results. |
| `references/run.md` | O, M | Interactive invocation, reopen and naming (O); unattended invocation, where the report goes, and the same-account and checkout rules for resume (M). |
| `references/plugins.md` | O, M | Native marketplace and plugin list, install, update and remove commands. Hook approval steps or a note that no approval is needed. |

**Channels (O).** For each supported channel add one
`references/tools/<id>.md` in that channel's skill. Use the exact tool ID
as the filename stem. Follow the [channel reference format](channels.md)
and explain how the session connects, receives messages and replies.
Leave the file absent for an unsupported pair. Keep channel instructions
out of the tool skill. Test a request with and without the file. Verify
that `legion status` lists the tool for the binding and that only an
authorized Guardian can connect.

**Placement (M).** Start with local runs. For container or SSH support,
follow the [placement rules](../reference.md#member-placement). Container
support needs a skill `Dockerfile` on the shared
[base](../../plugins/legion/containment/Dockerfile.base), and checks of
the shared guest, dedicated account, version and member UID. Legion also
checks the existing SSH protocol roster, which a descriptor cannot extend.

### Test kit

- Follow the [test style checks](../../tests/python/test_style.py) and run
  them early. Use `pytest.MonkeyPatch.context()` for scoped patches,
  because `monkeypatch.undo()` lifts the test fence.
- For recorded tool replies, use
  `write_shim(tmp_path / "bin", entry.command, Path(__file__).with_name("fake_cli.py"))`
  from [fake_cli.py](../../tests/python/legion/fake_cli.py) and set
  `FAKE_CLI_LISTING_FORMATS` to your tool's `formats.json`. Under
  `listings`, key each JSON reply by its space-joined arguments without the
  executable, such as `"plugin list --json"`.

| Test | Roles | Fixture or recipe |
| --- | --- | --- |
| Account, modes, plan and limits | O, M | `entry, account, plugin = shipped_tool("quill", tmp_path, monkeypatch)` from [launcher_fakes.py](../../tests/python/legion/launcher_fakes.py) reads the generated catalog and stages the plugin, bootstraps and `tools/`. Its PATH stand-in prints the profile and arguments and exits 3. For quota replies, replace `_shared.open_stdio` with a context manager yielding a fake with `send`, `receive` and `framed`. |
| Plugin discovery | O, M | Copy `test_discovery`'s `_plugins.Source.resolve` and fake `_plugins.run_command` recipe using the shipped tool's account and staged plugin. Use `plugin.parents[1]` as the source checkout, including for updates. Fake install copies the plugin into the native cache, at `<installedRoot>/<version>` for a versioned cache. Match the installed manifest version in the listing. Assert install, skip, update and refusal through `_plugins.install`. |
| Hook and catalog round trip | O, M | Register `generator` from `test_tools_index` and request it as a fixture argument. Follow `test_fixture_generation_round_trip` for `generator.PLUGIN_ROOT`, `CliRunner`, byte comparisons, `--check` failure and hook removal. |
| Sample Studio rehearsal | O, M | Use `packaged_fixture` and `sample` for the Sample Studio fixture. Use `shipped_tool` for tools in the shipped catalog. |

### Docs to update

| File | Where to add the tool |
| --- | --- |
| [docs/reference.md](../reference.md) | Add install, account and plugin links under [Prerequisites and CLI guides](../reference.md#prerequisites-and-cli-guides), and a row in the [Skills](../reference.md#skills) table. Update the sentences with `can take over later`, `lists the supported coding CLIs` and `Outstanding waits or results`. Review Telegram and placement where they apply. |
| [AI.md](../../AI.md) | Add the tool to the `Register accounts for` bullet in Capabilities and add its turn-end event to the turn-end hook list. |
| [DESIGN.md](../../DESIGN.md) | Add the tool to the list in "The idea". In "Session-start hook" add its output format, and in "Turn-end hook" its event, the event key and value, and the conversation key, using the descriptor table's example as a model. Review placement and skill references where they apply. |
| [README.md](../../README.md) | Update if the quick start or what Legion offers changes. |

### Build and verify

Run from the repository root, in order. Steps and tests marked M apply
only to a tool with the member role.

1. Set an absolute `UV_PROJECT_ENVIRONMENT` outside the plugin in every
   shell that runs uv against `plugins/legion`:

   ```powershell
   $env:UV_PROJECT_ENVIRONMENT = Join-Path $PWD '.legion/temp/python/env'
   ```

   ```sh
   export UV_PROJECT_ENVIRONMENT="$PWD/.legion/temp/python/env"
   ```

2. Generate the catalog, hooks and editor schemas, then confirm the
   generated files are current. The catalog carries the hook approval hint
   for lifecycle commands. Keep hook event fields in the skill descriptor.
   Adding a tool changes `tools.json` and adds its generated hook. Review
   schema changes whenever you edit a descriptor model.

   ```sh
   uv run --project plugins/legion python tools/generate.py
   uv run --project plugins/legion python tools/generate.py --check
   ```

3. Run the new tool's tests with `--no-cov` for a short result:

   ```sh
   uv run --project plugins/legion --frozen --extra mcp --group dev pytest --no-cov tests/python/legion/test_quill.py
   ```

4. Run the gate:

   ```sh
   uv run --no-project python tools/check.py
   ```

5. Add the tool's process cases and run the files that apply. Set
   `LEGION_TEST_PWSH` to the absolute path to `pwsh` for the PowerShell 7
   cases (`$env:LEGION_TEST_PWSH = (Get-Command pwsh).Source` in
   PowerShell).

   | Process test | Roles | What to add |
   | --- | --- | --- |
   | `test_hook_commands.py` | O, M | Load the tool's generated startup command for each supported shell in `manifest_commands`. Add those cases to the POSIX or Windows parametrization with the tool's root variable, startup output format and event payload. |
   | `test_turn_end_hook.py` | O | Add each generated stop command to `COMMANDS` and its tool ID and native payload to `TOOLS`. Select the shell in `run_command` and check the manifest's timeout in `test_manifests_stop_a_stalled_turn_end_command`. |
   | `test_dispatch_plans.py` | M | Shared cases use the packaged catalog. Add a tool-specific test for the exact fresh and resume arguments, stdin mode and fallback path. |

   ```sh
   uv run --project plugins/legion --frozen --extra mcp --group dev pytest --no-cov -m integration tests/python/legion/test_hook_commands.py tests/python/legion/test_turn_end_hook.py tests/python/legion/test_dispatch_plans.py
   ```

6. Run the Sample Studio rehearsal; expect zero `XFAIL` or `XPASS`:

   ```sh
   uv run --project plugins/legion --frozen --extra mcp --group dev pytest -rxX tests/python/legion/test_adding_cli.py
   ```

7. Check the wheel:

   ```sh
   uv run --project plugins/legion --frozen --extra mcp --group dev pytest -m wheel tests/python/test_wheel.py
   ```

8. For a real tool, add [installed-client cases](../../tests/integration/run.py)
   and [CI matrix](../../.github/workflows/integration.yml) entries for each
   supported system. Exercise the marketplace and plugin lifecycle, skill
   and hook discovery, root expansion and the supported run paths.

`test_quill.py` proves the new tool; the rehearsal proves the shared code
against Sample Studio.
[`legion-fourth`](../../tests/fixtures/tools/legion-fourth) is a
descriptor fixture for generator argument tests. Keep both fixtures out of
the shipped catalog and wheel.

## Related designs

- [The member boundary](members.md) for what a member may reach.
- [Channels and Guardian messages](channels.md) for channel references per
  tool.
- [Commands and answers](commands.md) for the shell bridge.
