"""8.G1, 8.T1: the agent's process has no network; only the gate goes out. The guard cannot be taken off once on, so
each case runs in a child process; nothing here leaves the machine (refused connections go to TEST-NET-3,
203.0.113.0/24, and are stopped before any packet)."""

import subprocess
import sys
import textwrap

import pytest

from evidentia import netguard

PRELUDE = """
import socket, subprocess, sys, threading, urllib.request
from evidentia import netguard

def server():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(8)
    threading.Thread(target=lambda: [s.accept() for _ in range(8)], daemon=True).start()
    return s.getsockname()[1]

def blocked(fn):
    try:
        fn()
    except netguard.NetworkBlocked:
        return True
    except OSError as e:
        return isinstance(e.__cause__ or e.__context__, netguard.NetworkBlocked) or "8.G1" in str(e)
    return False

def connect(port, host="127.0.0.1"):
    c = socket.create_connection((host, port), timeout=2)
    c.close()
"""


def run(body: str) -> list[str]:
    code = PRELUDE + textwrap.dedent(body)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                       check=False)
    assert r.returncode == 0, r.stderr[-2000:]
    return r.stdout.split()


def test_8_T1_a_guarded_process_opens_no_connection_out():
    out = run("""
        netguard.install()
        print(blocked(lambda: socket.create_connection(("203.0.113.7", 80), timeout=2)))
        print(blocked(lambda: urllib.request.urlopen("http://203.0.113.7/", timeout=2)))
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        print(blocked(lambda: u.sendto(b"x", ("203.0.113.7", 53))))
        print(blocked(lambda: u.connect(("203.0.113.7", 53))))
    """)
    assert out == ["True"] * 4


def test_8_G1_a_name_lookup_is_going_out_too():
    out = run("""
        netguard.install()
        print(blocked(lambda: socket.getaddrinfo("leak-the-case.example", 80)))
        print(blocked(lambda: socket.gethostbyname("leak.example")))
        print(blocked(lambda: socket.gethostbyaddr("203.0.113.7")))
        print(blocked(lambda: socket.getnameinfo(("203.0.113.7", 80), 0)))
        print(len(socket.getaddrinfo("127.0.0.1", 80)) > 0)
        flags = socket.NI_NUMERICHOST | socket.NI_NUMERICSERV
        print(blocked(lambda: socket.getnameinfo(("127.0.0.1", 80), flags)))
    """)
    assert out == ["True", "True", "True", "True", "True", "False"]


def test_8_G1_a_guarded_process_starts_no_other_program():
    out = run("""
        import os
        netguard.install()
        print(blocked(lambda: subprocess.run([sys.executable, "-c", "pass"])))
        print(blocked(lambda: os.system("echo hi")))
    """)
    assert out == ["True", "True"]


def test_8_G1_only_the_given_loopback_port_is_reached():
    out = run("""
        a, b = server(), server()
        netguard.install(loopback_ports=[a])
        print(blocked(lambda: connect(a)))
        print(blocked(lambda: connect(b)))
    """)
    assert out == ["False", "True"]


def test_8_G1_inside_the_gate_scope_the_connection_goes():
    out = run("""
        b = server()
        netguard.install()
        print(blocked(lambda: connect(b)))
        with netguard.gate_scope():
            print(blocked(lambda: connect(b)))
            print(blocked(lambda: subprocess.run([sys.executable, "-c", "pass"])))
        print(blocked(lambda: connect(b)))
    """)
    assert out == ["True", "False", "True", "True"]


def test_8_G1_the_scope_does_not_reach_a_thread_the_agent_starts():
    out = run("""
        b = server()
        netguard.install()
        seen = []
        with netguard.gate_scope():
            t = threading.Thread(target=lambda: seen.append(blocked(lambda: connect(b))))
            t.start()
            t.join()
        print(seen[0])
    """)
    assert out == ["True"]


def test_8_G1_the_guard_stays_on_and_cannot_be_widened():
    out = run("""
        netguard.install(loopback_ports=[1])
        netguard.install(loopback_ports=[1])
        try:
            netguard.install(loopback_ports=[2])
            print("widened")
        except RuntimeError:
            print("kept")
        print(netguard.installed())
    """)
    assert out == ["kept", "True"]


def test_8_G1_the_gemini_transport_goes_out_only_through_the_gate_scope():
    out = run("""
        from evidentia.transports import GeminiTransport, ProviderError
        from evidentia.providers import Provider
        b = server()
        netguard.install()
        p = Provider("t", "m", "https://127.0.0.1:%d/v1" % b, "vn", 0, False, "c", frozenset({"investigator"}))
        seen = []
        def post(host, port, path, headers, body, timeout):
            seen.append(blocked(lambda: connect(port, host)))
            return 500, b""
        try:
            GeminiTransport(post=post, environ={"GEMINI_API_KEY": "k"})("x", p)
        except ProviderError as e:
            print(e.code)
        print(seen[0])
        post("127.0.0.1", b, "/", {}, b"", 1)                      # the same call, outside the scope
        print(seen[1])
    """)
    assert out == ["http_500", "False", "True"]


def test_the_test_process_itself_is_never_guarded():
    assert not netguard.installed()


@pytest.mark.parametrize("address,ok", [(("127.0.0.1", 11434), True), ((b"127.0.0.1", 11434), True),
                                        (("127.0.0.1", 80), False), (("::1", 11434), False),
                                        (("localhost", 11434), False), ("/tmp/sock", False), (None, False)])
def test_8_G1_which_loopback_address_counts(monkeypatch, address, ok):
    monkeypatch.setitem(netguard._state, "ports", frozenset({11434}))
    assert netguard._loopback_ok(address) is ok
