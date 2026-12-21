# Legion service

The Legion service is one small background program per user and Legion home. It has no AI. It is a host: it starts, stays alive, stops, and will give its subsystems one place to run. The host can run by hand or at login. No Legion command, session or installer uses it yet.

## Commands

| Command | Result |
| --- | --- |
| `python -m legion.host run` | Runs the host in this terminal until it is stopped. A second copy for the same home refuses with a plain message and exit code 1 |
| `python -m legion.host status` | Says whether it runs, since when, its version and process. Exit code 0 when it answers, 1 when it is stopped, 2 when status cannot be confirmed |
| `python -m legion.host stop` | Asks it to stop, cancels any pending login restart and confirms shutdown. If the host was already down, it prints `skip: Legion service (already stopped, any pending restart is cancelled)` with a login entry or `skip: Legion service (already stopped)` without one. Exit code 2 if it cannot confirm the stop |
| `python -m legion.host unregister` | Stops the host and removes its login entry. If the entry was already absent, it prints `Legion service stopped (login entry already removed)` after stopping the host or `skip: Legion service login entry (already removed)` if it was already down. If removal fails after the host stopped, it prints `Legion service stopped but could not be removed from login start` and exits 2 |

If the lock is held and the state file is missing, status asks you to try again and exits 2. Stop also asks you to try again if it cannot stop a host that is still starting. Both exit 2 on Ctrl+C.

## Lifetime

- The host holds one lock file for as long as it lives. The lock decides whether it runs. The system releases it after a crash, so a leftover state file does not block the next start. Starting waits up to one second for the lock so that a brief status or stop check can release it.
- After it is ready to answer, it writes `state.json` with its loopback address and port, key, process, start time and version. A clean stop removes the file. A new start clears a leftover before publishing its own state.
- The stop command, Ctrl+C, SIGTERM, Ctrl+Break on Windows and SIGHUP on POSIX all finish open requests within a time limit, remove the state file and release the lock.
- Lock, state file and log are in `<home>/.legion/service/`. On POSIX the state file is private to the user. The host refuses a service directory owned by another user or writable by the group or others. On Windows the directory inherits the access rules of the Legion home, which is private when it is inside the user profile.
- The log rotates at 64 KiB and keeps one previous file. Log write failures leave the run result unchanged.

## Start at login

- `python -m legion.host register` enables start at login and starts the service when it is stopped. With a running host and a current entry, it prints `skip:`. With an outdated entry, it stops the host before replacing the entry and starting the host again. If there is no entry and the host is running, stop the hand-started copy first.
- `stop` and `unregister` ask the host to finish open requests before stopping it through the login manager. Both confirm that the host released the lock. `stop` keeps the entry and cancels a pending restart after a crash. The next login or `register` starts the host again.
- The entry belongs to one Legion home and uses the Python environment that registered it. Keep that environment available for login start. The entry contains the command and its arguments. The service key stays in the running host's state file.
- `status` keeps its running-status exit code and adds `Start at login: enabled`, `disabled`, `outdated` or `unavailable`. A disabled or changed definition that can be repaired with `register` is reported as outdated where the login manager detects it.
- When the host is down and start at login is enabled, `status` says the host may have been stopped or may have given up after repeated crashes, and shows the `register` command to start it again.
- `ps-service` manages login entries and restarts after a crash without administrator rights. On Windows, the home and Python paths cannot contain `%` or `$(`, and the Python environment needs `pythonw.exe`. On macOS, register from a desktop login session. On Linux, start at login requires a systemd user session and systemd 242 or later. The service ends after the last login session unless lingering is enabled for the user.

## Update

1. Run `python -m legion.host stop` and wait for success.
2. Replace the service's Python environment.
3. Run `python -m legion.host register` to start the service. If replacement fails, still run `register` to start what is there.

## The local door

- It listens on `127.0.0.1` only, on a port the system picks.
- Each start makes a new random key. Send it as an `Authorization: Bearer` header with each request to reach the host that published the state. The state file holds the key, which stays out of output and logs.
- `GET /status` returns the start time, version and process. `POST /stop` asks for shutdown. Every request, including one for an unknown path, needs the key, a single `Host` header of `127.0.0.1:<port>` and no `Origin` header.
- The FastAPI app disables the OpenAPI and documentation endpoints. It explicitly disables FastAPI tracing, metrics, OpenTelemetry logs and automatic telemetry configuration.

## Code

`host/` is an entry point beside `cli/`, `mcp/` and `hook/`. `__main__.py` uses `ps-dependency-injection` to wire the host and its dependencies, then selects the home, runs the command and reports its result. `_host.py` owns the running process's state and lock. `_commands.py` coordinates the host and the `ps-service` login entry. `_server.py` runs Uvicorn and handles signals, and `_log.py` writes the rotating log. The optional `host` extra declares FastAPI, Uvicorn and `ps-service`.
