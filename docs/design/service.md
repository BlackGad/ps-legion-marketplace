# Legion service

The Legion service is a small background program per user and Legion home. It hosts local subsystems and can run in a terminal or start at login. The owner installer supplies the service. Worker and container installations omit it.

## Commands

| Command | Result |
| --- | --- |
| `python -m legion.host run` | Runs the host in this terminal until it is stopped. A second copy for the same home refuses with a plain message and exit code 1 |
| `legion service status` | Reports the running host, start time, version, process and Post availability. Exit code 0 when it answers, 1 when it is stopped, 2 when status cannot be confirmed |
| `legion service register` | Configures start at login and starts the service. Exit code 11 when login start is unavailable and 2 for other registration failures |
| `legion service stop` | Asks it to stop, cancels any pending login restart and confirms shutdown. If the host was already down, it prints `skip: Legion service (already stopped, any pending restart is cancelled)` with a login entry or `skip: Legion service (already stopped)` without one. Exit code 2 if it cannot confirm the stop |
| `legion service unregister` | Stops the host and removes its login entry. If the entry was already absent, it prints `Legion service stopped (login entry already removed)` after stopping the host or `skip: Legion service login entry (already removed)` if it was already down. If removal fails after the host stopped, it prints `Legion service stopped but could not be removed from login start` and exits 2 |

If the lock is held and the state file is missing, status asks you to try again and exits 2. Stop also asks you to try again if it cannot stop a host that is still starting. Both exit 2 on Ctrl+C.

## Lifetime

- The host holds one lock file for as long as it lives. The lock decides whether it runs. The system releases it after a crash, so a leftover state file does not block the next start. Starting waits up to one second for the lock so that a brief status or stop check can release it.
- After it is ready to answer, it writes `state.json` with its loopback address and port, key, process, start time and version. It also writes `address.json` with the loopback address and port for own programs. A clean stop removes both files when the address file is free. If a reader holds it open on Windows, startup and shutdown continue. The service publishes its current address when the reader releases the file. A program rereads the address when it cannot connect.
- The host opens [Post](post.md) under the lock before publishing readiness. A Post storage fault leaves status and shutdown available. Status shows `Post: available` or `Post: unavailable` while the host answers.
- Ctrl+C, SIGTERM, Ctrl+Break on Windows and SIGHUP on POSIX all start the same shutdown. The host closes program event streams. Uvicorn gives open requests three seconds to finish. The host waits for running dashboard reads and Post disk work, then closes storage before removing the state file and releasing the lock.
- Lock, state file and log are in `<home>/.legion/service/`. On POSIX the state file is private to the user. The host refuses a service directory owned by another user or writable by the group or others. On Windows the directory inherits the access rules of the Legion home, which is private when it is inside the user profile.
- The log rotates at 64 KiB and keeps one previous file. Log write failures leave the run result unchanged.

## Start at login

- `legion service register` enables start at login and starts the service when it is stopped. With a running host and a current entry, it prints `skip:`. With an outdated entry, it stops the host before replacing the entry and starting the host again. If there is no entry and the host is running, stop the hand-started copy first.
- With a current or outdated login entry, `stop` and `unregister` use the login manager alone and exit 2 if the lock is still held afterward. `stop` keeps the entry and cancels a pending restart even when the lock is free. The next login or `register` starts the host again. If you run the host by hand while an entry is retained, stop it in its terminal.
- With no login entry, both commands use authenticated local HTTP to stop a running host. If the login manager is unavailable, `stop` still works for a terminal host and `unregister` exits 2 because removal cannot be confirmed.
- The entry belongs to one Legion home and uses the Python environment that registered it. Keep that environment available for login start. The entry contains the command and its arguments. The service key stays in the running host's state file.
- `status` keeps its running-status exit code and adds `Start at login: enabled`, `disabled`, `outdated` or `unavailable`. A disabled or changed definition that can be repaired with `register` is reported as outdated where the login manager detects it.
- When the host is down and start at login is enabled, `status` says the host may have been stopped or may have given up after repeated crashes, and shows the `register` command to start it again.
- `ps-service` manages login entries and restarts after a crash without administrator rights. Its Windows supervisor sends Ctrl+Break and gives the host up to 20 seconds to exit. launchd gives the host up to 20 seconds after SIGTERM, and systemd uses its stop timeout. On Windows, the home and Python paths cannot contain `%` or `$(`, and the Python environment needs `pythonw.exe`. On macOS, login start requires a desktop login session. On Linux, start at login requires a systemd user session and systemd 242 or later. The service ends after the last login session unless lingering is enabled for the user.

