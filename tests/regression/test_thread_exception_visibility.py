"""
Phase 6.2 -- a thread that dies must say so somewhere an operator can read.

Before this, it did not. Three separate gaps stacked up:

1. ``debug.configureLogging`` installed ``sys.excepthook`` only. Since
   Python 3.8 that hook does not receive thread exceptions at all --
   ``threading.excepthook`` does, and it still held the stdlib default,
   which writes to ``sys.stderr``.
2. Under ``-d``, ``bitmessagemain.daemonize()`` ``dup2``s ``/dev/null`` over
   stdout and stderr. So the stdlib default wrote to nothing.
3. Even the hook that *was* installed logged through ``logging.critical``,
   i.e. the **root** logger, whose only handler in the default dictConfig is
   the console. The ``'default'`` logger is the one carrying the
   RotatingFileHandler for ``debug.log``. So a main-thread crash never
   reached ``debug.log`` either, in any mode -- verified directly, not
   inferred.

The consequence is the multiplier on the rest of Phase 6: every failure in
6.4 (network thread killed by a poisoned peer port), 6.6 (SQL thread killed
by one bad row) and 6.10 (singleCleaner killed mid-cycle) presented to the
operator as "my node went quiet", with no traceback anywhere and post-mortem
impossible.

``queues.excQueue`` was not a substitute: ``network/networkthread.py:22`` is
its only producer in shipped code, and its only consumers in the whole tree
are the two test harnesses (``src/tests/core.py`` and
``src/bitmessageqt/tests/main.py``). The daemon never drained it.
"""
import logging
import os
import subprocess
import sys
import tempfile
import threading

import pytest

import debug
import queues


class Capture(logging.Handler):
    """Collect records off the logger the daemon actually writes to."""

    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)

    def text(self):
        return "\n".join(
            self.format(r) + "\n" + (
                logging.Formatter().formatException(r.exc_info)
                if r.exc_info else "")
            for r in self.records)


@pytest.fixture
def captured():
    """Attach a capture handler to 'default' -- the logger with debug.log."""
    handler = Capture()
    logger = logging.getLogger('default')
    logger.addHandler(handler)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)


def test_threading_excepthook_is_installed():
    """
    The stdlib default writes to sys.stderr, which is /dev/null under -d.
    configureLogging must replace it.
    """
    assert threading.excepthook is not threading.__excepthook__
    assert threading.excepthook is debug.log_uncaught_thread_exceptions


def test_dying_thread_logs_critical_with_name_and_traceback(captured):
    """A thread that raises must leave a traceback on the 'default' logger."""

    def boom():
        raise ValueError("probe-thread-death")

    worker = threading.Thread(target=boom, name="singleCleaner")
    worker.start()
    worker.join(5)
    assert not worker.is_alive()

    assert captured.records, "nothing was logged for a dead thread"
    record = captured.records[-1]
    assert record.levelno == logging.CRITICAL
    assert "singleCleaner" in record.getMessage()
    text = captured.text()
    assert "ValueError" in text and "probe-thread-death" in text
    assert "boom" in text, "the traceback frame is missing"


def test_thread_hook_survives_a_thread_with_no_thread_object(captured):
    """
    threading.excepthook is also called during interpreter shutdown with
    args.thread set to None. Logging must not itself raise there -- a hook
    that throws is worse than no hook.
    """
    class Args:
        exc_type = ValueError
        exc_value = ValueError("no-thread-object")
        exc_traceback = None
        thread = None

    debug.log_uncaught_thread_exceptions(Args)
    assert captured.records
    assert captured.records[-1].levelno == logging.CRITICAL
    assert "no-thread-object" in captured.text()


def test_main_thread_hook_reaches_the_default_logger(captured):
    """
    The regression that made the *existing* hook useless: it logged to the
    root logger, whose only handler is the console. Under -d that is
    /dev/null, so a main-thread crash vanished. It must reach 'default',
    which carries the RotatingFileHandler.
    """
    try:
        raise RuntimeError("probe-main-crash")
    except RuntimeError:
        debug.log_uncaught_exceptions(*sys.exc_info())

    assert captured.records
    assert captured.records[-1].levelno == logging.CRITICAL
    assert "probe-main-crash" in captured.text()


def test_exception_queue_is_drained_and_logged(captured):
    """
    excQueue had a producer and no consumer outside the test harnesses.
    The daemon loop must drain it, and must not grow it without bound.
    """
    import bitmessagemain

    queues.excQueue.put(("Asyncore", OverflowError("probe-queued-exc")))
    queues.excQueue.put(("singleWorker", ValueError("probe-queued-two")))

    bitmessagemain.drainExceptionQueue()

    assert queues.excQueue.empty(), "the queue was not drained"
    text = captured.text()
    assert "Asyncore" in text and "probe-queued-exc" in text
    assert "singleWorker" in text and "probe-queued-two" in text
    assert all(r.levelno == logging.CRITICAL for r in captured.records)


def test_draining_an_empty_queue_is_a_no_op(captured):
    """It runs once per second in the daemon loop; it must be cheap."""
    import bitmessagemain

    while not queues.excQueue.empty():
        queues.excQueue.get()
    bitmessagemain.drainExceptionQueue()
    assert not captured.records


@pytest.mark.slow
def test_thread_traceback_reaches_debug_log_on_disk():
    """
    End to end, in a real process against a real appdata directory: the
    unit tests above prove the hook logs, this proves the record survives
    the handler chain and lands in the file an operator would actually
    read. That is the whole contract, and it is the step the logger choice
    got wrong before.
    """
    home = tempfile.mkdtemp() + os.sep
    script = (
        "import pathmagic, threading, logging, state, debug\n"
        "def boom():\n"
        "    raise ValueError('probe-on-disk')\n"
        "t = threading.Thread(target=boom, name='objectProcessor')\n"
        "t.start(); t.join(5)\n"
        "for h in logging.getLogger('default').handlers:\n"
        "    h.flush()\n"
    )
    subprocess.run(
        [sys.executable, "-c", script],
        cwd=os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "src"),
        env=dict(os.environ, BITMESSAGE_HOME=home),
        check=True, timeout=120, capture_output=True)

    with open(os.path.join(home, "debug.log")) as handle:
        content = handle.read()
    assert "objectProcessor" in content
    assert "probe-on-disk" in content
    assert "ValueError" in content
    assert "CRITICAL" in content
