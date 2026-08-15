"""
The asyncore pollers must not iterate a live ``socket_map``.

Reported from a running node with Tor enabled::

    CRITICAL - Unhandled exception in thread Asyncore
      File "src/network/connectionpool.py", line 432, in loop
        asyncore.loop(timeout=loopTime, count=1000)
      File "src/network/asyncore_pollchoose.py", line 324, in epoll_poller
        for fd, obj in map.items():
    RuntimeError: dictionary changed size during iteration

``socket_map`` is a plain dict mutated by ``dispatcher.add_channel`` and
``del_channel`` — i.e. by whichever thread happens to open or close a
connection — while the network thread iterates it. Two of the four pollers
already take a snapshot and two do not:

===  ==================  ===========================
211  ``select_poller``   ``list(map.items())``  safe
270  ``poll_poller``     ``list(map.items())``  safe
324  ``epoll_poller``    ``map.items()``        **unsafe**
382  ``kqueue_poller``   ``map.items()``        **unsafe**
===  ==================  ===========================

Linux selects ``epoll_poller``, which is why this is what a real user hit.
BSD and macOS would hit ``kqueue_poller`` the same way.

**Pre-existing, not a port regression**: byte-identical at the pre-port
commit ``d21abde``. What changed is that Phase 6.2's ``threading.excepthook``
made the death *visible* — before it, the Asyncore thread simply vanished
and the node went quiet with nothing in the log.

Consequence: the network thread is gone for the life of the process. The
daemon keeps running, keeps answering the API, and never touches the
network again.

Tor makes it likelier rather than causing it — SOCKS handshakes to
unreachable onion services churn connections much faster than direct TCP,
so the window is hit sooner.
"""
import random
import socket
import threading
import time

import pytest

from network import asyncore_pollchoose as asyncore

pytestmark = pytest.mark.network


class FakeDispatcher:
    """The attribute surface the pollers touch, over a real fd."""

    def __init__(self, sock):
        self.sock = sock
        self.poller_flags = 0
        self.poller_filter = 0
        self.poller_registered = False
        self.accepting = False
        self.connecting = False
        self.closing = False

    def fileno(self):
        return self.sock.fileno()

    def readable(self):
        return True

    def writable(self):
        return False

    def handle_read_event(self):
        pass

    def handle_write_event(self):
        pass

    def handle_expt_event(self):
        pass

    def handle_close(self):
        pass


@pytest.fixture
def churning_map():
    """
    A socket map with a writer thread opening and closing channels, exactly
    as add_channel/del_channel do from the connection threads.
    """
    smap = {}
    socks = []
    stop = threading.Event()
    errors = []

    def churn():
        try:
            while not stop.is_set():
                one, other = socket.socketpair()
                socks.extend((one, other))
                smap[one.fileno()] = FakeDispatcher(one)
                smap[other.fileno()] = FakeDispatcher(other)
                time.sleep(0)
                for sock in (one, other):
                    smap.pop(sock.fileno(), None)
                    sock.close()
        except Exception as exc:  # noqa: B036
            errors.append(exc)

    # Seed it so the poller has something to walk on its first pass.
    for _ in range(40):
        one, other = socket.socketpair()
        socks.extend((one, other))
        smap[one.fileno()] = FakeDispatcher(one)
        smap[other.fileno()] = FakeDispatcher(other)

    writer = threading.Thread(target=churn, daemon=True)
    writer.start()
    try:
        yield smap, errors
    finally:
        stop.set()
        writer.join(10)
        for sock in socks:
            try:
                sock.close()
            except OSError:
                pass


@pytest.mark.parametrize("poller_name", [
    'select_poller', 'poll_poller', 'epoll_poller',
])
def test_a_poller_survives_a_map_mutated_by_another_thread(
        poller_name, churning_map):
    """
    Every poller must tolerate the map changing under it.

    Parametrised over all of them rather than just the broken one: the two
    that were already safe are the reason the bug was easy to miss, and
    they must stay safe.
    """
    poller = getattr(asyncore, poller_name, None)
    if poller is None:
        pytest.skip('%s is not available on this platform' % poller_name)

    smap, writer_errors = churning_map
    failures = []
    deadline = time.monotonic() + 3.0
    passes = 0
    while time.monotonic() < deadline:
        try:
            poller(0.0, smap)
            passes += 1
        except RuntimeError as exc:
            failures.append(exc)
            break
        except OSError:
            # A closed fd racing the poll is expected here and is not what
            # this test is about; the pollers already handle it.
            passes += 1

    assert not writer_errors, writer_errors[:2]
    assert passes > 0, 'the poller never ran'
    assert not failures, (
        '%s raised %r while the map was being mutated -- this kills the '
        'Asyncore thread and the node stops networking for the life of the '
        'process' % (poller_name, failures[0]))


def test_every_poller_snapshots_the_map():
    """
    Source-level guard, because the race above is timing-dependent and a
    reintroduction might not reproduce on a fast machine or a quiet network.

    kqueue_poller cannot be exercised on Linux at all, so this is the only
    thing standing between it and the same crash on BSD/macOS.
    """
    import inspect
    import re

    source = inspect.getsource(asyncore)
    unsafe = re.findall(r'for fd, obj in (map\.items\(\)):', source)
    assert not unsafe, (
        '%d poller(s) iterate the live socket map instead of a snapshot; '
        'use list(map.items()) as select_poller and poll_poller do'
        % len(unsafe))


def test_the_network_thread_survives_a_poller_error(monkeypatch):
    """
    Defence in depth. Even snapshotted, an exception escaping the poll loop
    ends the Asyncore thread permanently and silently -- the node keeps
    answering the API while doing no networking at all.

    This is the same guard invthread/downloadthread/uploadthread already
    have, and that Phase 6.10 gave singleCleaner.
    """
    from network import connectionpool

    pool = connectionpool.BMConnectionPool()
    calls = []

    def exploding_loop(timeout=0.0, count=None, map=None):
        calls.append(1)
        raise RuntimeError('dictionary changed size during iteration')

    monkeypatch.setattr(asyncore, 'loop', exploding_loop)
    monkeypatch.setattr(
        connectionpool, 'asyncore', asyncore, raising=False)
    monkeypatch.setattr(
        threading.current_thread(), 'stop', threading.Event(), raising=False)

    # Must not propagate: BMNetworkThread.run re-raises whatever escapes.
    pool.loop()

    assert calls, 'the poll loop was never reached, so this proves nothing'
