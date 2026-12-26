# Packages of a skill

A skill for a tool or a channel can need Python packages that Legion does not use. This document says how the skill names them, when Legion installs them and how its code then runs.

**Not built.** This is approved design. The channel is built first, the tool second.

## The idea

- The skill names its packages in its manifest. Legion's own files name no package of a single tool or channel.
- Nothing is installed in advance. Legion asks the owner once, when the tool or channel is first used.
- Each such skill gets its own Python environment. It holds only the packages of the skill, so their versions cannot clash with those of Legion or of another skill.
- A channel with packages runs as its own program. It speaks the same contract as [an own program](post.md#calls-for-an-own-program) of the owner. Only the way of delivery differs: Legion starts it and uses its standard input and output instead of HTTP.

```mermaid
flowchart LR
    X["Own program, started by the owner"] <-->|"contract, by HTTP"| P["Post in Legion's service"]
    C["Channel program of a skill, started by Legion"] <-->|"contract, by pipe"| P
    C <--> V["Provider"]
    E["Environment with the skill's packages"] --- C
```

The separation protects versions and keeps a crash away from the service. It does not protect from a harmful package. A package runs with the rights of the owner's account, as Legion does.

## The manifest

```json
{
  "id": "lantern",
  "program": "channel",
  "dependencies": ["lantern-sdk==2.4.1"]
}
```

| Field | In | Means |
| --- | --- | --- |
| `program` | `channel.json`, instead of `part` | A folder of the skill with a `__main__.py`. Legion runs it as a program |
| `dependencies` | `channel.json` and `tool.json` | Packages, each as `name==version` or `name[extra]==version`. Links, paths and options are refused |

A channel has either `part` or `program`. A `part` is Python code that runs [inside the service](post.md#a-channel-from-a-skill) and uses the libraries installed with Legion, such as [Telegram](telegram.md). `dependencies` need a `program`.

The packages that a dependency brings along are chosen by `uv`, so their versions can differ between two computers.

## When Legion installs

| Moment | What happens |
| --- | --- |
| Legion is installed or updated | Nothing |
| The owner chooses the channel under "Connect a channel" for the first time, or adds the first account of the tool | Legion names the packages and asks once. After the yes it makes the environment and goes on |
| A connected channel, a window or a member starts, and the environment for the present list is missing | Legion makes it without a question. This is how an update of the list arrives |
| The service starts | Before it starts a channel, it removes every environment that no connected channel and no tool with an account needs. If it cannot read the settings, it removes nothing |

While an environment is made, the page shows "Installing packages…" and other channels go on. If it fails, for example without internet, the owner sees the reason in one line:

- **Connecting a channel or adding an account:** nothing is connected or added. The owner can try again.
- **A connected channel:** it is off and tries again with the usual pauses. Its letters wait.
- **A window or a member of a tool:** the start is refused with the reason.
- **Waking a window:** it never installs. The letter waits for the next turn.

## The environment

An environment is a folder `packages/<skill>/<fingerprint>` in Legion's home. The fingerprint is 12 characters made from the list and the version of Python, so an update of Legion with the same list keeps it. Legion does not change an environment later. It makes it under a temporary name and renames it when it is complete. If two programs make the same one, the first complete one stays and both use it.

Legion makes it with `uv venv --relocatable`, with the Python that runs Legion. The service looks for `uv` on the `PATH` and then in the folders that Legion's installer uses, because a program started at login can have a shorter `PATH`.

The environment of a tool also gets pydantic, which every role script may use.

## The contract through the pipe

Each side writes one JSON object on one line, in UTF-8. A call has a number and a name. The answer has the same number with `result` or `error`. Both sides can ask, and answers can come in any order.

| Call | From | Same as for an own program |
| --- | --- | --- |
| `channel` | Program | `GET /channel` |
| `letter` | Program | `POST /channel/letters`. The call carries what the form has as `metadata` |
| `entry` | Legion | `GET /channel/entries/{entry}`. Legion sends a ready entry by itself, so the program does not ask for a list |
| `result` | Program | `POST /channel/entries/{entry}/result` |

The fields, the meaning of a left out `sender`, the commands, the results and the refusal codes are the same. The contract has one description, in [Calls for an own program](post.md#calls-for-an-own-program).

A channel from a skill needs a few things that an own program does not have:

| Call or field | From | Means |
| --- | --- | --- |
| `pair` | Legion | Begin the [pairing](post.md#pairing). The answer is the account, the address, the person, the place and the code |
| `ask`, `show`, `code`, `wait` | Program | The four calls of the pairing |
| `open` | Legion | Connect. It brings the secrets by name, the private folder, and the writer and place from the pairing |
| `writer` and `place` in `letter` | Program | Who wrote it and where. Post checks them for each letter |
| `path` of a file | Both | The absolute path of the file, instead of its bytes |

```mermaid
sequenceDiagram
    participant S as Service
    participant C as Channel program
    participant V as Provider
    S->>C: {"id": 1, "call": "open", "secrets": …, "folder": …}
    C->>V: connect
    C-->>S: {"id": 1, "result": null}
    V->>C: "hi"
    C->>S: {"id": 1, "call": "letter", "message": "m81", "text": "hi"}
    S-->>C: {"id": 1, "result": {"status": "accepted"}}
    S->>C: {"id": 2, "call": "entry", "entry": "e43", "text": "hello"}
    C->>V: "hello"
    C->>S: {"id": 2, "call": "result", "entry": "e43", "status": "arrived"}
```

The lines in the drawing are shortened.

**Files.** The size of a file has no limit here either, because only its path goes through the pipe. For a file to Legion, the program saves it in its private folder and names the path in `letter`. After the answer it deletes the file, so for a moment the file needs its size twice. The program downloads files only for the writer and place that `open` named. A file from Legion can be read until the program reports the result.

**Keys.** The secrets go through the pipe. They are not on the command line, in the environment or in a file.

**Errors.** When the provider refuses the key, the program answers or reports the error code `key`. The channel stops until the owner changes the key. An error with a text for the owner is shown on the page of the channel.

## The life of the program

- Pairing and each connection have their own program. A new attempt starts a new one.
- To stop it, Legion closes its input. The program ends what it can and exits. This also happens when the service is killed. If it is still there after five seconds, Legion ends the program that it started. There is no call to cancel one entry.
- If the program ends by itself, the channel shows that it is not connected. Legion starts it again with the same pauses as after a lost connection. An entry without a result counts as "may have arrived".
- Standard output is only for the contract. The program must keep the messages of its packages away from it. Legion discards standard error, because it could hold a key.

Rules for the one who builds either side: read the pipe in a thread, because the asynchronous loop of Python cannot read standard input on Windows. Do not limit the length of a line, because a letter can have a very long text. On Windows the Python of an environment can start a second process, so ending the program must end both.

## How a tool runs

The scripts `member.py` and `overseer.py` already run as [their own programs](tool-roles.md#calling-a-script). For a tool with dependencies, Legion starts them with the Python of the skill's environment. Nothing else changes. Making the environment does not count into the ten seconds of a script.

These scripts run on this computer, also for members in a container or on a worker, so nothing is installed there. `account.py` and `limits.py` run [inside Legion](tool-roles.md#what-stays-inside-legion-for-now) and cannot use the packages.
