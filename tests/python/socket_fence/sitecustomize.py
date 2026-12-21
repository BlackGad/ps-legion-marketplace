# Child interpreters cannot inherit pytest mocks. Deny before DNS or connect and record even a swallowed error.
import os
import socket
from contextvars import ContextVar
from collections.abc import Buffer
from pathlib import Path
from typing import Any, NoReturn

_in_socketpair: ContextVar[bool] = ContextVar("in_socketpair", default=False)
_socketpair = socket.socketpair
_getaddrinfo = socket.getaddrinfo
_allow_loopback = os.environ.get("LEGION_TEST_SERVICE_LOOPBACK") == "1"


# Windows asyncio uses Python's loopback socketpair implementation for its internal wakeup pipe.
# Only that stdlib operation may connect locally; ordinary loopback calls remain denied.
def socketpair(*args: Any, **kwargs: Any) -> tuple[socket.socket, socket.socket]:
    token = _in_socketpair.set(True)
    try:
        return _socketpair(*args, **kwargs)
    finally:
        _in_socketpair.reset(token)


def deny(*_args: object, **_kwargs: object) -> NoReturn:
    with Path(os.environ["PYTHON_TEST_SOCKET_RECORD"]).open("a", encoding="utf-8") as record:
        record.write("socket connection attempted\n")
    raise OSError("test socket fence denied a connection")


def getaddrinfo(host: str, port: int, family: int = 0, type: int = 0, proto: int = 0, flags: int = 0) -> Any:
    if not (_allow_loopback and host == "127.0.0.1"):
        deny(host)
    return _getaddrinfo(host, port, family, type, proto, flags | socket.AI_NUMERICHOST)


def allowed(address: tuple[object, ...] | str | Buffer) -> bool:
    return isinstance(address, tuple) and ((_in_socketpair.get() and address[0] in ("127.0.0.1", "::1")) or (_allow_loopback and address[0] == "127.0.0.1"))


class Socket(socket.socket):
    def connect(self, address: tuple[object, ...] | str | Buffer) -> None:
        if self.family in (socket.AF_INET, socket.AF_INET6) and not allowed(address):
            deny(address)
        super().connect(address)

    def connect_ex(self, address: tuple[object, ...] | str | Buffer) -> int:
        if self.family in (socket.AF_INET, socket.AF_INET6) and not allowed(address):
            deny(address)
        return super().connect_ex(address)


socket.socket = Socket
socket.socketpair = socketpair
socket.getaddrinfo = getaddrinfo
