# Commands and answers

**Status: partly built.** The answer shape, shell bridge and JSON reads are
in place. [AI.md](../../AI.md) holds the current contracts. The
[tools by noun](#tools-by-noun) are designed but not yet built.

## Why one shape

A script that lists goals and checks account limits needs to know whether
each call worked before it can use the result. A list can be empty, a
successful call can carry a warning, and a failed call needs a reason.

The design gives scripts one way to read all three cases. It also gives a
shell without an MCP client access to every Legion MCP tool. The tools
define the operations, their arguments and their results. The shell bridge
uses those definitions so a new tool is available through both routes.

## The answer

In JSON mode, Legion writes exactly one object to standard output on
success or failure. Progress goes to standard error, so a script can read
the entire output as JSON. Every answer has all four fields.
If Legion cannot parse the command line, it prints usage text on standard
error and exits 2, so scripts can detect usage errors even without JSON.

```json
{"ok":true,"data":[],"warnings":[],"error":null}
```

```json
{
  "ok": false,
  "data": null,
  "warnings": [],
  "error": {
    "code": "refused",
    "message": "Legion members can only read goals and backlog"
  }
}
```

- Read `ok` first. It says whether the operation succeeded.
- `data` holds the result. An empty list `[]`, empty object `{}` or empty
  string `""` is a value. Use `null` when there is no result, including
  on failure.
- `warnings` lists messages about the call. It is `[]` when there are none.
  A warning alone leaves `ok` true. For example, saving a note can succeed
  even if Legion warns about recording the activity.
- `error` is `null` on success. On failure, use `code` to decide what to
  do and show the caller the plain words in `message`.

| Exit | Error code | Meaning |
| --- | --- | --- |
| 0 | None | The operation succeeded. |
| 1 | `refused` | The bridge blocked a member from calling the tool. |
| 1 | `failed` | Any other failure, including a tool error or missing MCP dependencies. |
| 2 | `usage` | The caller needs to correct the command, tool name or arguments. |

A refusal inside a command or tool, such as a missing Guardian launch,
arrives as `failed` with the original refusal message.

Today two commands keep their own exit codes so scripts can act on the state of
a dispatch. Neither takes `--json`.

- `wait` returns 0 for done, 1 for failed, 2 for an unknown ID or bad usage,
  3 for stopped, 4 for lost and 5 for pending or overdue.
- `collect` returns 0 for settled or abandoned, 1 for refused or failed,
  4 for an unreachable placement or unconfirmed Docker stop and 5 for still active.

## Which commands answer in JSON today

| Command after `legion` | How to request the answer |
| --- | --- |
| `status`, `limits`, `activity <tag>` | Add `--json`. For `limits`, name at least one account with `--id`. |
| `goals list`, `goals show <id>`, `backlog list`, `backlog show <id>` | Add `--json`. |
| `takeover-brief`, `remember <text>` | `--json` is required. |
| `update --check` | Add `--json` for a `data` object with `installed`, `available` and `newer`. |
| `container info`, `channel check` | Add `--json` for an array in `data` with one string per line of the usual text output, in order. |
| `mcp <tool>` | Calling a tool returns JSON automatically. Help is plain text. |

For the same operation and inputs, `data` equals the MCP tool result.
For example, `legion goals list --json` and `legion mcp goals -p action list`
put the same goal list in `data`. Field names keep their spelling and case.
Warnings that belong to a status report or takeover brief stay in
`data.warnings` so readers get the complete report.

For an object result, use MCP's `structuredContent` directly. When the MCP
library wraps a non-object result in `structuredContent.result`, use the
value inside. That gives `limits` an array and gives `progress` and
`dispatch_close` strings. A tool that calls a CLI command in turn reads
`data` on success and reports `error.message` on failure. The caller gets
only one answer.

## Reaching tools from a shell

```text
Shell ----> legion mcp <tool> bridge ---+
                                       +---> Legion tool
MCP client ----------------------------+
```

The bridge opens an in-memory session with the same MCP server. It asks
the server for tool names and input schemas. Each call gets the usual
validation, request context and time limits. Dispatch progress goes to
standard error.

```text
legion mcp
legion mcp --help
legion mcp <tool> --help
legion mcp <tool> [-p <path> <value>]...
legion mcp <tool> --input <file|->
```

Bare `legion mcp` starts the server on standard input and output.
`legion mcp --help` lists tool names. `legion mcp <tool> --help` shows the
tool's description and input schema. Both print plain text.
Name a tool without `--help` to call it once.

### Set one value at a time

```sh
legion mcp goals -p action list -p all true
legion mcp limits -p 'accounts[0]' codex-a -p 'accounts[1]' codex-b
```

Each `-p` assigns one value in the argument object. Use dotted names for
nested fields. The root `$` is optional, so `target.kind` and `$.target.kind`
mean the same thing. Use `[0]` for the first array element. Quote a key
inside brackets to keep punctuation in its name. For example, the following
fragment sets one entry in a strategy write's tag map.

```sh
-p "tags['goals/x.json']" hp5ydxf1da
```

Assignments run in order and create missing objects and arrays. An index
can append one element at the end. Skipping an index or setting the same
field twice is a usage error. Empty paths, negative indexes, wildcards,
recursive searches (`..`), filters and slices are also usage errors.

### How values get their types

The bridge follows the tool's input schema through fields, map keys and
array items. It follows schema references and uses the non-null type of
an optional field.

- Strings and enum values keep the supplied text.
- Integers and numbers become numeric values. Booleans take `true` or `false`.
- Objects and arrays take JSON, as in `-p accounts '["codex-a"]'`.
- If the schema gives no single type, the value stays text. For example,
  `-p item.revision 3` sends `"3"` because the tool leaves that field
  untyped. To send the number `3`, supply the whole `item` as JSON or use
  `--input`.

### Supply the whole request

Use `--input args.json` to read one JSON object from a file or `--input -`
to read it from standard input. For example, this asks for all goals.

```sh
echo '{"action":"list","all":true}' | legion mcp goals --input -
```

Choose either `--input` or `-p`. Mixing them gives `usage` and exit 2.
The same applies if a value cannot be parsed as the field's type, the JSON
is invalid, the `--input` file is unreadable or the input is anything
other than one JSON object.

The bridge checks the complete object against the tool's input schema
before calling the tool. Invalid input gives the validation message with
`usage` and exit 2.

## Who may call what

The session's shell passes on its Guardian launch ID (`LEGION_LAUNCH_ID`),
Legion home (`LEGION_HOME`) and member markers (`LEGION_ROLE` and `LEGION_TASK`).
The bridge uses the same checks as MCP. A write needs a Guardian launch
receipt for the target repository. A separate terminal without that launch
cannot write, even from the same directory. Setting `--home` before `mcp`
selects a home and grants no permission.

Either `LEGION_ROLE=member` or a set `LEGION_TASK` identifies a member.
Members can call only `goals` and `backlog`, with `list` or `show`. They can
read every tool's help. The bridge refuses other calls before running the
tool, including `legion mcp status`. Members retain access to the separate
`legion status` command.

## Tools by noun

Choose the tool by what you want to work with. Use `view` to choose a
status report and `action` to choose what to do. Here is the planned set.

| Tool | Actions and inputs |
| --- | --- |
| `status` | `view` is `overview` (default) or `takeover`, with optional `repo`. |
| `limits` | `accounts` lists the accounts to check. |
| `notes` | `add` takes `text` and optional `scope`, `repo` and `override`. |
| `goals`, `backlog` | `list` accepts `all`, `show` takes `id`. Both accept `repo`. |
| `goals_write`, `backlog_write` | `add`, `set`, `move`, `reorder`, `close` and, for backlog, `pick_up` take `tags` plus `item`, `repo`, `why`, `target` and `intent` as needed. |
| `activity` | `since` gives the starting tag, with optional `repo`. |
| `dispatch` | `start` takes `request`. `progress`, `collect` and `close` take `id`. Only `collect` accepts `abandon`. |

```text
Current tools                          Planned calls
status, takeover_brief             ->  status (overview, takeover)
remember                           ->  notes (add)
dispatch, progress, dispatch_close ->  dispatch (start, progress, close)
shell collect                      ->  dispatch (collect)
```

Each tool either offers only reads or groups one noun's actions for the
overseer alone. Both client permissions and the bridge's list of tools for members
work by tool name. Keep reads separate wherever members need them or the
owner may want to approve them automatically. Members can still read only
`goals` and `backlog`. The server blocks all `dispatch` actions for members.
Approving `dispatch` automatically covers all four actions, even if the
caller only wants to check progress.

The error codes stay `usage`, `refused` and `failed`. On a successful
`collect` call, `data` holds the state (`settled`, `abandoned`,
`unreachable` or `active`). Legion gives `collect` more time than an
ordinary call so Legion can contact the worker and recover the result.

### What stays in the shell

Owners keep `status`, `limits`, `goals`, `backlog`, `wait` and the bootstrap
commands. Only the owner can run `forget-container` at the terminal.
It has no MCP action because only someone at the machine can confirm
that the engine is gone.

The separate `takeover-brief`, `remember`, `progress`, `dispatch-close`,
`activity` and `collect` commands go away. If the MCP server is unreachable,
use `legion mcp <tool>` to run the same tool in memory. Printed recovery
hints show how to collect a result.

```sh
legion mcp dispatch -p action collect -p id <id>
```

## Later steps

Give all channels one tool that finds the Guardian's channel from the launch.
Shorten the commands owners type and update the skills to use the same forms.
