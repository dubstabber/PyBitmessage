"""
Phase 6.10 -- the last three thread loops that could die of one exception.

``invthread``, ``downloadthread`` and ``uploadthread`` already catch broad
``Exception`` around their loop bodies and continue, with the comment "must
not kill the ... for the life of the process". ``singleCleaner``,
``addrthread`` and ``announcethread`` were left out of that pass.

``singleCleaner`` is the expensive omission, because everything that keeps
the node bounded lives in its loop body: ``Inventory.flush()``,
``Inventory.clean()``, pubkey pruning, ``resendPubkeyRequest``/``resendMsg``,
``connection.clean()`` for every peer, and the ``discoveredPeers`` reaper.
One escape killed all of it -- and killed it **with GC still disabled**,
because ``run()`` calls ``gc.disable()`` at thread start and the only
``gc.collect()`` is the last statement of the loop body.

Honest scoping, from the adversarial review: this is a latent-robustness
gap, not a live DoS. The trigger originally proposed -- a ``RuntimeError``
from the unlocked dict comprehension racing ``network/udp.py``'s unlocked
write to ``state.discoveredPeers`` -- is real in shape but has a duty cycle
around 4e-9 (a ~1.3 microsecond comprehension once per 300 s), so the
spontaneous mean time to failure is measured in centuries.

The consequence was also inverted in the original report.
``storage/sqlite.py`` is the only ``INSERT INTO inventory`` and it lives
inside ``flush()``, so a dead cleaner makes ``messages.dat`` *stop* growing
while the in-memory ``_inventory`` dict grows in RAM instead.

What is worth fixing on its own merits is the other half:
``state.discoveredPeers`` is written without a lock from the UDP receive
path, read without a lock from two places, and **unbounded** -- only reaped
after 300 s. An on-LAN attacker spraying ``addr`` packets fills it with no
ceiling at all, which is a more direct problem than the race it enables.
"""
import gc
import logging
import threading
import time

import pytest

import state
# Imported at module scope on purpose. Importing any of these inside a test
# would pull in `debug`, whose import-time configureLogging() calls
# logging.config.dictConfig -- which RESETS the handlers on every logger it
# configures, silently removing the Capture handler the fixture just added.
# That cost a debugging round: the traceback was plainly on stderr while the
# test reported that nothing had been logged.
from class_singleCleaner import singleCleaner  # noqa: E402
from network.addrthread import AddrThread  # noqa: E402
from network.announcethread import AnnounceThread  # noqa: E402
from network.node import Peer  # noqa: E402


class Capture(logging.Handler):
    """
    Collect records off the 'default' logger.

    ``caplog`` cannot see them: the dictConfig in ``debug.py`` sets
    ``propagate: 0`` on 'default', so nothing reaches the root handler
    pytest installs. A test that watched caplog would report "nothing was
    logged" while the traceback was plainly on stderr.
    """

    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def captured():
    handler = Capture()
    logger = logging.getLogger('default')
    logger.addHandler(handler)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)


class Boom(Exception):
    """Distinguishable from anything the code under test raises."""


# ---------------------------------------------------------------------------
# The loop bodies must survive an exception.
# ---------------------------------------------------------------------------

def test_singlecleaner_survives_a_failing_iteration(monkeypatch, captured):
    """
    One bad cycle must not end inventory flushing, inventory pruning,
    message resends, per-connection tracker cleanup and the peer reaper for
    the life of the process.
    """
    cleaner = singleCleaner()
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise Boom('first cycle fails')
        state.shutdown = 1

    monkeypatch.setattr(cleaner, '_iteration', flaky)
    monkeypatch.setattr(cleaner, 'stop', threading.Event())
    monkeypatch.setattr(singleCleaner, 'cycleLength', 0)
    monkeypatch.setattr(state, 'shutdown', 0)
    try:
        cleaner.run()
    finally:
        state.shutdown = 0
        gc.enable()

    assert len(calls) == 2, 'the thread did not survive to the next cycle'
    assert any(r.exc_info and r.exc_info[0] is Boom for r in captured.records), \
        'the failure was swallowed instead of logged with its traceback'
    assert any(r.levelno >= logging.ERROR for r in captured.records)


def test_singlecleaner_re_enables_gc_when_it_ends(monkeypatch):
    """
    run() calls gc.disable() at thread start and the only gc.collect() is
    the last statement of the loop body. A cleaner that dies therefore left
    garbage collection off for the entire remaining life of the process --
    on a long-running daemon that is the worst possible parting gift.
    """
    cleaner = singleCleaner()

    def die():
        raise Boom('cycle raises and the loop is asked to stop')

    monkeypatch.setattr(cleaner, '_iteration', die)
    monkeypatch.setattr(cleaner, 'stop', threading.Event())
    monkeypatch.setattr(singleCleaner, 'cycleLength', 0)
    monkeypatch.setattr(state, 'shutdown', 0)

    was_enabled = gc.isenabled()
    try:
        thread = threading.Thread(target=cleaner.run)
        thread.start()
        time.sleep(0.2)
        state.shutdown = 1
        thread.join(10)
        assert not thread.is_alive()
        assert gc.isenabled(), 'garbage collection was left disabled'
    finally:
        state.shutdown = 0
        if was_enabled:
            gc.enable()


