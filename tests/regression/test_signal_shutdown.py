"""
The SIGTERM handler must not run the shutdown on the interrupted thread.

Python delivers a signal by running the handler on the main thread at the
next bytecode boundary -- which can be *inside* a ``logging`` call, while
that thread holds the handler's lock.

``doCleanShutdown()`` waits for ``objectProcessor`` to bump
``state.shutdown`` from 1 to 2, and the last thing ``objectProcessor``
does before setting it is ``logger.debug(...)``. If the shutdown runs
inline in the signal handler, the interrupted frame never resumes, so the
logging lock is never released: ``objectProcessor`` blocks acquiring it,
the main thread blocks waiting for ``objectProcessor``, and the process
hangs forever after printing "Flushing inventory in memory out to disk".
It then has to be SIGKILLed, which is exactly the graceful stop that
``-f`` exists to provide.

This was observed live: a py-spy dump of the hung daemon showed the main
thread parked at ``shutdown.py``'s ``while state.shutdown == 1`` loop from
inside ``signal_handler``, with ``objectProcessor`` stopped in
``logging.Handler.handle`` acquiring the same lock.
"""

import logging
import threading
import time

import pytest


@pytest.fixture
def fake_app(monkeypatch):
    """state.thisapp as the signal handler expects to find it"""
    import bitmessagemain
    import state

    class _App(object):
        daemon = True

        def cleanup(self):
            """no-op stand-in for singleinstance.cleanup"""

    monkeypatch.setattr(state, 'thisapp', _App(), raising=False)
    monkeypatch.setattr(state, 'enableGUI', False, raising=False)
    # The handler deliberately only ever starts one shutdown per process;
    # clear that latch so each test gets a fresh one.
    monkeypatch.setattr(bitmessagemain, '_shutdown_started', False)
    return state


def test_signal_handler_does_not_run_shutdown_inline(fake_app, monkeypatch):
    """doCleanShutdown must not run on the thread the signal interrupted."""
    import bitmessagemain
    import shutdown

    ran_on = []
    done = threading.Event()

    def fake_clean_shutdown():
        ran_on.append(threading.current_thread())
        done.set()

    monkeypatch.setattr(shutdown, 'doCleanShutdown', fake_clean_shutdown)

    caller = threading.current_thread()
    bitmessagemain.signal_handler(15, None)

    assert done.wait(10), 'doCleanShutdown was never invoked'
    assert ran_on, 'doCleanShutdown was never invoked'
    assert ran_on[0] is not caller, (
        'doCleanShutdown ran on the interrupted thread; if that thread was'
        ' inside a logging call it still holds the logging lock and'
        ' objectProcessor can never finish, so the process hangs')


def test_shutdown_completes_while_the_logging_lock_is_held(
        fake_app, monkeypatch):
    """The deadlock itself: reproduce the lock ownership and require exit.

    Holding a logging handler's lock on this thread models being
    interrupted mid-log. A shutdown dispatched off-thread still finishes;
    an inline one could not.
    """
    import bitmessagemain
    import shutdown

    handler = logging.Handler()
    finished = threading.Event()

    def fake_clean_shutdown():
        # Whatever the real shutdown waits on ends up needing this lock,
        # because objectProcessor logs before setting state.shutdown = 2.
        with handler.lock:
            finished.set()

    monkeypatch.setattr(shutdown, 'doCleanShutdown', fake_clean_shutdown)

    with handler.lock:
        bitmessagemain.signal_handler(15, None)
        # Still holding the lock, as an interrupted logging frame would be.
        time.sleep(0.2)
        assert not finished.is_set(), (
            'shutdown should still be waiting on the lock at this point')
    assert finished.wait(10), (
        'shutdown never completed after the logging lock was released --'
        ' it must have been running inline on this thread')


class _Exited(BaseException):
    """os._exit stand-in, so the test process survives."""

    def __init__(self, status):
        self.status = status
        super().__init__('os._exit(%r)' % status)


@pytest.fixture
def exit_recorder(monkeypatch):
    """
    Capture os._exit instead of killing the test runner, and restore
    ``state.shutdown``.

    doCleanShutdown sets ``state.shutdown = 1`` on entry and normally never
    returns, so with os._exit faked the flag leaks into every later test.
    That is not theoretical: it made
    ``test_sql_thread_resilience.py::test_a_transient_lock_is_retried``
    fail in a full run and pass alone, because Phase 6.7's retry
    deliberately abandons itself once a shutdown is in progress. Module
    globals leaking between tests is the single most common test defect in
    this repo -- see tests/conftest.py's api-throttle fixture and
    test_sql_thread_resilience's queue isolation.
    """
    import shutdown
    import state

    saved = state.shutdown

    def fake_exit(status):
        raise _Exited(status)

    monkeypatch.setattr(shutdown.os, '_exit', fake_exit)
    try:
        yield fake_exit
    finally:
        state.shutdown = saved


def test_a_failing_shutdown_step_still_reaches_the_exit(
        fake_app, exit_recorder, monkeypatch):
    """
    doCleanShutdown must exit even when one of its steps raises.

    It runs on a **non-daemon** thread dispatched by signal_handler, so an
    escaping exception kills that thread before ``os._exit()``. The
    non-daemon SQL thread then holds the interpreter open, and
    ``bitmessagemain``'s one-shot ``_shutdown_started`` latch turns every
    later SIGTERM into a no-op: the daemon can only be SIGKILLed.

    That is not hypothetical. The Phase 6 review reproduced it on a real
    sandboxed daemon by making the profile directory mode 0300: the
    directory ``fsync`` in ``paths.writeAtomically`` raised
    ``PermissionError``, which escaped ``saveKnownNodes()`` -> this
    function, and the daemon survived four SIGTERMs.

    Until this test existed, deleting the try/except left the entire
    694-test suite green -- verified by mutation.
    """
    import shutdown

    cleaned = []
    monkeypatch.setattr(
        fake_app.thisapp, 'cleanup', lambda: cleaned.append(True),
        raising=False)

    def explode():
        raise PermissionError(13, 'Permission denied')

    monkeypatch.setattr(shutdown, '_shutdownSteps', explode)

    with pytest.raises(_Exited) as exc:
        shutdown.doCleanShutdown()

    assert exc.value.status != 0, (
        'a failed shutdown must not report success; systemd Restart='
        'on-failure reads 0 as an intentional stop')
    assert cleaned, (
        'singleton.lock was left behind -- the next start will refuse to run')


def test_a_failing_cleanup_still_reaches_the_exit(
        fake_app, exit_recorder, monkeypatch):
    """
    Belt and braces: even the lock-file removal is best effort. Exiting is
    the whole point of the function.
    """
    import shutdown

    def explode():
        raise OSError('disk gone')

    monkeypatch.setattr(shutdown, '_shutdownSteps', explode)
    monkeypatch.setattr(
        fake_app.thisapp, 'cleanup', explode, raising=False)

    with pytest.raises(_Exited) as exc:
        shutdown.doCleanShutdown()
    assert exc.value.status != 0


def test_a_clean_run_still_exits_zero(fake_app, exit_recorder, monkeypatch):
    """Characterisation: the happy path is unchanged."""
    import shutdown

    monkeypatch.setattr(shutdown, '_shutdownSteps', lambda: None)

    with pytest.raises(_Exited) as exc:
        shutdown.doCleanShutdown()
    assert exc.value.status == 0
