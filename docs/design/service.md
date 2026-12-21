# Legion service

The Legion service is one small background program per user and Legion home. It has no AI. It is a host: it starts, stays alive, stops, and will give its subsystems one place to run. This version is the empty host, started by hand. No Legion command, session or installer uses it yet.

## Commands

| Command | Result |
| --- | --- |
| `python -m legion.host run` | Runs the host in this terminal until it is stopped. A second copy for the same home refuses with a plain message and exit code 1 |
| `python -m legion.host status` | Says whether it runs, since when, its version and process. Exit code 0 when it answers, 1 when it is not running, 2 when it runs without answering or its lock cannot be checked |
| `python -m legion.host stop` | Asks it to stop and waits for the lock to be released. Prints `skip: Legion service (already stopped)` when nothing runs. Exit code 2 if it cannot get an answer or confirm the stop in time |

## Lifetime

- The host holds one lock file for as long as it lives. The lock decides whether it runs. The system releases it after a crash, so a leftover state file does not block the next start. Starting waits up to one second for the lock so that a brief status or stop check can release it.
- After it is ready to answer, it writes `state.json` with its loopback address and port, key, process, start time and version. A clean stop removes the file. A new start clears a leftover before publishing its own state.
- Stop comes from the command, Ctrl+C or a termination signal. Every way ends the same: finish open requests within a time limit, remove the state file, release the lock.
- Lock, state file and log are in `<home>/.legion/service/`. The host creates this directory with private permissions. The log rotates at 64 KiB and keeps one previous file.

## The local door

- It listens on `127.0.0.1` only, on a port the system picks.
- Each start makes a new random key. Send it as an `Authorization: Bearer` header with each request. The key is in the private state file and stays out of output and logs.
- `GET /status` returns the start time, version and process. `POST /stop` asks for shutdown. Every request, including one for an unknown path, needs the key, a single `Host` header of `127.0.0.1:<port>` and no `Origin` header.
- The FastAPI app disables the OpenAPI and documentation endpoints. It explicitly disables FastAPI tracing, metrics, OpenTelemetry logs and automatic telemetry configuration.

## Code

`host/` is an entry point beside `cli/`, `mcp/` and `hook/`. The entry module uses `ps-dependency-injection` to wire the home paths, clock, key source, log, state store, lock, door, server runner and host. The host receives its dependencies through its constructor and owns their lifetime. The entry module handles the environment, signals, printing and exit. The optional `host` extra declares FastAPI and Uvicorn.