## Update

Install and update show service work in the approval plan and in dry runs. A marketplace update includes any registration needed by the resulting plugin version in the same approval. A running or starting service with a current login entry needs no repair. The installer checks the lock and the login entry through the installed host's private `check` command. A Mac without a desktop login reports login start as unavailable. Legion prints `skip: Legion service login start is unavailable` and leaves registration out of the plan when it knows before applying it.

1. Before replacing the uv tool environment, Legion asks the old environment to stop the service and waits for confirmation. If a management command gives no answer, Legion probes the installed Python for the host package and its service libraries. A tool missing any of these has no service to stop or remove from login. If a service stop fails, Legion leaves the environment in place. After a confirmed stop, Legion checks the letter store against the selected plugin copy. If the check stops replacement, Legion keeps the old environment and restarts its service when registration is available.
2. Legion installs the tool and its locked MCP and service dependencies. An owner tool missing the host package or its service libraries is replaced even at the same version. When the plan already found login start unavailable, that decision carries through replacement. Otherwise, when registration is needed, Legion runs one `register` command after uv returns, including after a failed replacement. The command exits 11 when login start is unavailable. When only registration is needed, Legion runs it directly and leaves open sessions alone. Updates advise relaunching after a plugin or command replacement.
3. When the running Windows command replaces itself, the detached helper applies the same registration decision after uv and before it reports success in the handover log. If `register` exits 11, the helper prints the skip there. A registration failure prints a retry command with `--home` for a custom home and allows the install or update to succeed.

If you unregister the service, the next install or update registers it again. For an installation with the service, uninstall confirms that it is stopped and removed from login before removing the tool. If the service folder exists and uv is missing, restore uv on PATH before retrying uninstall or purge.

## The local door

- It listens on `127.0.0.1` only, on a port the system picks.
- Each start makes a new random service key. The state file holds the key, which stays out of output and logs. Send the key in the `Authorization: Bearer` header for service calls.
- `GET /status` returns the start time, version, process, `post_available` flag and [channel connection states](post.md#owner-channel-calls). `channels` is null if the service cannot read them within half a second. If Post failed to start, `post_error` gives the reason. The command runner uses `POST /stop` for terminal shutdown. Every request needs a single `Host` header of `127.0.0.1:<port>` and no `Origin` header. [Program calls](post.md#calls-for-an-own-program) use a program key. The service key is the default for paths outside `/channel`, including unknown paths. [Internal Post operations](post.md#internal-http-operations) also require the call ID of a verified local Guardian session.
- When the Post store cannot open, status and stop stay available. Post and program routes return 503 before checking a Guardian session or program key.
- [The browser dashboard](dashboard.md#in-a-browser) uses four GET routes with the same Host and Origin checks. `/dashboard/code` requires the service key and issues a one-use code good for 30 seconds. `/dashboard/key` exchanges the code for the view key. `/dashboard` serves the shell without a key. `/dashboard/view` accepts only the view key and reads the dashboard in a separate worker. Both the codes and the view key live in memory. All four responses use `Cache-Control: no-store`.
- The FastAPI app disables the OpenAPI and documentation endpoints. It explicitly disables FastAPI tracing, metrics, OpenTelemetry logs and automatic telemetry configuration.

## Code

`host/` is an entry point beside `cli/`, `mcp/` and `hook/`. The login entry runs `python -m legion.host run`. The installer uses the module entry for service management in the installed environment. Both the module and `legion service` use the command runner in `_container.py`. `_commands.py` coordinates the host and the `ps-service` login entry. `_result.py` holds the shared command result and stop outcomes. `_host.py` manages the running process and its rotating log, `_service_folder.py` owns the state file and lock, and `_host_client.py` reads the state to reach the local HTTP service. `_server.py` runs Uvicorn with lifespan enabled and handles signals through the interface in `_runner.py`. `_door.py` assembles the HTTP app and `_local_guard.py` checks its requests. `_post_door.py` owns the store, workers and Guardian routes. `_program_door.py` serves own programs and `_program_owner.py` serves the owner's channel controls. `_skill_channels.py` handles owner pairing and starts and stops channel programs with the service. `_post_form.py` streams multipart attachments to Post, `_post_submission.py` defines their metadata and `_post_file.py` serves files with byte ranges. The installer and host share the command and exit code definitions in `core/_service_contract.py`. The `host` extra declares FastAPI, Uvicorn, `python-multipart` and `ps-service`.
