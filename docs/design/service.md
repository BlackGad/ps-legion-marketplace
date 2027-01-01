# Legion service

The Legion service is a small background program per user and Legion home. It hosts local subsystems and can run in a terminal or start at login. The owner installer supplies the service. Worker and container installations omit it.

## Commands

| Command | Result |
| --- | --- |
| `python -m legion.host run` | Runs the host in this terminal until it is stopped. A second copy for the same home refuses with a plain message and exit code 1. A taken or blocked port reports the error in the terminal and service log, then exits 0 so login managers leave the service stopped |
| `legion swagger`, `legion redoc` | Opens [the API page](#the-api-pages) in the browser, after starting a stopped service the way `register` does |
| `legion service status` | Reports the running host, start time, version, process and Post availability, or the saved port error when it is stopped. Exit code 0 when it answers, 1 when it is stopped, 2 when status cannot be confirmed |
| `legion service register` | Configures start at login and starts the service. Exit code 11 when login start is unavailable and 2 for registration failures |
| `legion service stop` | Asks it to stop, cancels any pending login restart and confirms shutdown. If the host was already down, it prints `skip: Legion service (already stopped, any pending restart is cancelled)` with a login entry or `skip: Legion service (already stopped)` without one. Exit code 2 if it cannot confirm the stop |
| `legion service unregister` | Stops the host and removes its login entry. If the entry was already absent, it prints `Legion service stopped (login entry already removed)` after stopping the host or `skip: Legion service login entry (already removed)` if it was already down. If removal fails after the host stopped, it prints `Legion service stopped but could not be removed from login start` and exits 2 |

If the lock is held and the state file is missing, status asks you to try again and exits 2. Stop also asks you to try again if it cannot stop a host that is still starting. Both exit 2 on Ctrl+C.

## Lifetime

- The host holds one lock file for as long as it lives. The lock decides whether it runs. The system releases it after a crash, so a leftover state file does not block the next start. Starting waits up to one second for the lock so that a brief status or stop check can release it.
- Each start reads `service_port` from the owner's settings. With no readable choice, the system picks the port. For a chosen port, the service makes one short loopback connection before binding to detect programs listening on all addresses. If the port answers or the bind or listen fails, the service exits cleanly without starting, so the login manager leaves it stopped. Status checks the saved port under the service lock so its probe cannot compete with startup. The listener allows address reuse on POSIX for immediate restart and uses exclusive binding on Windows.
- After it is ready to answer, it writes `state.json` with its loopback address and port, key, process, start time and version. It also writes `address.json` with the loopback address and port for own programs. A clean stop removes both files when the address file is free. If a reader holds it open on Windows, startup and shutdown continue. The service publishes its current address when the reader releases the file. A program rereads the address when it cannot connect.
- The host opens [Post](post.md) under the lock before publishing readiness. A Post storage fault leaves status and shutdown available. Status shows `Post: available` or `Post: unavailable` while the host answers.
- Ctrl+C, SIGTERM, Ctrl+Break on Windows and SIGHUP on POSIX all start the same shutdown. The host closes program event streams. Uvicorn gives open requests three seconds to finish. The host waits for running dashboard reads and Post disk work, then closes storage before removing the state file and releasing the lock.
- Lock, state file and log are in `<home>/.legion/service/`. On POSIX the state file is private to the user. The host refuses a service directory owned by another user or writable by the group or others. On Windows the directory inherits the access rules of the Legion home, which is private when it is inside the user profile.
- The log rotates at 64 KiB and keeps one previous file. Log write failures leave the run result unchanged.

## Start at login

- `legion service register` enables start at login and starts the service when it is stopped. With an outdated entry it stops the host before replacing the entry. The installed command can also restart a host answering with an older Legion version. That restart needs a working login manager. Status gives manual steps when the login manager is unavailable.
- Saving a port in Options uses the login stop and start. It reports the port after the new service answers, or shows the same port error as Status if the service is stopped and the port cannot be opened. Registration keeps the login entry when the port is taken and reports the port error with exit code 2. Without a login entry, Options saves the choice and shows the manual restart hint. Install and update show the usual login registration warning if registration fails. The installed version stays in place.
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
3. When the running Windows command replaces itself, the detached helper applies the same registration decision after uv and before it reports success in the handover log. If `register` exits 11, the helper prints the skip there. A registration failure prints a retry command with `--home` for a custom home and allows the install or update to succeed. The helper checks the launcher before keeping the replacement. After a failed replacement, it attempts to restart the service when the restored command works and rollback succeeded. It also registers the service when the new launcher works and its source receipt could not be recorded. The log ends with the replacement result, and Status shows the failure line with Repair for a failed replacement.

If you unregister the service, the next install or update registers it again. For an installation with the service, uninstall confirms that it is stopped and removed from login before removing the tool. If the service folder exists and uv is missing, restore uv on PATH before retrying uninstall or purge.

## The local door

- It listens on `127.0.0.1` only. The owner can choose a port from 1024 to 65535 under Options → Service → Port. Options refuses ports browsers block for HTTP. Automatic lets the system pick the port. [HTTP port blocking](https://fetch.spec.whatwg.org/#port-blocking)
- Each start makes a new random service key. The state file holds the key, which stays out of output and logs. Send the key in the `Authorization: Bearer` header for service calls.
- `GET /status` returns the start time, version, process, `post_available` flag and [channel connection states](post.md#owner-channel-calls). `channels` is null if the service cannot read them within half a second. If Post failed to start, `post_error` gives the reason. The command runner uses `POST /stop` for terminal shutdown. A local request needs a single `Host` header of `127.0.0.1:<port>` and no `Origin` header, with two exceptions: the dashboard's POST calls (`key`, `diagram`, `pin` and `answer` under `/dashboard`) require the service's own origin, and `/channel` calls may carry exactly that origin, as the Swagger page sends it. [Program calls](post.md#calls-for-an-own-program) use a program key. The service key is the default for paths outside `/channel`, including unknown paths. [Internal Post operations](post.md#internal-http-operations) also require the call ID of a verified local Guardian session.
- When the Post store cannot open, status and stop stay available. Post and program routes return 503 before checking a Guardian session or program key.
- [The browser dashboard](dashboard.md#in-a-browser) uses the `/dashboard` routes with the same Host and Origin checks. `POST /dashboard/code` requires the service key and issues a one-use code good for 30 seconds. `POST /dashboard/key` exchanges the code for the view key. `GET /dashboard` serves the shell without a key. Reads are GET. Calls that make or use up something, or change something, are POST and take a JSON body. `view`, `limits`, `file` and `diagram` accept the view key. Each read runs in its own worker. The file route reads one listed file from a sealed project or a Guardian with a profile. `/dashboard/diagram` issues a box address for the Mermaid renderer. `/dashboard/box` reads HTML from memory with a one-use address good for 30 seconds. The terminal uses service authentication on GET `/limits` for the same reading as `/dashboard/limits`. Both limits routes answer 202 until the check finishes, then share the answer from memory for five minutes. The service keeps the codes and the view key in memory. The browser tab keeps a copy of the view key in its `sessionStorage`. The responses use `Cache-Control: no-store`.
- On the service address the dashboard writes require its own origin and the view key. `POST /dashboard/pin` uses the file worker shared with opening a file. `POST /dashboard/answer` uses Post's workers to reread one handoff and send the answer.
- The FastAPI app disables the OpenAPI and documentation endpoints. It explicitly disables FastAPI tracing, metrics, OpenTelemetry logs and automatic telemetry configuration.

## The description

The `/dashboard` and `/channel` addresses are described: `app.openapi()` is the one home of their fields, answers and errors, and `/openapi.json` publishes it to this computer while [a page](#the-api-pages) is on. [`_api.py`](../../plugins/legion/src/legion/host/_api.py) holds its words. Every other route is left out with `include_in_schema=False`, and a test fails when a route is neither shown nor hidden, or a shown field, answer or error lacks a text or an example. Errors on the described addresses have one form, `{"code", "detail"}`, the form Post uses. Two answers keep their own: a used box ticket is a short HTML page, and an unservable file range is an empty 416. Legion's own routes refuse a wrong key or origin with an empty 403.

Requests with another `Host` can reach the routes below. They need a single `Host`. GET requests need no `Origin`. Tunnels and proxies preserve the browser's `Host`. Legion ignores forwarding headers.

| Path | What it needs |
| --- | --- |
| `/dashboard` | Nothing to read the shell |
| `/dashboard/view`, `/dashboard/limits`, `/dashboard/file` | One valid dashboard bearer token |
| `POST /dashboard/diagram` | One valid dashboard bearer token and one `Origin` equal to `http://` or `https://` plus `Host` |
| `/dashboard/box` | One valid ticket with the issuing token still valid |
| `POST /dashboard/answer` | A valid bearer token with `read and answer`, and one `Origin` equal to `http://` or `https://` plus `Host` |

Both token rights give the same read access. The first authorized read connects the token, including a busy 202. The service checks reads again at response time. For an answer it checks the token again after reading the body, just before sending to Post. A read-only token gets 403. Missing, malformed or rejected tokens get 401. A store failure while checking a well-formed token gives 503 with `Legion-Token-Store: unavailable`. A box that cannot be authorized gives the same 403 page as a used address. On the service's own address a dashboard token opens the same addresses with the same rights and the same `Origin` rule, so Swagger can use it. The view key keeps working there. A box ticket that a token got there opens there, while a ticket issued for another address does not. Every other route stays closed to tokens.

## The API pages

`/swagger` tries the API, `/redoc` shows it as one page and both read `/openapi.json`. [`_docs_door.py`](../../plugins/legion/src/legion/host/_docs_door.py) serves them with their libraries. They hold no owner data and need no key, but only GET with the service's own `Host` and no `Origin` is let in. The settings `swagger` and `redoc` are read at each request. A page that is off, or settings that cannot be read, answer like an unknown address; `/openapi.json` is gone when both are off.

Swagger UI 5.36.0 (Apache-2.0) and ReDoc 2.5.4 (MIT) ship unchanged beside `mermaid.min.js`, with their licences and notices. Nothing loads from the internet. Swagger keeps no key after a reload. It has no Try it out for `/channel/events`, which never ends, or `/dashboard/box`, whose ticket works once.

Both pages start from `default-src 'none'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`, run scripts only by nonce and send `Referrer-Policy: same-origin`, because `no-referrer` would turn the `Origin` of a POST into `null`. Loosenings:

| Page | Loosening | Why |
| --- | --- | --- |
| Both | `img-src data:` | The empty tab icon and the libraries' own small pictures |
| Swagger | `style-src 'self'` | Its stylesheet is a file of the service |
| Swagger | `img-src blob:`, `media-src blob:` | Showing a picture, sound or video that Try it out fetched |
| ReDoc | `style-src 'unsafe-inline'` | It writes styles while it runs and offers no way to give them a nonce |
| ReDoc | `worker-src blob:` | Its search runs in a worker made from its own text |

Two small adjustments sit in our page scripts, so that the libraries stay unchanged. ReDoc always adds its maker's logo from `cdn.redoc.ly`, so the page drops that address before the browser asks for it. Swagger sends the JSON part of a letter with a file name, which `/channel/letters` refuses, so the page sends that part as text.

## Dashboard token store

The dashboard token store uses a private `dashboard.sqlite` in the service folder. Each named token has the `read` or `read and answer` right. Creating or changing one returns its `lg-` text once and saves only its SHA-256 fingerprint. The store records when the token was made and its last successful use, rounded down to the minute.

A token waits for its first use for 600 seconds. It then expires if unused, or stays connected until changed or revoked. The service checks tokens on a dedicated worker. It takes a write lock only to record the first use or a new minute and checks the token again under that lock. SQLite transactions let simultaneous checks connect the same token and prevent stale views from changing or revoking a newer token. An absent store starts empty. A store that cannot be read or saved, including one with an unknown format, cannot authorize a token. The local dashboard still uses its existing view key.

## Code

`host/` is an entry point beside `cli/`, `mcp/` and `hook/`. The login entry runs `python -m legion.host run`. The installer uses the module entry for service management in the installed environment. Both the module and `legion service` use the command runner in `_container.py`. `_commands.py` coordinates the host and the `ps-service` login entry. `_result.py` holds the shared command result and stop outcomes. `_host.py` manages the running process and its rotating log, `_service_folder.py` reads and writes the host state, `core/_service_directory.py` provides the shared paths and lock, and `_host_client.py` reads the state to reach the local HTTP service. `_server.py` runs Uvicorn with lifespan enabled and handles signals through the interface in `_runner.py`. `_door.py` assembles the HTTP app, opens the Post store and starts the workers. `_local_guard.py` checks requests. `_letter_door.py` serves Guardian routes, `_program_door.py` serves own programs and `_channel_door.py` serves the owner's channel controls. `_docs_door.py` serves the API pages. `_dashboard_door.py` handles the dashboard routes and serves the report as JSON. It bundles `dashboard.html`, `dashboard.css` and `dashboard.js` into the page. `_skill_channels.py` handles owner pairing and starts and stops channel programs with the service. `_post_form.py` streams multipart attachments to Post, `_post_submission.py` defines their metadata and `_post_file.py` serves files with byte ranges. The installer and host share the command and exit code definitions in `core/_service_contract.py`. The `host` extra declares FastAPI, Uvicorn, `python-multipart` and `ps-service`.
