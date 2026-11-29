"""conftest's network guard: an attempt made in a module-scoped fixture (setup) is erased by the
function-scoped _no_network fixture's `del _attempts[:]`, so the test passes. (The guard refuses the
connect itself before any packet: 203.0.113.7 is TEST-NET-3 and is never contacted.)"""
import socket
import pytest
import conftest

@pytest.fixture(scope="module")
def shared():
    try:   # code under test that swallows errors, like the sync paths
        socket.create_connection(("203.0.113.7", 443), timeout=1)
    except OSError:
        pass
    return conftest._attempts[:]

def test_uses_module_fixture(shared):
    assert shared, "the attempt was recorded during fixture setup"
    assert conftest._attempts == [], "...and erased before the test's own check"

def test_same_attempt_in_function_body_fails_as_designed():
    try:
        socket.create_connection(("203.0.113.7", 443), timeout=1)
    except OSError:
        pass
