# Legion service

The Legion service is one small background program per user and Legion home. It has no AI. It is a host: it starts, stays alive, stops, and will give its subsystems one place to run. The host can run by hand or at login. No Legion command, session or installer uses it yet.

## Commands

| Command | Result |
| --- | --- |
| `python -m legion.host run` | Runs the host in this terminal until it is stopped. A second copy for the same home refuses with a plain message and exit code 1 |
| `python -m legion.host status` | Says whether it runs, since when, its version and process. Exit code 0 when it answers, 1 when it is stopped, 2 when status cannot be confirmed |
| `python -m legion.host stop` | Asks it to stop, cancels any pending login restart and confirms shutdown. Prints `skip: Legion service (already stopped)` if the host was already down. Exit code 2 if it cannot confirm the stop in time |

While the lock is held and the state file is missing, both commands ask you to try again and exit 2. Both also exit 2 on Ctrl+C.

## Lifetime

- The host holds one lock file for as long as it lives. The lock decides whether it runs. The system releases it after a crash, so a leftover state file does not block the next start. Starting waits up to one second for the lock so that a brief status or stop check can release it.
- After it is ready to answer, it writes `state.json` with its loopback address and port, key, process, start time and version. A clean stop removes the file. A new start clears a leftover before publishing its own state.
- The stop command, Ctrl+C, SIGTERM, Ctrl+Break on Windows and SIGHUP on POSIX all finish open requests within a time limit, remove the state file and release the lock.
- Lock, state file and log are in `<home>/.legion/service/`. On POSIX the state file is private to the user. The host refuses a service directory owned by another user or writable by the group or others. On Windows the directory inherits the access rules of the Legion home, which is private when it is inside the user profile.
- The log rotates at 64 KiB and keeps one previous file. Log write failures leave the run result unchanged.

## Start at login

- `python -m legion.host register` enables the user's login entry, replaces a definition that differs from the current one and starts the service if it is stopped. It prints `skip:` when the entry is current and the service is running. Stop any manually started copy for that home before registering. `unregister` stops the service and removes the entry. Both are safe to repeat and need no administrator rights.
- Windows uses an interactive Task Scheduler task for the current user. It runs on battery and has no execution time limit. A windowless Python parent waits for the host to exit. It retries abnormal exits after two seconds and gives up after five runs shorter than a minute in a row. Task Scheduler also retries failures to launch the parent. Use `stop` or `unregister` to end the service on Windows. Task Scheduler's End action can leave the host running. Registration refuses a home or Python path containing `%` or `$(` because Task Scheduler expands those characters. Changes made by hand in the Task Scheduler window keep the task current as long as its description still carries the mark for Legion's current definition.
- macOS uses a LaunchAgent in the user's GUI session. launchd restarts after an unsuccessful exit and spaces launches at least ten seconds apart. It keeps trying after repeated failures.
- Linux uses a systemd user unit. It restarts after failure with a two-second delay and allows five starts per minute. Legion leaves linger settings alone. With linger disabled, the unit ends after the last login session. Without a systemd user session, `register` says so and changes nothing.
- `stop` leaves the login entry in place and ends any pending restart, even when the host has already crashed. It ends the Windows task and waits for the Python processes it launched, stops the systemd unit, or unloads the launchd job while keeping its LaunchAgent file. The next login or `register` starts the service again.
- The entry belongs to one Legion home and uses the Python environment that registered it. Another home has its own entry. The entry contains paths and arguments only, without a service key.
- `status` adds a login line and keeps its running-status exit code. The line says `broken` if the enabled entry points to a missing program. On Linux it says `unavailable` when the systemd user manager cannot be reached.

## Update

1. Run `python -m legion.host stop` and wait for success.
2. Replace the service's Python environment.
3. Run `python -m legion.host register` to start the service. If replacement fails, still run `register` to start what is there.

**Installer integration**

Not built.

## The local door

- It listens on `127.0.0.1` only, on a port the system picks.
- Each start makes a new random key. Send it as an `Authorization: Bearer` header with each request to reach the host that published the state. The state file holds the key, which stays out of output and logs.
- `GET /status` returns the start time, version and process. `POST /stop` asks for shutdown. Every request, including one for an unknown path, needs the key, a single `Host` header of `127.0.0.1:<port>` and no `Origin` header.
- The FastAPI app disables the OpenAPI and documentation endpoints. It explicitly disables FastAPI tracing, metrics, OpenTelemetry logs and automatic telemetry configuration.

## Code

`host/` is an entry point beside `cli/`, `mcp/` and `hook/`. The entry module uses `ps-dependency-injection` to wire the home paths, clock, key source, log, state store, lock, server runner and host. The host receives its dependencies through its constructor and owns their lifetime. The runner creates the FastAPI app directly. The entry module handles the environment, signals, printing and exit. The optional `host` extra declares FastAPI and Uvicorn.
