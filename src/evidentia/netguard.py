"""No network for the agent, its tools and the checker; only the gate goes out (8.G1).

`install()` puts an audit hook on the process (PEP 578). From then on, outside `gate_scope()`:

    a connection, a datagram, a name lookup     refused, unless it is to 127.0.0.1 on a port given to install()
    starting another program                    refused (a child process would carry no hook)

Inside `gate_scope()`, which only the transports of the gate enter, connections and lookups go. An audit hook cannot
be taken off again, so a guarded process stays guarded. A name lookup counts as going out: a DNS query can carry data.

This is the guard inside the process. Code that reaches the network around Python (ctypes, a loaded library) is not
seen by it; against that the deployment adds a rule outside the process (a firewall rule or a network namespace for
the agent's process). The guard is what the demo core can test on any machine.
"""

from __future__ import annotations

import contextlib
import contextvars
import sys

LOOPBACK = "127.0.0.1"
NET = frozenset({"socket.connect", "socket.sendto", "socket.sendmsg"})
LOOKUP = frozenset({"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex", "socket.gethostbyaddr",
                    "socket.getnameinfo"})
SPAWN = frozenset({"subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile",
                   "_winapi.CreateProcess", "os.fork", "os.forkpty"})

_in_gate: contextvars.ContextVar[bool] = contextvars.ContextVar("evidentia_in_gate", default=False)
_state: dict = {"installed": False, "ports": frozenset()}


class NetworkBlocked(PermissionError):
    pass


@contextlib.contextmanager
def gate_scope():
    """The only place where the process may reach the network: a transport of the gate, while it sends."""
    token = _in_gate.set(True)
    try:
        yield
    finally:
        _in_gate.reset(token)


def installed() -> bool:
    return _state["installed"]


def install(loopback_ports=()) -> None:
    """Guard this process. `loopback_ports`: ports on 127.0.0.1 the process may still reach (the inside model)."""
    ports = frozenset(int(p) for p in loopback_ports)
    if _state["installed"]:
        if ports != _state["ports"]:
            raise RuntimeError("the guard is already on, with other ports")
        return
    _state.update(installed=True, ports=ports)
    sys.addaudithook(_hook)


def _host(x) -> str:
    return x.decode() if isinstance(x, bytes) else str(x)


def _loopback_ok(address) -> bool:
    return (isinstance(address, tuple) and len(address) >= 2 and _host(address[0]) == LOOPBACK
            and address[1] in _state["ports"])


def _hook(event: str, args: tuple) -> None:
    if event not in NET and event not in LOOKUP and event not in SPAWN:
        return
    if _in_gate.get() and event not in SPAWN:
        return
    if event in NET:
        address = args[1] if len(args) > 1 else None
        if _loopback_ok(address):
            return
        raise NetworkBlocked(f"{event}: no network outside the gate (8.G1)")
    if event in LOOKUP:
        target = args[0] if args else None
        if isinstance(target, tuple):                                 # getnameinfo takes a socket address
            target = target[0] if target else None
        if target is not None and _host(target) == LOOPBACK:
            return
        raise NetworkBlocked(f"{event}: no name lookup outside the gate (8.G1)")
    raise NetworkBlocked(f"{event}: a guarded process starts no other program (8.G1)")
