# Programs and packages of a skill

This document says how the code of a channel runs, how it talks to Legion and how a skill for a channel or a tool brings its own Python packages.

**Built.** Post runs channels from skills as programs. A channel can declare Python packages. Legion asks before installing them during the first pairing and runs the channel in its own environment. It prepares changed package lists for connected channels as they start.

**Not built.** Package declarations, approval and private Python environments for tools.

## The idea

- Every channel from a skill runs as its own program. There is no second way.
- It uses the same letter, entry and result JSON as [an own program](post.md#calls-for-an-own-program). The pipe also carries pairing and connection calls.
- If a channel crashes, the service and the other channels go on.
- A channel skill can name Python packages in its manifest. Legion's own files name no package of a single tool or channel.
- Legion asks before making a missing package environment during a new channel pairing.
- A skill with packages gets its own Python environment. It holds only these packages, so their versions cannot clash with those of Legion or of another skill. Without packages there is no environment.

```mermaid
flowchart LR
    X["Own program, started by the owner"] <-->|"contract, by HTTP"| P["Post in Legion's service"]
    T["Channel without packages, on Legion's Python"] <-->|"contract, by pipe"| P
    C["Channel with packages, on its own environment"] <-->|"contract, by pipe"| P
```

The separation protects versions and keeps a crash away from the service. It does not protect from a harmful package. A package runs with the rights of the owner's account, as Legion does.

## The manifest

A channel uses the [channel manifest](post.md#a-channel-from-a-skill) with `program` and `options`:

```json
{
  "id": "lantern",
  "program": "channel",
  "options": "options.schema.json",
  "name": "Lantern",
  "description": "A lamp that you talk to",
  "capabilities": {"toLegion": ["text"], "fromLegion": ["text"], "modes": ["simple"]}
}
```

| Field | In | Means |
| --- | --- | --- |
| `program` | `channel.json` | A folder of the skill with a `__main__.py`. Legion runs it with `python -I -X utf8 <folder>` |
| `options` | `channel.json` | The generated schema beside the program. Its strings become the channel fields |
| `dependencies` | `channel.json` | An optional list of exact pins, each as `name==version` or `name[extra]==version`. An empty list uses Legion's Python. Invalid entries, links, paths and options make the manifest invalid |

The program imports nothing from Legion or from another skill. Without `dependencies` it runs with Legion's Python and can use the libraries that are installed there, such as `httpx`, `pydantic` and `truststore`. With `dependencies` it has only its own packages, so it also names `httpx` if it needs it.

The program inherits only `SYSTEMROOT`, `HTTPS_PROXY`, `ALL_PROXY` and `NO_PROXY` when set. Running the folder as a program gives `__main__.py` no package for relative imports. To use them, add the folder's parent to `sys.path` and import the folder as a package.

The version starts with a digit. `uv` checks the version and chooses the packages that each pin needs, so those extra versions can differ between computers.

## When Legion installs channel packages

| Moment | What happens |
| --- | --- |
| Legion is installed or updated | Nothing |
| The owner chooses a channel with packages under "Connect a channel" and its environment is missing | The owner can scroll through the list before deciding. The page says that `uv` also installs the packages these need. Yes makes the environment and continues pairing. No ends pairing |
| A connected channel starts or the owner changes its key, and the environment for the current list is missing | Legion makes it without a question. This also covers a skill that adds its first package |
| The service starts | It keeps ready environments that connected channels need. It removes unused environments and ones missing Python. If it cannot read saved channels, it removes nothing |

While an environment is made, the page shows "Installing packages…" and other channels go on. If it fails, for example without internet, the owner sees the reason in one line:

- **Connecting a channel:** nothing is connected. The owner can try again.
- **A connected channel:** it is off and tries again with the usual pauses. Its letters wait.

## The environment

The environment is a folder `<home>/.legion/packages/<skill>/<fingerprint>`. The fingerprint has 12 characters and covers the package list, Python and the install arguments. Reordering the list keeps the same environment. Legion makes it under a short temporary name beside its final folder and renames it when it is complete. If two programs make the same one, the first complete one stays and both use it. Cleanup moves an environment under a temporary name before deleting it. If a file in use prevents the move, the environment stays whole. Startup removes leftover temporary folders after a day.

Legion makes it with `uv venv --relocatable` and the Python that runs Legion. It looks for `uv` on the `PATH` and then in the folders that Legion's installer uses, because a program started at login can have a shorter `PATH`. Each uv command can take up to five minutes. Stopping the channel stops the install. Legion shows which step failed and discards raw uv diagnostics, which can contain package source credentials.

Legion runs `uv` from `<home>/.legion/packages/<skill>`. `uv` uses its own settings to choose the package source, including user and system `uv.toml` files.

To try the package list by hand, use the same Python version and uv settings as the service. From the skill's package folder, run `uv venv --python <legion-python> <test-env>` with a fresh test folder, then `uv pip install --python <test-env-python> -- 'example-package==1.0'`. Use the test environment's `Scripts/python.exe` on Windows or `bin/python` elsewhere. Put each pin from the manifest in its own quoted argument. Keep raw diagnostics private. On Windows, packages with very long file names can fail to install when long paths are disabled.

## The contract through the pipe

Each side writes one JSON object on one line, in UTF-8. A call has a numeric `id`, a `call` name and its `data`. The answer has the same `id` with `result` or `error`. Both sides can ask, and answers can come in any order. Each side counts its own calls.

If a program sends a call while 64 of its calls are still unanswered, Legion treats the connection as lost.

The JSON inside is the one of the contract. It has one description, in [Calls for an own program](post.md#calls-for-an-own-program). Leave out `sender` for the owner. An explicit `null` is information from an unknown sender.

| Call | From | Same as for an own program |
| --- | --- | --- |
| `channel` | Program | `GET /channel` |
| `letter` | Program | `POST /channel/letters`. `data` is what the form has as `metadata` |
| `emoji` | Program | `POST /channel/emojis` data with `writer` and `place`. Returns `null` |
| `entry` | Legion | `GET /channel/entries/{entry}`. Legion sends each ready entry by itself, so the program does not ask for a list. The answer is the JSON of `POST /channel/entries/{entry}/result` |

A channel from a skill needs a few things that an own program does not have:

| Call | From | Data | Answer |
| --- | --- | --- | --- |
| `pair` | Legion | `options` and `secrets` by name. When editing options, also `expected_account`, the currently paired account ID | For a new channel, `account`, `address`, `writer`, `person`, `place`, `code`. `writer` is the fixed ID of the person, `person` the name to show. With `expected_account`, check the values with the provider and return its actual `account` and optionally its `address` as soon as known, without calling `show`, `code` or `wait` |
| `code` | Program, while pairing | `instructions` | The six digits to wait for |
| `show`, `wait` | Program, while pairing | `text` | `null` |
| `open` | Legion | `options` and `secrets` by name, `folder`, `writer`, `place` | `null` when it is connected, within a minute |
| `problem` | Program | `code`, `detail` | `null`. The connection is lost, for example during a long wait for messages |

Legion makes and checks the code and asks "Is this you?" itself during [pairing](post.md#pairing).
When [editing options](post.md#changing-a-skill-channels-options), Legion compares the account IDs and keeps the existing writer and place.

```mermaid
sequenceDiagram
    participant S as Service
    participant C as Channel program
    participant V as Provider
    S->>C: {"id": 1, "call": "open", "data": {"options": …, "secrets": …, "folder": …, "writer": …, "place": …}}
    C->>V: connect
    C-->>S: {"id": 1, "result": null}
    V->>C: "hi"
    C->>S: {"id": 1, "call": "letter", "data": {"id": "m81", "manifest": {"text": "hi"}, …}}
    S-->>C: {"id": 1, "result": {"status": "accepted"}}
    S->>C: {"id": 2, "call": "entry", "data": {"id": "e43", "text": "hello", …}}
    C->>V: "hello"
    C-->>S: {"id": 2, "result": {"status": "arrived", "message_ids": ["82"]}}
```

### Letters to Legion

- `letter` also carries `writer` and `place`. Post compares them with the pairing, whatever the program thinks. A letter from somebody else is counted and dropped without an answer.
- The program gives the time of the provider unchanged. The rules of a channel from a skill apply to [clocks](post.md#when-a-topic-changes) and [orders](post.md#orders).
- The answer has a `status` of `accepted`, `changed`, `unread` or `dropped`, and sometimes a text in `answer` for the writer. The program sends that text once, then marks the message as read at the provider. It does so even if the text could not be sent.
- On the refusal `rate`, on a passing error or without any answer, the message stays unread. The program brings it again later with the same ID, and Post recognises a repeat. A letter that can never be accepted comes back as `dropped`, so the next one is not held up.
- For something that it cannot bring, such as an edit or a file that is too large, the program tells the paired person itself and marks it as read.

### Entries for the provider

- Legion sends one entry per topic at a time. Entries of different topics can run together.
- Legion checks the files of a message before it hands it over. If the program ends before it answered, a message "may have arrived". A command or an emoji is sent again.
- A command can therefore repeat. For `topic_add` the program saves the ID of the provider under Legion's topic ID before it answers, and uses it again.

### Files

Only the path goes through the pipe, so a file has no limit of size here either. Next to `data` the call has `paths`, an optional list of objects with `id` and absolute `path`. A path is not part of the letter, so the same file under another path is still the same letter.

- **To Legion:** the program saves each regular file under `downloads` in its private folder, then brings the letter with size and digest as in the contract. Legion takes a checked copy. After the answer the program deletes the file, and it empties the folder at `open`. For a moment a file needs its size twice.
- A path through a link or to a Windows alternate data stream is refused. Stopping waits for a file copy or outgoing file check that is already running.
- The program downloads only what the `writer` and `place` of `open` sent. A repeat may require another download.
- **From Legion:** the file can be read until the program answers the entry.

### Keys and errors

The secrets go through the pipe. They are not on the command line, in the environment or in a file.

An `error` and a `problem` have a `code` and a `detail`. With the code `key` the provider refuses the key, and the channel stops until the owner changes it. With `channel` the owner sees the detail on the page. Legion removes secrets from it. Any other code is a lost connection.

## The life of the program

- Pairing and each connection have their own program. A new attempt starts a new one, after the old one has ended.
- To stop it, Legion closes its input. The program stops its calls to the provider and exits. This also works when the service is killed, because the input closes then too. While the service runs, it ends a program that is still there after five seconds. A program that ignores its closed input can outlive a killed service. Legion does not search for it. There is no call to cancel one entry.
- A pending `entry` holds its topic while the program is connected. Other topics and channels can keep sending. Long deliveries and provider polling can run without a deadline.
- If the program ends by itself, the channel shows that it is not connected. Legion starts it again with the same pauses as after a lost connection: one second at first, then longer, up to a minute. They begin at one second again after a letter, a delivered entry or a connection that held for a minute.
- Standard output is only for the contract. The program must keep the messages of its packages away from it. Legion discards standard error, because it could hold a key.

Rules for the one who builds either side:

- A program reads its own standard input in a thread, including during provider calls. Python cannot attach the asynchronous loop to standard input on Windows. The service uses asyncio subprocess pipes to read the child on each supported system.
- Write each line whole and send it at once. Do not limit the length of a line, because a letter can have a very long text.
- On Windows the Python of an environment can start a second process. Legion starts its interpreter directly so the channel has one process.

## How a tool runs

The scripts `member.py` and `overseer.py` already run as [their own programs](tool-roles.md#calling-a-script). In the packages design, Legion starts them with the Python of the skill's environment. Nothing else changes. Making the environment does not count into the ten seconds of a script.

The planned `dependencies` field in `tool.json` uses the same pins as channels. Legion will ask when the first account is added and prepare a missing environment when a window or member starts. A failed install will stop account setup or launch and give the reason. The environment will also get pydantic. Waking a window will leave the letter waiting if the environment is missing. Startup cleanup will keep the environments of tools with accounts.

These scripts run on this computer, also for members in a container or on a worker, so nothing is installed there. `account.py` and `limits.py` run [inside Legion](tool-roles.md#what-stays-inside-legion-for-now) and cannot use the packages.
