# Legion service

The Legion service is one small background program per user and Legion home. It has no AI. It is a host: it starts, stays alive, stops, and will give its subsystems one place to run. This version is the empty host, started by hand. No Legion command, session or installer uses it yet.

## Commands

| Command | Result |
| --- | --- |
| `python -m legion.host run` | Runs the host in this terminal until it is stopped. A second copy for the same home refuses with a plain message and exit code 1 |
| `python -m legion.host status` | Says whether it runs, since when, its version and process. Exit code 0 when it answers, 1 when it is not running, 2 when it runs but does not answer |
| `python -m legion.host stop` | Asks it to stop and waits until it has. Prints `skip: Legion service (already stopped)` when nothing runs |

## Lifetime

- The host holds one lock file for as long as it lives. The lock decides whether it runs. The system releases it after a crash, so a leftover state file does not block the next start.
- After it is ready to answer, it writes a state file with its address, key, process, start time and version. A clean stop removes the file. A new start replaces a leftover one.
- Stop comes from the command, Ctrl+C or a termination signal. Every way ends the same: finish open requests within a time limit, remove the state file, release the lock.
- Lock, state file and log are in `<home>/.legion/service/`. The log has a size limit.

## The local door

- It listens on `127.0.0.1` only, on a port the system picks.
- Each start makes a new random key. Every request must carry it. The key is in the state file, readable by the owner only, and is not printed or logged.
- A request with an `Origin` header or an unexpected `Host` header is refused, so a web page cannot reach it.

## Code

`host/` is an entry point beside `cli/`, `mcp/` and `hook/`. It creates the real dependencies in one place and passes them in: home, clock, key source, log. The host logic receives them and does not read the environment, the current folder or global state. Only the entry module prints and ends the process.
