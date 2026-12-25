import json
from contextlib import suppress
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from socket import SHUT_RDWR, socket
from threading import Event

from legion.core._home import owner_path_safe
from legion.core._launch_record import GuardianLaunch, launch_path
from legion.core._letter_notice import LETTER_EVENTS, LetterEvent
from legion.core._service_contract import LOOPBACK, SERVICE_FOLDER, SERVICE_STATE_FILE
from legion.core._stop_event import registered, stop_raised

RETRY_SECONDS = 5


class LetterWaiter:
    def __init__(self, home: Path, launch: GuardianLaunch) -> None:
        self.home = home
        self.launch = launch
        self.stopping = Event()
        self.socket: socket | None = None

    def stop(self) -> None:
        self.stopping.set()
        if connection := self.socket:
            with suppress(OSError):
                connection.shutdown(SHUT_RDWR)

    def wait(self) -> bool:
        if stop_raised(self.home):
            return False
        with registered(self.home, self.stop, wait_for_stop=True):
            return not stop_raised(self.home) and self.listen() and not stop_raised(self.home)

    def listen(self) -> bool:
        note = launch_path(self.home, self.launch.launch_id)
        while not self.stopping.is_set():
            try:
                if not owner_path_safe(note, self.home):
                    return False
                note.stat()
            except FileNotFoundError:
                return False
            except OSError:
                pass
            else:
                with suppress(HTTPException, OSError, ValueError, RecursionError):
                    result = self.read_event()
                    if result is not None:
                        return result == LetterEvent.WAKE and not self.stopping.is_set()
            self.stopping.wait(RETRY_SECONDS)
        return False

    def read_event(self) -> LetterEvent | None:
        path = self.home / SERVICE_FOLDER / SERVICE_STATE_FILE
        if not owner_path_safe(path, self.home):
            return None
        state = json.loads(path.read_bytes())
        if not isinstance(state, dict) or state.get("host", LOOPBACK) != LOOPBACK:
            return None
        port, key = state.get("port"), state.get("key")
        if type(port) is not int or not 1 <= port <= 65535:
            return None
        if not isinstance(key, str) or len(key) != 64 or any(char not in "0123456789abcdef" for char in key):
            return None

        http = HTTPConnection(LOOPBACK, port, timeout=RETRY_SECONDS)
        try:
            http.connect()
            connection = self.socket = http.sock
            assert connection is not None
            if self.stopping.is_set():
                return LetterEvent.CLOSE
            http.request("GET", LETTER_EVENTS, headers={"Authorization": f"Bearer {key}", "Legion-Call-Id": self.launch.call_id})
            with http.getresponse() as response:
                if response.status == 403:
                    return LetterEvent.CLOSE
                if response.status == 200:
                    connection.settimeout(None)
                    while line := response.readline(64):
                        event = line.decode("ascii").rstrip("\n")
                        if event == LetterEvent.WAKE:
                            return LetterEvent.WAKE
                        if event == LetterEvent.CLOSE:
                            return LetterEvent.CLOSE
        finally:
            self.socket = None
            http.close()
        return None
