# Packages of a skill

A skill for a tool or a channel can need Python packages that Legion itself does not use. This document says how the skill names them, when Legion installs them and how its code runs with them.

**Built** means the code does this. **Not built** is approved design. Nothing in this document is built yet.

## The idea

- The skill names its packages in its manifest. Legion's own files name no package of a single tool or channel.
- Nothing is installed in advance. Legion asks the owner once, when the tool or channel is first used.
- Each skill with packages gets its own Python environment. Its packages and those of Legion or of other skills do not meet.
- The code of such a skill runs as its own program. Legion starts it and talks to it with JSON through standard input and output.
- A skill that names no packages works as before, without an environment.

```mermaid
flowchart LR
    subgraph service["Legion's service"]
        P["Post"]
        T["Channel without packages"]
    end
    subgraph own["Own program, own environment"]
        R["Legion's runner"] --> C["Channel with packages"]
    end
    P -->|calls| T
    P <-->|"JSON lines"| R
    C <--> V["Provider"]
```

This keeps programs apart. It is no protection against a harmful package. A package runs with the rights of the owner's account, like Legion.

## The list

`tool.json` and `channel.json` can have the same field:

```json
{
  "id": "lantern",
  "dependencies": ["lantern-sdk==2.4.1"]
}
```

Each entry is a package name with one exact version. The packages that these bring along are chosen by `uv` when it makes the environment, so their versions can differ between two computers. Without the field, or with an empty list, the skill gets no environment.

First choice for a new skill is still a library that is installed with Legion. Each package is one more download, and one more thing that can fail for the owner.

## When Legion installs

| Moment | What happens |
| --- | --- |
| Legion is installed | Nothing |
| The owner chooses the channel under "Connect a channel", or adds the first account of the tool | Legion shows the packages and asks once. After the yes it makes the environment and goes on. After a no nothing is connected or added |
| The channel starts, or a script of the tool is called | Legion uses the environment that is there |
| `legion update` brings a skill with another list | A connected channel gets a new environment when the service starts again. A tool gets it at the next start of a window or a member. There is no second question |
| The last channel of this kind or the last account of the tool is removed | Legion removes the environment |

```mermaid
sequenceDiagram
    actor O as Owner
    participant L as legion
    participant U as uv
    participant K as Channel program
    O->>L: Connect a channel: Lantern
    L->>O: Lantern needs lantern-sdk 2.4.1. Download it?
    O->>L: yes
    L->>U: make the environment
    U-->>L: ready
    L->>K: start, then pair
    K->>L: ask for the token
```

An environment that is being made shows "Installing packages…". Other channels do not wait for it. If it fails, for example without internet, the page shows the reason in one line. While connecting, the owner can try again. A connected channel stays off and tries again after a pause. Letters to it wait.

## The environment

Environments are in `~/.legion/packages/<skill>/<fingerprint>/`. The fingerprint covers the list, Legion's version and the version of Python. Another list or another Legion therefore means another folder, and an environment is never changed in place. Legion makes it under a temporary name and renames it when it is complete, so a half-made one is not used. When two programs make the same one at once, the first complete one stays and both use it.

After the new environment has worked, Legion removes the older ones of this skill. One that is still in use stays until the next time.

| Skill | The environment has |
| --- | --- |
| Channel | Legion's package with its basic libraries, and the packages of the skill |
| Tool | pydantic, and the packages of the skill |

A channel needs Legion's package for [the interface of a channel part](post.md#add-a-channel-skill). `uv` looks for versions that fit both. They can differ from the versions in the service. If nothing fits, this channel cannot be connected and the owner sees why. The rest of Legion is not affected.

Uninstalling Legion with its data removes the folder.

## How a channel runs

The part of the skill stays the same Python class with the same calls: `pair`, `open`, `read`, `acknowledge`, `send` and `close`. Its author writes it in one way, with or without packages. For a channel with packages, a small runner from Legion loads the class in the own program and passes the calls on.

Legion's service starts one program for each such channel and holds its standard input and output. Each side writes one JSON object on one line.

```mermaid
sequenceDiagram
    participant S as Service
    participant R as Runner with the part
    participant V as Provider
    S->>R: start
    S->>R: {"id": 1, "call": "open", "secrets": …, "place": …, "folder": …}
    R->>V: connect
    R-->>S: {"id": 1, "result": null}
    S->>R: {"id": 2, "call": "read"}
    V->>R: "hi"
    R-->>S: {"id": 2, "result": {"message": …, "text": "hi", "files": []}}
    S->>R: {"id": 3, "call": "acknowledge", …}
    S->>R: {"id": 4, "call": "send", "entry": …}
    R->>V: "hello"
    R-->>S: {"id": 4, "result": {"status": "arrived", "message_ids": ["81"]}}
```

- **Several calls at once.** The number of a call is in its answer, so answers can come in any order. The rules for parallel sending and time limits are [those of every channel part](post.md#add-a-channel-skill).
- **Errors.** Instead of `result` an answer can have `error` with the kind of the error and, for a `ChannelError`, its text for the owner. Legion treats it as if the part had raised it in the service.
- **Pairing.** During `pair` the part can ask, show, make a code and wait. These four go from the runner to Legion as calls with their own numbers, and Legion answers them.
- **Files from Legion.** A letter names the paths of its files. The part gets open streams as before.
- **Files to Legion.** The message names its files without their content. When Legion wants one, it calls `download` with a path in the channel's private folder. The runner writes the file there, and Legion takes it into Post and removes it. Files of strangers and repeats are not downloaded.
- **Keys.** They go through the pipe. They are not on the command line, in the environment or in a file.
- **Other output.** What the part or a package prints goes to standard error, so it cannot disturb the lines. Legion does not save it, because it could hold a key.

**The end.** When the channel is removed or the service stops, Legion calls `close` and closes the pipe. The runner ends when its input closes, also when the service was killed. If the program is still there after a short time, Legion ends the program that it started. If the program ends by itself, the channel shows that it is not connected, and Legion starts it again with the same pauses as after a lost connection. An interrupted sending counts as "may have arrived", as today.

## How a tool runs

The scripts `member.py` and `overseer.py` already run as [their own programs](tool-roles.md#calling-a-script). For a tool with packages, Legion starts them with the Python of the skill's environment. Nothing else changes, also not the ten seconds. Making the environment does not count into them.

These scripts run on this computer, also for members in a container or on a worker. So containers and workers need no environment. `account.py` and `limits.py` still run [inside Legion](tool-roles.md#what-stays-inside-legion-for-now) and cannot use the packages.

When a letter arrives while the environment is missing, the window is not woken and the letter waits.
