# Legion service

The Legion service is one small background program per user and Legion home. It has no AI. It is a host: it starts, stays alive, stops, and will give its subsystems one place to run. This version is the empty host, started by hand. No Legion command, session or installer uses it yet.

## Commands

| Command | Result |
| --- | --- |
| `python -m legion.host run` | Runs the host in this terminal until it is stopped. A second copy for the same home refuses with a plain message and exit code 1 |
| `python -m legion.host status` | Says whether it runs, since when, its version and process. Exit code 0 when it answers, 1 when it is stopped, 2 when status cannot be confirmed |
| `python -m legion.host stop` | Asks it to stop and waits for the lock to be released. Prints `skip: Legion service (already stopped)` when nothing runs. Exit code 2 if it cannot get an answer or confirm the stop in time |

While the lock is held and the state file is missing, both commands ask you to try again and exit 2. Both also exit 2 on Ctrl+C.

## Lifetime

- The host holds one lock file for as long as it lives. The lock decides whether it runs. The system releases it after a crash, so a leftover state file does not block the next start. Starting waits up to one second for the lock so that a brief status or stop check can release it.
- After it is ready to answer, it writes `state.json` with its loopback address and port, key, process, start time and version. A clean stop removes the file. A new start clears a leftover before publishing its own state.
- The stop command, Ctrl+C, SIGTERM, Ctrl+Break on Windows and SIGHUP on POSIX all finish open requests within a time limit, remove the state file and release the lock.
- Lock, state file and log are in `<home>/.legion/service/`. On POSIX the state file is private to the user. The host refuses a service directory owned by another user or writable by the group or others. On Windows the directory inherits the access rules of the Legion home, which is private when it is inside the user profile.
- The log rotates at 64 KiB and keeps one previous file. Log write failures leave the run result unchanged.

## Start at login

Not built.

- `python -m legion.host register` adds the host to the user's own login start and starts it. `unregister` stops it and removes the entry. Both are safe to repeat and need no administrator rights.
- Windows uses a Task Scheduler task, macOS a LaunchAgent, Linux a systemd user unit. Without a systemd user session on Linux, `register` says so and changes nothing.
- The host runs without a window and without a time limit, on battery too, and ends with the login session.
- After a crash the system starts it again. Several fast crashes in a row end the attempts. A stop on request stays stopped until the next login.
- The entry belongs to one Legion home. Another home has its own entry, so they do not disturb each other.
- `status` also says whether the host starts at login.

## The local door

- It listens on `127.0.0.1` only, on a port the system picks.
- Each start makes a new random key. Send it as an `Authorization: Bearer` header with each request to reach the host that published the state. The state file holds the key, which stays out of output and logs.
- `GET /status` returns the start time, version and process. `POST /stop` asks for shutdown. Every request, including one for an unknown path, needs the key, a single `Host` header of `127.0.0.1:<port>` and no `Origin` header.
- The FastAPI app disables the OpenAPI and documentation endpoints. It explicitly disables FastAPI tracing, metrics, OpenTelemetry logs and automatic telemetry configuration.

## Code

`host/` is an entry point beside `cli/`, `mcp/` and `hook/`. The entry module uses `ps-dependency-injection` to wire the home paths, clock, key source, log, state store, lock, server runner and host. The host receives its dependencies through its constructor and owns their lifetime. The runner creates the FastAPI app directly. The entry module handles the environment, signals, printing and exit. The optional `host` extra declares FastAPI and Uvicorn.