@pytest.mark.parametrize("thread_class", [AddrThread, AnnounceThread])
def test_broadcast_threads_survive_a_failing_iteration(
        thread_class, monkeypatch, captured):
    """
    The same guard their siblings invthread/downloadthread/uploadthread
    already have. One bad connection must not end address broadcasting or
    self-announcement for the life of the process.
    """
    class_name = thread_class.__name__
    thread = thread_class(pool=None)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise Boom('first iteration fails')
        thread._stopped = True

    monkeypatch.setattr(thread, '_iteration', flaky)
    monkeypatch.setattr(thread, 'stop', threading.Event())

    thread.run()

    assert len(calls) == 2, '%s did not survive to the next cycle' % class_name
    assert any(r.exc_info and r.exc_info[0] is Boom for r in captured.records), \
        'no traceback was logged for %s' % class_name


# ---------------------------------------------------------------------------
# discoveredPeers: locked, and bounded.
# ---------------------------------------------------------------------------

def test_discovered_peers_is_bounded():
    """
    It was an unbounded dict written from the UDP receive path and reaped
    only every 300 s. An on-LAN attacker spraying addr packets with private
    source addresses filled it with no ceiling -- a more direct problem than
    the comprehension race it also enables.
    """
    saved = dict(state.discoveredPeers)
    try:
        state.discoveredPeers.clear()
        for n in range(state.maximumDiscoveredPeers * 3):
            state.addDiscoveredPeer(Peer('10.0.%d.%d' % (n // 256, n % 256),
                                         8444))
        assert len(state.discoveredPeers) <= state.maximumDiscoveredPeers
    finally:
        state.discoveredPeers.clear()
        state.discoveredPeers.update(saved)


def test_concurrent_discovery_and_reaping_do_not_raise():
    """
    The race, pinned -- properly this time.

    The first version of this test was vacuous: the reader called
    ``reapDiscoveredPeers(time.time() + 1)``, which expires *every* entry, so
    the dict was emptied on each pass and there was never a populated
    iteration to race against. Measured with the lock removed from
    ``reapDiscoveredPeers``: **0** reader errors, i.e. it passed on exactly
    the code it exists to reject. It also collected errors only from the
    reader, while the mutation actually killed the *writer* with a KeyError.

    So: pre-fill with future-dated entries, reap at an expiry that keeps them
    (forcing a real iteration over a large dict), collect exceptions from
    both threads, and assert both threads survive. Verified to go red with
    the lock removed and green at HEAD.
    """
    saved = dict(state.discoveredPeers)
    errors = []
    stop = threading.Event()

    try:
        state.discoveredPeers.clear()
        # Future-dated, so the reaper below iterates them all and deletes
        # none -- the populated-dict window the mutation needs to be seen.
        future = time.time() + 3600
        for n in range(500):
            state.discoveredPeers[Peer('10.2.%d.%d' % (n // 256, n % 256),
                                       8444)] = future

        def writer():
            n = 0
            while not stop.is_set():
                try:
                    state.addDiscoveredPeer(
                        Peer('10.3.%d.%d' % (n // 256 % 256, n % 256), 8444),
                        seen=future)
                except Exception as exc:  # noqa: B036
                    errors.append(('writer', exc))
                    return
                n += 1

        def reader():
            while not stop.is_set():
                try:
                    state.reapDiscoveredPeers(0)
                except Exception as exc:  # noqa: B036
                    errors.append(('reader', exc))
                    return

        threads = [threading.Thread(target=writer),
                   threading.Thread(target=reader)]
        for thread in threads:
            thread.start()
        time.sleep(1.0)
        alive = [thread.is_alive() for thread in threads]
        stop.set()
        for thread in threads:
            thread.join(10)

        assert not errors, errors[:3]
        assert all(alive), (
            'a thread died during the race: %s' % list(zip(
                ['writer', 'reader'], alive)))
    finally:
        stop.set()
        state.discoveredPeers.clear()
        state.discoveredPeers.update(saved)


def test_reaping_removes_only_expired_peers():
    """Characterisation: the reaper's actual job is unchanged."""
    saved = dict(state.discoveredPeers)
    try:
        state.discoveredPeers.clear()
        now = time.time()
        state.discoveredPeers[Peer('1.1.1.1', 8444)] = now - 1000
        state.discoveredPeers[Peer('2.2.2.2', 8444)] = now

        state.reapDiscoveredPeers(now - 500)

        assert list(state.discoveredPeers) == [Peer('2.2.2.2', 8444)]
    finally:
        state.discoveredPeers.clear()
        state.discoveredPeers.update(saved)
